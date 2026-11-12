import base64
import http.client
import json
import socket
import threading
import time
import urllib.error
import urllib.parse
import urllib.request
from collections.abc import Callable
from dataclasses import dataclass

from pimlo import config
from pimlo.model_profiles import price, provider, request_settings, strict_schema, system_cache_control


class PlannerError(Exception):
    """The planner was unreachable, too slow, or returned no usable JSON plan."""


class ReplyCutOff(PlannerError):
    """The reply hit max_tokens: the JSON is incomplete. Carries the call's latency, token counts, ttft_s and cost_usd."""

    def __init__(self, message: str, latency_s: float, prompt_tokens: int | None, completion_tokens: int | None,
                 ttft_s: float | None = None, cost_usd: float = 0.0):
        super().__init__(message)
        self.latency_s = latency_s
        self.prompt_tokens = prompt_tokens
        self.completion_tokens = completion_tokens
        self.ttft_s = ttft_s
        self.cost_usd = cost_usd


def _cost_usd(usage: dict, prices: dict | None) -> float:
    """Dollars for one call. prices is None for a local model (free). A remote endpoint's usage.cost wins;
    otherwise the profile's price per million tokens (cached prompt tokens at the cached rate)."""
    if prices is None:
        return 0.0
    cost = usage.get("cost")
    if isinstance(cost, (int, float)) and not isinstance(cost, bool):
        return float(cost)
    details = usage.get("prompt_tokens_details")
    cached = (details.get("cached_tokens") or 0) if isinstance(details, dict) else 0
    prompt = (usage.get("prompt_tokens") or 0) - cached
    completion = usage.get("completion_tokens") or 0
    cached_rate = prices.get("cached_input_per_m", prices["input_per_m"])
    return (prompt * prices["input_per_m"] + cached * cached_rate + completion * prices["output_per_m"]) / 1e6


def auth_header(prov: dict) -> tuple[str, tuple[str, ...]]:
    """The Authorization header value for a provider, and the strings to redact from any error text.
    The secret is read on each call; a basic secret is user:password, sent base64-encoded."""
    try:
        value = config.secret(prov["secret_env"])
    except (OSError, ValueError) as e:  # ValueError covers UnicodeDecodeError
        raise PlannerError(f"could not read the secrets file: {type(e).__name__}") from e
    if not value:
        raise PlannerError(f"no secret for this provider: set {prov['secret_env']} in the environment "
                           "or ~/.config/pimlo/secrets.env")
    if prov["auth"] == "basic":
        if ":" not in value:
            raise PlannerError(f"{prov['secret_env']} must hold user:password")
        token = base64.b64encode(value.encode()).decode()
        password = value.partition(":")[2]
        # shortcut: a shorter password is not redacted on its own, it would blank out common words
        redact = (token, value, password) if len(password) >= 8 else (token, value)
        return "Basic " + token, redact
    return "Bearer " + value, (value,)


def _error_detail(err, redact: tuple[str, ...] = ()) -> str:
    """The text of an OpenAI-style error object: its message, plus the gateway's metadata.raw (the provider's own
    reason; the gateway's message alone is often just "Provider returned error") and provider_name. Each secret
    in redact is replaced before anything is cut; whitespace is collapsed; at most 600 characters."""
    if isinstance(err, dict):
        text = str(err.get("message", "")) or json.dumps(err)
        meta = err.get("metadata")
        if isinstance(meta, dict) and meta.get("raw") not in (None, ""):
            raw = meta["raw"] if isinstance(meta["raw"], str) else json.dumps(meta["raw"])
            name = meta.get("provider_name")
            text += f" ({name}: {raw})" if isinstance(name, str) and name else f" ({raw})"
    else:
        text = str(err)
    for secret in sorted((s for s in redact if s), key=len, reverse=True):  # a provider may echo the key back
        text = text.replace(secret, "<redacted>")
    return " ".join(text.split())[:600]


def _http_error(status: int, raw: bytes, redact: tuple[str, ...] = ()) -> PlannerError:
    """The detail of an OpenAI-style error body (see _error_detail), else the start of the body text; never the request or the key."""
    try:
        err = json.loads(raw)["error"]
        err["message"]
    except (ValueError, KeyError, IndexError, TypeError):
        err = raw.decode("utf-8", "replace")
    detail = _error_detail(err, redact)
    return PlannerError(f"planner returned HTTP {status}" + (f": {detail}" if detail else ""))


_MISSING = object()


def _field(entry: dict, field: str):
    """The dotted field's value in a nested dict, or _MISSING when a step is absent."""
    value = entry
    for step in field.split("."):
        if not isinstance(value, dict) or step not in value:
            return _MISSING
        value = value[step]
    return value


def _excluded(entry: dict, rules: list) -> bool:
    for rule in rules:
        value = _field(entry, rule["field"])
        if value is _MISSING:
            continue
        if "contains" in rule:
            hit = isinstance(value, str) and rule["contains"].lower() in value.lower()
        elif isinstance(rule["equals"], bool):
            hit = type(value) is bool and value == rule["equals"]  # 1 == True must not match
        else:
            hit = value == rule["equals"]
        if hit:
            return True
    return False


class _NoRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        return None  # a redirect would carry the Authorization header to another URL


_OPENER = urllib.request.build_opener(_NoRedirect)


def list_provider_models(prov: dict, timeout_s: float = 5.0) -> list[str]:
    """The model ids a provider lists at GET /models, without its exclude rules, sorted."""
    auth, _ = auth_header(prov)
    request = urllib.request.Request(prov["base_url"].rstrip("/") + "/models", headers={"Authorization": auth})
    try:
        with _OPENER.open(request, timeout=timeout_s) as resp:
            raw = resp.read()
    except urllib.error.HTTPError as e:  # before OSError: HTTPError is one
        raise PlannerError(f"model list returned HTTP {e.code}") from e
    except (OSError, ValueError, http.client.HTTPException) as e:
        raise PlannerError(f"model list failed: {type(e).__name__}") from e
    try:
        data = json.loads(raw)
    except ValueError as e:
        raise PlannerError("model list is not an OpenAI-style list") from e
    if not isinstance(data, dict) or not isinstance(data.get("data"), list):
        raise PlannerError("model list is not an OpenAI-style list")
    rules = prov.get("exclude", [])
    ids = [entry["id"] for entry in data["data"]
           if isinstance(entry, dict) and isinstance(entry.get("id"), str) and entry["id"]
           and not _excluded(entry, rules)]
    return sorted(ids)


def _remaining(deadline: float) -> float:
    left = deadline - time.monotonic()
    if left <= 0:
        raise PlannerError("planner did not respond within timeout")
    return left


def _messages(system: str, user_text: str | list[str], image_png: bytes | list[bytes] | None,
              system_cache_control: dict | None = None) -> list[dict]:
    """A list is one user message per part; only the last part carries the image(s).
    image_png: None or [] for no image, one PNG's bytes, or a list of PNGs (one image part each, in order).
    With system_cache_control, the system prompt is one text part carrying that cache_control (a provider's prompt-caching marker)."""
    if isinstance(user_text, str):
        parts = [user_text]
    else:
        if not user_text:
            raise ValueError("user_text must not be empty")
        parts = user_text
    sys_content = system if system_cache_control is None else [
        {"type": "text", "text": system, "cache_control": system_cache_control}]  # a provider's explicit cache breakpoint
    messages = [{"role": "system", "content": sys_content}]
    messages += [{"role": "user", "content": part} for part in parts[:-1]]
    last = [{"type": "text", "text": parts[-1]}]
    images = [image_png] if isinstance(image_png, bytes) else (image_png or [])
    for png in images:
        url = "data:image/png;base64," + base64.b64encode(png).decode()
        last.append({"type": "image_url", "image_url": {"url": url}})
    messages.append({"role": "user", "content": last})
    return messages


@dataclass(frozen=True)
class PlanResult:
    data: dict
    reasoning: str | None
    latency_s: float
    prompt_tokens: int | None
    completion_tokens: int | None
    tokens_per_s: float | None
    ttft_s: float | None = None  # seconds to the first streamed token; None when not streaming
    finish_reason: str | None = None  # the server's finish_reason, e.g. "stop" or "length"
    cost_usd: float = 0.0  # dollars for this call; 0.0 for a local model
    trailing_text: bool = False  # the reply had non-whitespace text after its first JSON object, which was ignored


def _plan_result(content, reasoning, latency_s, usage: dict, timings: dict, *,
                 ttft_s: float | None = None, finish_reason: str | None = None,
                 cost_usd: float = 0.0) -> PlanResult:
    if not content:
        raise PlannerError("planner returned empty content")
    if not isinstance(content, str):
        raise PlannerError("planner content is not JSON: not a string")
    text = content.strip()
    try:
        data, end = json.JSONDecoder().raw_decode(text)
    except ValueError as e:
        raise PlannerError(f"planner content is not JSON: {e}") from e
    if not isinstance(data, dict):
        raise PlannerError("planner content is not a JSON object")
    trailing = bool(text[end:].strip())  # e.g. a provider that does not enforce the schema writes on after the object
    return PlanResult(
        data=data,
        reasoning=reasoning,
        latency_s=latency_s,
        prompt_tokens=usage.get("prompt_tokens"),
        completion_tokens=usage.get("completion_tokens"),
        tokens_per_s=timings.get("predicted_per_second"),
        ttft_s=ttft_s,
        finish_reason=finish_reason,
        cost_usd=cost_usd,
        trailing_text=trailing,
    )


class PlannerClient:
    """Calls a planner model on an OpenAI-compatible chat endpoint (LM Studio, or a remote profile's endpoint)."""

    def __init__(self, base_url: str, model: str, api_key: str | None, timeout_s: float,
                 on_cost: Callable[[str, float], None] | None = None):
        self.base_url = base_url.rstrip("/")
        self.model = model
        self.api_key = api_key
        self.timeout_s = timeout_s
        self.on_cost = on_cost  # called with (model, cost_usd) once per parsed call

    def _post(self, url: str, payload: bytes, headers: dict, deadline: float,
              on_line: Callable[[bytes], None] | None = None, redact: tuple[str, ...] = ()) -> bytes:
        """POST and return the 200 body. deadline (monotonic) bounds the whole call.

        With on_line, each raw line of the body is passed to it as it arrives and b"" is returned.
        """
        parts = urllib.parse.urlsplit(url)
        path = parts.path + (f"?{parts.query}" if parts.query else "")
        connect = http.client.HTTPSConnection if parts.scheme == "https" else http.client.HTTPConnection
        conn = connect(parts.hostname, parts.port, timeout=_remaining(deadline))
        timed_out = threading.Event()
        timer = None
        try:
            conn.connect()
            sock = conn.sock  # kept: the response still reads from it after conn.close()

            def expire():
                # A per-read timeout never fires on a slow drip, so cut the socket at the deadline.
                timed_out.set()
                try:
                    sock.shutdown(socket.SHUT_RDWR)
                except OSError:
                    pass  # already finished or closed

            timer = threading.Timer(_remaining(deadline), expire)
            timer.daemon = True  # a pending deadline must not hold the interpreter open at exit
            timer.start()
            conn.request("POST", path, body=payload, headers=headers)
            resp = conn.getresponse()
            if resp.status != 200:
                try:
                    raw = resp.read()
                except (OSError, http.client.HTTPException):
                    raw = b""  # unreadable: the status alone
                raise _http_error(resp.status, raw, redact)
            if on_line is None:
                body = resp.read()  # IncompleteRead if the server closes before Content-Length
            else:
                for line in resp:
                    on_line(line)
                body = b""
            if timed_out.is_set():  # shutdown ended a read that returned partial data
                raise PlannerError("planner call exceeded timeout_s")
            return body
        except (OSError, http.client.HTTPException) as e:  # refused, reset, bad status line
            if timed_out.is_set():
                raise PlannerError("planner call exceeded timeout_s") from e
            raise PlannerError(f"planner request failed: {e}") from e
        finally:
            if timer is not None:
                timer.cancel()
            conn.close()

    def complete_json(
        self,
        system: str,
        user_text: str | list[str],
        image_png: bytes | list[bytes] | None,
        schema: dict,
        max_tokens: int = 16384,
        reasoning: str = "on",
        on_partial: Callable[[str], None] | None = None,
    ) -> PlanResult:
        if reasoning not in ("on", "off"):
            raise ValueError(f"reasoning must be 'on' or 'off', not {reasoning!r}")
        # LM Studio's thinking switch, the same for every model: only "none" turns thinking off ("off"
        # is HTTP 400), any other level means on, and enable_thinking is ignored. Per-model sampling,
        # and an override of this switch for a model that ignores it, come from model_profiles/,
        # looked up by the exact model id on every call so a hot-swapped model gets its own.
        try:
            prov = provider(self.model)
            prices = price(self.model) if prov is not None else None
            settings = request_settings(self.model, reasoning)
            cache = system_cache_control(self.model)
            strict = strict_schema(self.model)
        except (OSError, ValueError) as e:
            raise PlannerError(f"model profile: {e}") from e
        messages = _messages(system, user_text, image_png, cache)
        body = {
            "model": self.model,
            "messages": messages,
            "response_format": {
                "type": "json_schema",
                "json_schema": {"name": "plan", "schema": schema},
            },
            "max_tokens": max_tokens,
        }
        if strict:  # the profile's endpoint enforces the schema only in strict mode
            body["response_format"]["json_schema"]["strict"] = True
        if prov is None:
            body["reasoning_effort"] = "none" if reasoning == "off" else "medium"
            url = self.base_url + "/v1/chat/completions"
            auth = f"Bearer {self.api_key}" if self.api_key else None
            redact = (self.api_key,) if self.api_key else ()
        else:
            # A remote model's profile sets its own thinking switch, so LM Studio's field is not sent.
            url = prov["base_url"].rstrip("/") + "/chat/completions"
            body["model"] = prov["model"]  # the id the provider knows, e.g. without its listed-provider prefix
            auth, redact = auth_header(prov)
        body |= settings
        headers = {"Content-Type": "application/json"}
        if auth:
            headers["Authorization"] = auth

        if on_partial is None:
            start = time.monotonic()
            raw = self._post(url, json.dumps(body).encode(), headers, start + self.timeout_s, redact=redact)
            latency_s = time.monotonic() - start
            try:
                msg = json.loads(raw)
                message = msg["choices"][0]["message"]
                content = message["content"]
                finish_reason = msg["choices"][0].get("finish_reason")
            except (ValueError, KeyError, IndexError, TypeError) as e:
                raise PlannerError(f"malformed planner response: {e!r}") from e
            usage = msg.get("usage") or {}
            cost_usd = _cost_usd(usage, prices)
            if self.on_cost is not None:
                self.on_cost(self.model, cost_usd)
            if finish_reason == "length":
                raise ReplyCutOff(f"reply hit the {max_tokens}-token limit", latency_s,
                                  usage.get("prompt_tokens"), usage.get("completion_tokens"), cost_usd=cost_usd)
            timings = msg.get("timings") or {}  # server extension, not in the OpenAI API
            return _plan_result(content, message.get("reasoning_content"), latency_s, usage, timings,
                                finish_reason=finish_reason, cost_usd=cost_usd)

        body |= {"stream": True, "stream_options": {"include_usage": True}}
        pieces: list[str] = []
        reasoning_pieces: list[str] = []
        usage: dict = {}
        timings: dict = {}
        finish: list[str] = []
        first: list[float] = []  # monotonic time of the first content or reasoning token

        def on_line(line: bytes) -> None:
            line = line.strip()
            if not line.startswith(b"data:"):  # blank separators and ": keep-alive" comments
                return
            payload = line[len(b"data:"):].strip()
            if payload == b"[DONE]":
                return
            try:
                chunk = json.loads(payload)
            except ValueError as e:
                raise PlannerError(f"malformed stream chunk: {e}") from e
            if not isinstance(chunk, dict):
                raise PlannerError("malformed stream chunk")
            if chunk.get("error") is not None:
                raise PlannerError(f"planner stream error: {_error_detail(chunk['error'], redact)}")
            if isinstance(chunk.get("usage"), dict):
                usage.update(chunk["usage"])
            if isinstance(chunk.get("timings"), dict):
                timings.update(chunk["timings"])
            choices = chunk.get("choices") or []
            if not isinstance(choices, list):
                raise PlannerError("malformed stream chunk")
            for item in choices:
                if not isinstance(item, dict):
                    raise PlannerError("malformed stream chunk")
                if isinstance(item.get("finish_reason"), str):
                    finish.append(item["finish_reason"])
                delta = item.get("delta") or {}
                if not isinstance(delta, dict):
                    raise PlannerError("malformed stream chunk")
                if not first and any(isinstance(delta.get(k), str) and delta[k]
                                     for k in ("content", "reasoning_content")):
                    first.append(time.monotonic())
                if isinstance(delta.get("content"), str) and delta["content"]:
                    pieces.append(delta["content"])
                    on_partial("".join(pieces))
                if isinstance(delta.get("reasoning_content"), str) and delta["reasoning_content"]:
                    reasoning_pieces.append(delta["reasoning_content"])

        start = time.monotonic()
        self._post(url, json.dumps(body).encode(), headers, start + self.timeout_s, on_line, redact)
        latency_s = time.monotonic() - start
        ttft_s = first[0] - start if first else None
        finish_reason = finish[-1] if finish else None
        cost_usd = _cost_usd(usage, prices)
        if self.on_cost is not None:
            self.on_cost(self.model, cost_usd)
        if "length" in finish:  # the server stopped at max_tokens: the JSON is incomplete
            raise ReplyCutOff(f"reply hit the {max_tokens}-token limit", latency_s,
                              usage.get("prompt_tokens"), usage.get("completion_tokens"), ttft_s=ttft_s,
                              cost_usd=cost_usd)
        return _plan_result(
            "".join(pieces), "".join(reasoning_pieces) or None, latency_s, usage, timings,
            ttft_s=ttft_s, finish_reason=finish_reason, cost_usd=cost_usd,
        )
