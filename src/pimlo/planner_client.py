import base64
import http.client
import json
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
    """Calls the Bonsai planner on llama-server's OpenAI-compatible chat endpoint."""

    def __init__(self, base_url: str, api_key: str | None, timeout_s: float):
        self.base_url = base_url.rstrip("/")
        self.api_key = api_key
        self.timeout_s = timeout_s

    def _post(self, payload: bytes, headers: dict, deadline: float) -> bytes:
        """POST and return the 200 body. deadline (monotonic) bounds connect, headers and body together."""
        url = urllib.parse.urlsplit(self.base_url)
        conn = http.client.HTTPConnection(url.hostname, url.port, timeout=_remaining(deadline))
        try:
            conn.connect()
            sock = conn.sock  # kept: the response still reads from it after conn.close()
            sock.settimeout(_remaining(deadline))
            conn.request("POST", url.path + "/v1/chat/completions", body=payload, headers=headers)
            resp = conn.getresponse()
            if resp.status != 200:
                raise PlannerError(f"planner returned HTTP {resp.status}")
            chunks = []
            while not resp.isclosed():  # reading the last byte closes the socket
                sock.settimeout(_remaining(deadline))  # each recv waits at most the time left
                chunk = resp.read1(65536)
                if not chunk:
                    break
                chunks.append(chunk)
            if resp.length:  # server closed before sending the declared Content-Length
                raise PlannerError("planner response was truncated")
            return b"".join(chunks)
        except (OSError, http.client.HTTPException) as e:  # refused, reset, timeout, bad status line
            raise PlannerError(f"planner request failed: {e}") from e
        finally:
            conn.close()

    def complete_json(
        self,
        system: str,
        user_text: str,
        image_png: bytes | None,
        schema: dict,
        max_tokens: int = 16384,
    ) -> PlanResult:
        user_content = [{"type": "text", "text": user_text}]
        if image_png is not None:
            url = "data:image/png;base64," + base64.b64encode(image_png).decode()
            user_content.append({"type": "image_url", "image_url": {"url": url}})
        body = {
            "model": "bonsai",
            "messages": [
                {"role": "system", "content": system},
                {"role": "user", "content": user_content},
            ],
            "response_format": {
                "type": "json_schema",
                "json_schema": {"name": "plan", "schema": schema},
            },
            "reasoning_effort": "medium",
            "max_tokens": max_tokens,
            # Sampling values from PrismML's thinking-mode recommendation for Bonsai.
            "temperature": 1.0,
            "top_p": 0.95,
            "top_k": 20,
            "min_p": 0.0,
        }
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
