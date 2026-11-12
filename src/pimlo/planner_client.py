import base64
import http.client
import json
import socket
import threading
import time
import urllib.parse
from collections.abc import Callable
from dataclasses import dataclass

from pimlo.model_profiles import request_settings


class PlannerError(Exception):
    """The planner was unreachable, too slow, or returned no usable JSON plan."""


class ReplyCutOff(PlannerError):
    """The reply hit max_tokens: the JSON is incomplete. Carries the call's latency, token counts and ttft_s."""

    def __init__(self, message: str, latency_s: float, prompt_tokens: int | None, completion_tokens: int | None,
                 ttft_s: float | None = None):
        super().__init__(message)
        self.latency_s = latency_s
        self.prompt_tokens = prompt_tokens
        self.completion_tokens = completion_tokens
        self.ttft_s = ttft_s


def _remaining(deadline: float) -> float:
    left = deadline - time.monotonic()
    if left <= 0:
        raise PlannerError("planner did not respond within timeout")
    return left


def _messages(system: str, user_text: str | list[str], image_png: bytes | list[bytes] | None) -> list[dict]:
    """A list is one user message per part; only the last part carries the image(s).

    image_png: None or [] for no image, one PNG's bytes, or a list of PNGs (one image part each, in order).
    """
    if isinstance(user_text, str):
        parts = [user_text]
    else:
        if not user_text:
            raise ValueError("user_text must not be empty")
        parts = user_text
    messages = [{"role": "system", "content": system}]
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


def _plan_result(content, reasoning, latency_s, usage: dict, timings: dict, *,
                 ttft_s: float | None = None, finish_reason: str | None = None) -> PlanResult:
    if not content:
        raise PlannerError("planner returned empty content")
    try:
        data = json.loads(content)
    except (ValueError, TypeError) as e:
        raise PlannerError(f"planner content is not JSON: {e}") from e
    if not isinstance(data, dict):
        raise PlannerError("planner content is not a JSON object")
    return PlanResult(
        data=data,
        reasoning=reasoning,
        latency_s=latency_s,
        prompt_tokens=usage.get("prompt_tokens"),
        completion_tokens=usage.get("completion_tokens"),
        tokens_per_s=timings.get("predicted_per_second"),
        ttft_s=ttft_s,
        finish_reason=finish_reason,
    )


class PlannerClient:
    """Calls a planner model on an OpenAI-compatible chat endpoint (LM Studio)."""

    def __init__(self, base_url: str, model: str, api_key: str | None, timeout_s: float):
        self.base_url = base_url.rstrip("/")
        self.model = model
        self.api_key = api_key
        self.timeout_s = timeout_s

    def _post(self, payload: bytes, headers: dict, deadline: float,
              on_line: Callable[[bytes], None] | None = None) -> bytes:
        """POST and return the 200 body. deadline (monotonic) bounds the whole call.

        With on_line, each raw line of the body is passed to it as it arrives and b"" is returned.
        """
        url = urllib.parse.urlsplit(self.base_url)
        conn = http.client.HTTPConnection(url.hostname, url.port, timeout=_remaining(deadline))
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
            conn.request("POST", url.path + "/v1/chat/completions", body=payload, headers=headers)
            resp = conn.getresponse()
            if resp.status != 200:
                raise PlannerError(f"planner returned HTTP {resp.status}")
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
        messages = _messages(system, user_text, image_png)
        body = {
            "model": self.model,
            "messages": messages,
            "response_format": {
                "type": "json_schema",
                "json_schema": {"name": "plan", "schema": schema},
            },
            "max_tokens": max_tokens,
        }
        # LM Studio's thinking switch, the same for every model: only "none" turns thinking off ("off"
        # is HTTP 400), any other level means on, and enable_thinking is ignored. Per-model sampling,
        # and an override of this switch for a model that ignores it, come from model_profiles/,
        # looked up by the exact model id on every call so a hot-swapped model gets its own.
        body["reasoning_effort"] = "none" if reasoning == "off" else "medium"
        try:
            body |= request_settings(self.model, reasoning)
        except (OSError, ValueError) as e:
            raise PlannerError(f"model profile: {e}") from e
        headers = {"Content-Type": "application/json"}
        if self.api_key:
            headers["Authorization"] = f"Bearer {self.api_key}"

        if on_partial is None:
            start = time.monotonic()
            raw = self._post(json.dumps(body).encode(), headers, start + self.timeout_s)
            latency_s = time.monotonic() - start
            try:
                msg = json.loads(raw)
                message = msg["choices"][0]["message"]
                content = message["content"]
                finish_reason = msg["choices"][0].get("finish_reason")
            except (ValueError, KeyError, IndexError, TypeError) as e:
                raise PlannerError(f"malformed planner response: {e!r}") from e
            usage = msg.get("usage") or {}
            if finish_reason == "length":
                raise ReplyCutOff(f"reply hit the {max_tokens}-token limit", latency_s,
                                  usage.get("prompt_tokens"), usage.get("completion_tokens"))
            timings = msg.get("timings") or {}  # server extension, not in the OpenAI API
            return _plan_result(content, message.get("reasoning_content"), latency_s, usage, timings,
                                finish_reason=finish_reason)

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
                raise PlannerError(f"planner stream error: {chunk['error']}")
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
        self._post(json.dumps(body).encode(), headers, start + self.timeout_s, on_line)
        latency_s = time.monotonic() - start
        ttft_s = first[0] - start if first else None
        finish_reason = finish[-1] if finish else None
        if "length" in finish:  # the server stopped at max_tokens: the JSON is incomplete
            raise ReplyCutOff(f"reply hit the {max_tokens}-token limit", latency_s,
                              usage.get("prompt_tokens"), usage.get("completion_tokens"), ttft_s=ttft_s)
        return _plan_result(
            "".join(pieces), "".join(reasoning_pieces) or None, latency_s, usage, timings,
            ttft_s=ttft_s, finish_reason=finish_reason,
        )
