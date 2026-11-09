import base64
import json
import socket
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from types import SimpleNamespace

import pytest

from pimlo.planner_client import PlannerClient, PlannerError

DEFAULT_BODY = {"choices": [{"message": {"content": '{"goal": "x"}'}}]}


class FakeServer:
    """Stdlib HTTP server on a random port. Records the last POST, replies with a configured body."""

    def __init__(self):
        self.last = None
        self._body = DEFAULT_BODY
        self._status = 200
        self._delay_s = 0.0
        self._raw = None
        fake = self

        class Handler(BaseHTTPRequestHandler):
            def do_POST(self):
                raw = self.rfile.read(int(self.headers.get("Content-Length", 0)))
                fake.last = SimpleNamespace(
                    path=self.path, headers=self.headers, json=json.loads(raw)
                )
                if fake._delay_s:
                    time.sleep(fake._delay_s)
                try:
                    if fake._raw is not None:  # verbatim bytes, paused between writes
                        chunks, interval_s = fake._raw
                        for chunk in chunks:
                            self.wfile.write(chunk)
                            self.wfile.flush()
                            time.sleep(interval_s)
                        return
                    body = fake._body
                    payload = body if isinstance(body, (str, bytes)) else json.dumps(body)
                    payload = payload.encode() if isinstance(payload, str) else payload
                    self.send_response(fake._status)
                    self.send_header("Content-Type", "application/json")
                    self.send_header("Content-Length", str(len(payload)))
                    self.end_headers()
                    self.wfile.write(payload)
                except (BrokenPipeError, ConnectionResetError):
                    pass  # client gave up (timeout test)

            def log_message(self, *args):
                pass

        self._server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        self._server.daemon_threads = True
        self.url = f"http://127.0.0.1:{self._server.server_address[1]}"
        # poll_interval: shutdown() otherwise waits up to 0.5 s per test
        threading.Thread(
            target=self._server.serve_forever, kwargs={"poll_interval": 0.05}, daemon=True
        ).start()

    def reply(self, body, status=200, delay_s=0.0):
        self._body, self._status, self._delay_s, self._raw = body, status, delay_s, None

    def reply_raw(self, chunks, interval_s=0.0):
        """Write these byte chunks verbatim, pausing interval_s between them, then close."""
        self._raw = (chunks, interval_s)

    def close(self):
        self._server.shutdown()
        self._server.server_close()


@pytest.fixture
def fake_server():
    server = FakeServer()
    yield server
    server.close()


def envelope(content, **extra):
    return {"choices": [{"message": {"content": content}}], **extra}


def test_request_shape(fake_server):
    c = PlannerClient(fake_server.url, "m", "k", 5)
    c.complete_json("sys", "hi", b"\x89PNG..", {"type": "object"})
    req = fake_server.last
    assert req.path == "/v1/chat/completions"
    assert req.headers["Authorization"] == "Bearer k"
    body = req.json
    assert body["model"] == "m"
    assert body["reasoning_effort"] == "medium"
    assert body["response_format"]["type"] == "json_schema"
    assert body["response_format"]["json_schema"]["schema"] == {"type": "object"}
    assert (body["temperature"], body["top_p"], body["top_k"], body["min_p"]) == (1.0, 0.95, 20, 0.0)
    assert body["max_tokens"] == 16384
    assert body["messages"][0] == {"role": "system", "content": "sys"}
    img = body["messages"][1]["content"][1]["image_url"]["url"]
    assert img == "data:image/png;base64," + base64.b64encode(b"\x89PNG..").decode()


def test_parses_content_usage_and_timings(fake_server):
    fake_server.reply(
        {
            "choices": [{"message": {"content": '{"goal": "x"}', "reasoning_content": "because"}}],
            "usage": {"prompt_tokens": 900, "completion_tokens": 120},
            "timings": {"predicted_per_second": 31.5},
        }
    )
    r = PlannerClient(fake_server.url, "m", None, 5).complete_json("s", "u", None, {})
    assert r.data == {"goal": "x"} and r.reasoning == "because"
    assert (r.prompt_tokens, r.completion_tokens, r.tokens_per_s) == (900, 120, 31.5)
    assert r.latency_s >= 0


def test_missing_optional_fields_are_none(fake_server):
    fake_server.reply(envelope('{"goal": "x"}'))
    r = PlannerClient(fake_server.url, "m", None, 5).complete_json("s", "u", None, {})
    assert r.reasoning is None
    assert (r.prompt_tokens, r.completion_tokens, r.tokens_per_s) == (None, None, None)


def test_no_api_key_omits_auth_header(fake_server):
    PlannerClient(fake_server.url, "m", None, 5).complete_json("s", "u", None, {})
    assert "Authorization" not in fake_server.last.headers


def test_no_image_sends_text_only(fake_server):
    PlannerClient(fake_server.url, "m", None, 5).complete_json("s", "u", None, {})
    parts = fake_server.last.json["messages"][1]["content"]
    assert [p["type"] for p in parts] == ["text"]


def test_empty_content(fake_server):
    fake_server.reply(envelope(""))
    with pytest.raises(PlannerError):
        PlannerClient(fake_server.url, "m", None, 5).complete_json("s", "u", None, {})


def test_non_json_content(fake_server):
    fake_server.reply(envelope("Sure! goal: x"))
    with pytest.raises(PlannerError):
        PlannerClient(fake_server.url, "m", None, 5).complete_json("s", "u", None, {})


def test_non_object_json_content(fake_server):
    fake_server.reply(envelope("[1, 2]"))
    with pytest.raises(PlannerError):
        PlannerClient(fake_server.url, "m", None, 5).complete_json("s", "u", None, {})


def test_malformed_envelope(fake_server):
    fake_server.reply({"choices": []})
    with pytest.raises(PlannerError):
        PlannerClient(fake_server.url, "m", None, 5).complete_json("s", "u", None, {})


def test_non_json_http_body(fake_server):
    fake_server.reply("<html>nope</html>")
    with pytest.raises(PlannerError):
        PlannerClient(fake_server.url, "m", None, 5).complete_json("s", "u", None, {})


def test_http_500(fake_server):
    fake_server.reply({"error": "boom"}, status=500)
    with pytest.raises(PlannerError, match="500"):
        PlannerClient(fake_server.url, "m", None, 5).complete_json("s", "u", None, {})


def test_http_error_does_not_leak_api_key(fake_server):
    fake_server.reply({"error": "boom"}, status=500)
    with pytest.raises(PlannerError) as exc:
        PlannerClient(fake_server.url, "m", "sk-secret-123", 5).complete_json("s", "u", None, {})
    assert "sk-secret-123" not in str(exc.value)


def test_timeout_raises_within_deadline(fake_server):
    fake_server.reply(DEFAULT_BODY, delay_s=2)
    start = time.monotonic()
    with pytest.raises(PlannerError):
        PlannerClient(fake_server.url, "m", None, 0.3).complete_json("s", "u", None, {})
    assert time.monotonic() - start < 1.5


def test_deadline_timer_is_daemon(fake_server, monkeypatch):
    # A non-daemon timer would keep the process alive for up to timeout_s after the call returns.
    timers = []

    class RecordingTimer(threading.Timer):
        def __init__(self, *args, **kwargs):
            super().__init__(*args, **kwargs)
            timers.append(self)

    monkeypatch.setattr(threading, "Timer", RecordingTimer)
    fake_server.reply(DEFAULT_BODY, delay_s=2)
    with pytest.raises(PlannerError):
        PlannerClient(fake_server.url, "m", None, 0.3).complete_json("s", "u", None, {})
    assert len(timers) == 1 and timers[0].daemon is True


def test_connection_refused():
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        port = s.getsockname()[1]  # bound then closed: nothing listens on it
    with pytest.raises(PlannerError):
        PlannerClient(f"http://127.0.0.1:{port}", "m", None, 5).complete_json("s", "u", None, {})


def test_dribbled_body_respects_total_deadline(fake_server):
    # Headers, then one byte every 0.1 s for ~2 s: each read arrives well inside timeout_s,
    # so only a total deadline can stop it.
    head = b"HTTP/1.1 200 OK\r\nContent-Type: application/json\r\nContent-Length: 1000\r\n\r\n"
    fake_server.reply_raw([head] + [b"x"] * 20, interval_s=0.1)
    start = time.monotonic()
    with pytest.raises(PlannerError):
        PlannerClient(fake_server.url, "m", None, 0.5).complete_json("s", "u", None, {})
    assert time.monotonic() - start < 1.5


def test_connection_closed_mid_response_raises(fake_server):
    fake_server.reply_raw([b"HTTP/1.1 200 OK\r\nContent-Length: 100\r\n\r\n", b'{"choices"'])
    with pytest.raises(PlannerError):
        PlannerClient(fake_server.url, "m", None, 5).complete_json("s", "u", None, {})


def test_malformed_status_line_raises(fake_server):
    fake_server.reply_raw([b"NOT HTTP AT ALL\r\n\r\n"])
    with pytest.raises(PlannerError):
        PlannerClient(fake_server.url, "m", None, 5).complete_json("s", "u", None, {})


def test_reasoning_off_uses_none_and_instruct_sampling(fake_server):
    c = PlannerClient(fake_server.url, "m", None, 5)
    c.complete_json("s", "u", None, {})
    body = fake_server.last.json
    assert body["reasoning_effort"] == "medium" and "presence_penalty" not in body
    c.complete_json("s", "u", None, {}, reasoning="off")
    body = fake_server.last.json
    # LM Studio maps "none" to its model-level reasoning=off ("off" itself is HTTP 400).
    assert body["reasoning_effort"] == "none"
    assert (body["temperature"], body["top_p"], body["top_k"], body["min_p"]) == (0.7, 0.8, 20, 0.0)
    assert body["presence_penalty"] == 1.5


def test_reasoning_rejects_unknown_value(fake_server):
    with pytest.raises(ValueError):
        PlannerClient(fake_server.url, "m", None, 5).complete_json("s", "u", None, {}, reasoning="low")


def test_dribbled_headers_respect_total_deadline(fake_server):
    # Status line, then one header byte every 0.1 s and no blank line: getresponse() keeps
    # reading, and no single read waits longer than timeout_s.
    fake_server.reply_raw([b"HTTP/1.1 200 OK\r\n", b"X-Pad: "] + [b"a"] * 20, interval_s=0.1)
    start = time.monotonic()
    with pytest.raises(PlannerError, match="exceeded timeout_s"):
        PlannerClient(fake_server.url, "m", None, 0.5).complete_json("s", "u", None, {})
    assert time.monotonic() - start < 1.5
