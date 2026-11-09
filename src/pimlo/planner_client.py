import base64
import http.client
import json
import socket
import threading
import time
import urllib.parse
from dataclasses import dataclass


class PlannerError(Exception):
    """The planner was unreachable, too slow, or returned no usable JSON plan."""


def _remaining(deadline: float) -> float:
    left = deadline - time.monotonic()
    if left <= 0:
        raise PlannerError("planner did not respond within timeout")
    return left


@dataclass(frozen=True)
class PlanResult:
    data: dict
    reasoning: str | None
    latency_s: float
    prompt_tokens: int | None
    completion_tokens: int | None
    tokens_per_s: float | None


class PlannerClient:
    """Calls the Bonsai planner on an OpenAI-compatible chat endpoint (LM Studio)."""

    def __init__(self, base_url: str, model: str, api_key: str | None, timeout_s: float):
        self.base_url = base_url.rstrip("/")
        self.model = model
        self.api_key = api_key
        self.timeout_s = timeout_s

    def _post(self, payload: bytes, headers: dict, deadline: float) -> bytes:
        """POST and return the 200 body. deadline (monotonic) bounds the whole call."""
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
            body = resp.read()  # IncompleteRead if the server closes before Content-Length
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
        user_text: str,
        image_png: bytes | None,
        schema: dict,
        max_tokens: int = 16384,
        reasoning: str = "on",
    ) -> PlanResult:
        if reasoning not in ("on", "off"):
            raise ValueError(f"reasoning must be 'on' or 'off', not {reasoning!r}")
        user_content = [{"type": "text", "text": user_text}]
        if image_png is not None:
            url = "data:image/png;base64," + base64.b64encode(image_png).decode()
            user_content.append({"type": "image_url", "image_url": {"url": url}})
        body = {
            "model": self.model,
            "messages": [
                {"role": "system", "content": system},
                {"role": "user", "content": user_content},
            ],
            "response_format": {
                "type": "json_schema",
                "json_schema": {"name": "plan", "schema": schema},
            },
            "max_tokens": max_tokens,
        }
        # Sampling values are PrismML's per-mode recommendations for Bonsai. LM Studio only
        # accepts reasoning_effort "none" for off (it maps to the model's reasoning=off; "off" is
        # HTTP 400) and treats any other level as on; enable_thinking is ignored.
        if reasoning == "off":
            body |= {"reasoning_effort": "none", "temperature": 0.7, "top_p": 0.8, "top_k": 20,
                     "min_p": 0.0, "presence_penalty": 1.5}
        else:
            body |= {"reasoning_effort": "medium", "temperature": 1.0, "top_p": 0.95, "top_k": 20,
                     "min_p": 0.0}
        headers = {"Content-Type": "application/json"}
        if self.api_key:
            headers["Authorization"] = f"Bearer {self.api_key}"

        start = time.monotonic()
        raw = self._post(json.dumps(body).encode(), headers, start + self.timeout_s)
        latency_s = time.monotonic() - start

        try:
            msg = json.loads(raw)
            message = msg["choices"][0]["message"]
            content = message["content"]
        except (ValueError, KeyError, IndexError, TypeError) as e:
            raise PlannerError(f"malformed planner response: {e!r}") from e
        if not content:
            raise PlannerError("planner returned empty content")
        try:
            data = json.loads(content)
        except (ValueError, TypeError) as e:
            raise PlannerError(f"planner content is not JSON: {e}") from e
        if not isinstance(data, dict):
            raise PlannerError("planner content is not a JSON object")

        usage = msg.get("usage") or {}
        timings = msg.get("timings") or {}  # llama-server extension
        return PlanResult(
            data=data,
            reasoning=message.get("reasoning_content"),
            latency_s=latency_s,
            prompt_tokens=usage.get("prompt_tokens"),
            completion_tokens=usage.get("completion_tokens"),
            tokens_per_s=timings.get("predicted_per_second"),
        )
