import base64
import http.client
import json
import logging
import socket
import threading
import time
import urllib.parse
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from types import SimpleNamespace

import pytest

from openai_stub import OpenAIStub
from pimlo import config
from pimlo.planner_client import PlannerClient, PlannerError, ReplyCutOff, _messages, auth_header, list_provider_models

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
                self._reply()

            def do_GET(self):
                fake.last = SimpleNamespace(path=self.path, headers=self.headers, json=None)
                self._reply()

            def _reply(self):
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
    assert not {"temperature", "top_p", "top_k", "min_p", "presence_penalty"} & body.keys()  # "m" has no profile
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


SAMPLING = {"temperature", "top_p", "top_k", "min_p", "presence_penalty"}


def test_reasoning_switch_is_the_same_for_every_model(fake_server):
    c = PlannerClient(fake_server.url, "m", None, 5)
    c.complete_json("s", "u", None, {})
    assert fake_server.last.json["reasoning_effort"] == "medium"
    c.complete_json("s", "u", None, {}, reasoning="off")
    body = fake_server.last.json
    # LM Studio maps "none" to its model-level reasoning=off ("off" itself is HTTP 400).
    assert body["reasoning_effort"] == "none"
    assert not SAMPLING & body.keys()  # no profile: the server's defaults apply


def test_profile_sampling_per_mode(fake_server):
    c = PlannerClient(fake_server.url, "ternary-bonsai-2-9b", None, 5)
    c.complete_json("s", "u", None, {}, reasoning="off")
    body = fake_server.last.json
    assert body["reasoning_effort"] == "none"
    assert {k: body[k] for k in SAMPLING} == {"temperature": 0.7, "top_p": 0.8, "top_k": 20, "min_p": 0.0,
                                              "presence_penalty": 1.5}
    c.complete_json("s", "u", None, {})
    body = fake_server.last.json
    assert body["reasoning_effort"] == "medium" and "presence_penalty" not in body
    assert (body["temperature"], body["top_p"], body["top_k"], body["min_p"]) == (1.0, 0.95, 20, 0.0)


def test_hot_swapped_model_gets_its_own_profile(fake_server):
    c = PlannerClient(fake_server.url, "ternary-bonsai-2-9b", None, 5)
    c.complete_json("s", "u", None, {}, reasoning="off")
    assert fake_server.last.json["presence_penalty"] == 1.5
    c.model = "some-other-model"  # what the admin hot-swap does between turns
    c.complete_json("s", "u", None, {}, reasoning="off")
    body = fake_server.last.json
    assert body["model"] == "some-other-model" and not SAMPLING & body.keys()


def test_profile_can_override_reasoning_switch(fake_server, tmp_path, monkeypatch):
    (tmp_path / "x.json").write_text('{"model": "x", "reasoning_off": {"reasoning_effort": "low", "temperature": 0.2}}')
    monkeypatch.setattr("pimlo.model_profiles.PROFILE_DIR", tmp_path)
    PlannerClient(fake_server.url, "x", None, 5).complete_json("s", "u", None, {}, reasoning="off")
    body = fake_server.last.json
    assert (body["reasoning_effort"], body["temperature"]) == ("low", 0.2)


def test_broken_profile_is_a_planner_error(fake_server, tmp_path, monkeypatch):
    (tmp_path / "bad.json").write_text("{not json")
    monkeypatch.setattr("pimlo.model_profiles.PROFILE_DIR", tmp_path)
    with pytest.raises(PlannerError, match="model profile: bad.json"):
        PlannerClient(fake_server.url, "m", None, 5).complete_json("s", "u", None, {})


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


SSE_HEAD = b"HTTP/1.1 200 OK\r\nContent-Type: text/event-stream\r\nConnection: close\r\n\r\n"


def sse_line(chunk):
    return b"data: " + json.dumps(chunk).encode() + b"\n\n"


def delta(text):
    return {"choices": [{"delta": {"content": text}}]}


def test_streaming_reports_growing_prefixes_and_parses_final_usage(fake_server):
    fake_server.reply_raw(
        [SSE_HEAD]
        + [sse_line(delta(p)) for p in ['{"goal"', ': "x', '"}']]
        + [sse_line({"choices": [], "usage": {"prompt_tokens": 9, "completion_tokens": 4}})]
        + [b"data: [DONE]\n\n"]
    )
    seen = []
    r = PlannerClient(fake_server.url, "m", None, 5).complete_json(
        "s", "u", None, {}, on_partial=seen.append
    )
    assert seen == ['{"goal"', '{"goal": "x', '{"goal": "x"}']
    assert r.data == {"goal": "x"}
    assert (r.prompt_tokens, r.completion_tokens) == (9, 4)
    assert fake_server.last.json["stream"] is True
    assert fake_server.last.json["stream_options"] == {"include_usage": True}


def test_non_streaming_body_has_no_stream_flags(fake_server):
    PlannerClient(fake_server.url, "m", None, 5).complete_json("s", "u", None, {})
    assert "stream" not in fake_server.last.json and "stream_options" not in fake_server.last.json


def test_list_user_text_becomes_one_message_per_part(fake_server):
    PlannerClient(fake_server.url, "m", None, 5).complete_json(
        "sys", ["one", "two", "three"], b"png", {}
    )
    msgs = fake_server.last.json["messages"]
    assert msgs[0] == {"role": "system", "content": "sys"}
    assert msgs[1] == {"role": "user", "content": "one"}
    assert msgs[2] == {"role": "user", "content": "two"}
    assert msgs[3]["role"] == "user" and msgs[3]["content"][0] == {"type": "text", "text": "three"}
    img = msgs[3]["content"][1]
    assert img["type"] == "image_url"
    assert img["image_url"]["url"] == "data:image/png;base64," + base64.b64encode(b"png").decode()
    assert len(msgs) == 4


def test_list_user_text_works_when_streaming(fake_server):
    fake_server.reply_raw([SSE_HEAD, sse_line(delta('{"goal": "x"}')), b"data: [DONE]\n\n"])
    seen = []
    r = PlannerClient(fake_server.url, "m", None, 5).complete_json(
        "sys", ["a", "b"], None, {}, on_partial=seen.append
    )
    assert r.data == {"goal": "x"} and seen[-1] == '{"goal": "x"}'
    msgs = fake_server.last.json["messages"]
    assert msgs[1] == {"role": "user", "content": "a"}
    assert msgs[2]["content"] == [{"type": "text", "text": "b"}]


def test_empty_user_text_list_raises_before_any_request(fake_server):
    with pytest.raises(ValueError, match="user_text must not be empty"):
        PlannerClient(fake_server.url, "m", None, 5).complete_json("s", [], None, {})
    assert fake_server.last is None


def test_malformed_stream_chunk_raises(fake_server):
    fake_server.reply_raw([SSE_HEAD, b"data: {not json\n\n", b"data: [DONE]\n\n"])
    with pytest.raises(PlannerError, match="malformed stream chunk"):
        PlannerClient(fake_server.url, "m", None, 5).complete_json(
            "s", "u", None, {}, on_partial=lambda _: None
        )


def test_error_chunk_in_stream_raises(fake_server):
    fake_server.reply_raw([SSE_HEAD, sse_line({"error": "x"}), b"data: [DONE]\n\n"])
    with pytest.raises(PlannerError, match="planner stream error"):
        PlannerClient(fake_server.url, "m", None, 5).complete_json(
            "s", "u", None, {}, on_partial=lambda _: None
        )


def test_stream_cut_before_json_complete_raises(fake_server):
    # No [DONE] and no more data: the connection simply ends mid-object.
    fake_server.reply_raw([SSE_HEAD, sse_line(delta('{"thought": "a"'))])
    seen = []
    with pytest.raises(PlannerError, match="not JSON"):
        PlannerClient(fake_server.url, "m", None, 5).complete_json(
            "s", "u", None, {}, on_partial=seen.append
        )
    assert seen == ['{"thought": "a"']


def test_slow_drip_stream_respects_deadline(fake_server):
    chunks = [SSE_HEAD] + [sse_line(delta(" ")) for _ in range(15)]
    fake_server.reply_raw(chunks, interval_s=0.1)
    start = time.monotonic()
    with pytest.raises(PlannerError, match="timeout"):
        PlannerClient(fake_server.url, "m", None, 0.3).complete_json(
            "s", "u", None, {}, on_partial=lambda _: None
        )
    assert time.monotonic() - start < 1.5


def test_streaming_http_error_raises(fake_server):
    fake_server.reply({"error": "boom"}, status=500)
    with pytest.raises(PlannerError, match="500"):
        PlannerClient(fake_server.url, "m", None, 5).complete_json(
            "s", "u", None, {}, on_partial=lambda _: None
        )


def test_non_data_stream_lines_are_ignored(fake_server):
    fake_server.reply_raw(
        [SSE_HEAD, b": ping\n", b"\n", sse_line(delta('{"goal": "x"}')), b"\n", b"data: [DONE]\n\n"]
    )
    seen = []
    r = PlannerClient(fake_server.url, "m", None, 5).complete_json(
        "s", "u", None, {}, on_partial=seen.append
    )
    assert r.data == {"goal": "x"} and seen == ['{"goal": "x"}']


def test_null_error_field_in_stream_chunk_is_not_an_error(fake_server):
    chunk = {"error": None, "choices": [{"delta": {"content": '{"goal": "x"}'}}]}
    fake_server.reply_raw([SSE_HEAD, sse_line(chunk), b"data: [DONE]\n\n"])
    r = PlannerClient(fake_server.url, "m", None, 5).complete_json(
        "s", "u", None, {}, on_partial=lambda _: None
    )
    assert r.data == {"goal": "x"}


def test_stream_stopped_at_max_tokens_raises_limit_error(fake_server):
    fake_server.reply_raw(
        [
            SSE_HEAD,
            sse_line(delta('{"thought": "a')),
            sse_line({"choices": [{"delta": {}, "finish_reason": "length"}]}),
            b"data: [DONE]\n\n",
        ]
    )
    seen = []
    with pytest.raises(PlannerError, match="reply hit the 1024-token limit"):
        PlannerClient(fake_server.url, "m", None, 5).complete_json(
            "s", "u", None, {}, max_tokens=1024, on_partial=seen.append
        )
    assert seen == ['{"thought": "a']
    assert fake_server.last.json["max_tokens"] == 1024


def test_stream_finish_reason_stop_is_normal(fake_server):
    fake_server.reply_raw(
        [
            SSE_HEAD,
            sse_line(delta('{"goal": "x"}')),
            sse_line({"choices": [{"delta": {}, "finish_reason": "stop"}]}),
            b"data: [DONE]\n\n",
        ]
    )
    r = PlannerClient(fake_server.url, "m", None, 5).complete_json(
        "s", "u", None, {}, on_partial=lambda _: None
    )
    assert r.data == {"goal": "x"}


def test_non_streaming_length_finish_raises_limit_error(fake_server):
    fake_server.reply({"choices": [{"message": {"content": '{"goal": "x"}'}, "finish_reason": "length"}]})
    with pytest.raises(PlannerError, match="reply hit the 50-token limit"):
        PlannerClient(fake_server.url, "m", None, 5).complete_json("s", "u", None, {}, max_tokens=50)


def test_stream_cut_at_max_tokens_carries_latency_and_usage(fake_server):
    fake_server.reply_raw(
        [
            SSE_HEAD,
            sse_line(delta('{"thought": "a')),
            sse_line({"choices": [{"delta": {}, "finish_reason": "length"}]}),
            sse_line({"choices": [], "usage": {"prompt_tokens": 1200, "completion_tokens": 1024}}),
            b"data: [DONE]\n\n",
        ]
    )
    with pytest.raises(ReplyCutOff) as info:
        PlannerClient(fake_server.url, "m", None, 5).complete_json(
            "s", "u", None, {}, max_tokens=1024, on_partial=lambda _: None
        )
    e = info.value
    assert isinstance(e, PlannerError)
    assert e.prompt_tokens == 1200 and e.completion_tokens == 1024
    assert isinstance(e.latency_s, float) and e.latency_s >= 0


def test_non_streaming_cut_at_max_tokens_carries_latency_and_usage(fake_server):
    fake_server.reply(
        {
            "choices": [{"message": {"content": '{"goal": "x"}'}, "finish_reason": "length"}],
            "usage": {"prompt_tokens": 900, "completion_tokens": 50},
        }
    )
    with pytest.raises(ReplyCutOff) as info:
        PlannerClient(fake_server.url, "m", None, 5).complete_json("s", "u", None, {}, max_tokens=50)
    e = info.value
    assert isinstance(e, PlannerError)
    assert e.prompt_tokens == 900 and e.completion_tokens == 50
    assert isinstance(e.latency_s, float) and e.latency_s >= 0


def test_streaming_reports_ttft_and_finish_reason(fake_server):
    fake_server.reply_raw(
        [SSE_HEAD, sse_line(delta('{"goal": "x"}')),
         sse_line({"choices": [{"delta": {}, "finish_reason": "stop"}]}), b"data: [DONE]\n\n"]
    )
    r = PlannerClient(fake_server.url, "m", None, 5).complete_json(
        "s", "u", None, {}, on_partial=lambda _: None
    )
    assert isinstance(r.ttft_s, float) and 0 <= r.ttft_s <= r.latency_s
    assert r.finish_reason == "stop"


def test_streamed_reasoning_counts_as_first_token(fake_server):
    # the reasoning chunk arrives ~0.5 s in, the content ~1 s in: ttft must stop at the reasoning chunk
    fake_server.reply_raw(
        [SSE_HEAD, sse_line({"choices": [{"delta": {"reasoning_content": "hmm"}}]}),
         sse_line(delta('{"goal": "x"}')), b"data: [DONE]\n\n"],
        interval_s=0.5,
    )
    r = PlannerClient(fake_server.url, "m", None, 5).complete_json(
        "s", "u", None, {}, on_partial=lambda _: None
    )
    assert 0.3 <= r.ttft_s < 0.9


def test_non_streaming_has_no_ttft_and_reports_finish_reason(fake_server):
    fake_server.reply({"choices": [{"message": {"content": '{"goal": "x"}'}, "finish_reason": "stop"}]})
    r = PlannerClient(fake_server.url, "m", None, 5).complete_json("s", "u", None, {})
    assert r.ttft_s is None and r.finish_reason == "stop"


def test_streamed_cut_off_carries_ttft(fake_server):
    fake_server.reply_raw(
        [SSE_HEAD, sse_line(delta('{"thought": "a')),
         sse_line({"choices": [{"delta": {}, "finish_reason": "length"}]}), b"data: [DONE]\n\n"]
    )
    with pytest.raises(ReplyCutOff) as info:
        PlannerClient(fake_server.url, "m", None, 5).complete_json(
            "s", "u", None, {}, max_tokens=1024, on_partial=lambda _: None
        )
    assert isinstance(info.value.ttft_s, float)


def test_list_of_images_appends_one_image_part_each_in_order():
    msgs = _messages("s", "u", [b"a", b"b"])
    last = msgs[-1]["content"]
    assert last[0] == {"type": "text", "text": "u"}
    urls = [p["image_url"]["url"] for p in last[1:]]
    assert [p["type"] for p in last] == ["text", "image_url", "image_url"]
    assert urls == ["data:image/png;base64," + base64.b64encode(x).decode() for x in (b"a", b"b")]


def test_single_image_bytes_still_gives_one_image_part():
    last = _messages("s", "u", b"a")[-1]["content"]
    assert [p["type"] for p in last] == ["text", "image_url"]


# --- remote models (profiles with a provider) and cost ---

REMOTE_MODEL = "test/remote-model"
REMOTE_KEY = "sk-test-SECRET-123"


def write_provider(directory, pid, **fields):
    (directory / "providers").mkdir(parents=True, exist_ok=True)
    (directory / "providers" / f"{pid}.json").write_text(json.dumps(fields))


def write_remote_profile(directory, base_url):
    write_provider(directory, "test-remote", label="Test remote", base_url=base_url, secret_env="TEST_REMOTE_KEY")
    (directory / "test__remote-model.json").write_text(json.dumps({
        "model": REMOTE_MODEL,
        "provider": "test-remote",
        "price": {"input_per_m": 1.0, "output_per_m": 2.0, "cached_input_per_m": 0.5},
        "reasoning_off": {"reasoning": {"effort": "none"}, "provider": {"require_parameters": True}},
        "reasoning_on": {"reasoning": {"effort": "medium"}, "provider": {"require_parameters": True}},
    }))


@pytest.fixture
def stub():
    with OpenAIStub() as s:
        yield s


@pytest.fixture
def profiles(tmp_path, monkeypatch):
    """An empty profile directory: every model is local until a test writes a remote profile into it."""
    directory = tmp_path / "profiles"
    monkeypatch.setattr("pimlo.model_profiles.PROFILE_DIR", directory)
    return directory


@pytest.fixture
def remote(stub, profiles, monkeypatch):
    write_remote_profile(profiles, stub.base_url)
    monkeypatch.setenv("TEST_REMOTE_KEY", REMOTE_KEY)
    return stub


def remote_client(on_cost=None):
    return PlannerClient("http://unused.invalid", REMOTE_MODEL, None, 5, on_cost=on_cost)


def test_remote_request_shape(remote):
    client = remote_client()
    client.complete_json("sys", "hi", b"\x89PNG..", {"type": "object"}, reasoning="off")
    path, headers, body = remote.requests[-1]
    assert path == "/api/v1/chat/completions"
    assert headers["Authorization"] == f"Bearer {REMOTE_KEY}"
    assert "reasoning_effort" not in body
    assert body["reasoning"] == {"effort": "none"} and body["provider"] == {"require_parameters": True}
    assert body["response_format"]["type"] == "json_schema"
    assert body["response_format"]["json_schema"]["schema"] == {"type": "object"}
    url = body["messages"][1]["content"][1]["image_url"]["url"]
    assert url == "data:image/png;base64," + base64.b64encode(b"\x89PNG..").decode()
    client.complete_json("sys", "hi", None, {}, reasoning="on")
    _, _, body = remote.requests[-1]
    assert body["reasoning"] == {"effort": "medium"} and "reasoning_effort" not in body


def test_remote_request_asks_for_strict_schema(remote, profiles):
    path = profiles / "test__remote-model.json"
    data = json.loads(path.read_text())
    data["strict_schema"] = True
    path.write_text(json.dumps(data))
    remote_client().complete_json("sys", "hi", None, {}, reasoning="off")
    assert remote.requests[-1][2]["response_format"]["json_schema"]["strict"] is True


def test_remote_request_without_strict_profile_has_no_strict_key(remote):
    remote_client().complete_json("sys", "hi", None, {}, reasoning="off")
    assert "strict" not in remote.requests[-1][2]["response_format"]["json_schema"]


def test_local_request_has_no_strict_key(fake_server):
    PlannerClient(fake_server.url, "m", "k", 5).complete_json("sys", "hi", None, {})
    assert "strict" not in fake_server.last.json["response_format"]["json_schema"]


def test_remote_nonstreaming_and_streaming(remote):
    remote.content = '{"goal": "x"}'
    r = remote_client().complete_json("s", "u", None, {})
    assert r.data == {"goal": "x"} and (r.prompt_tokens, r.completion_tokens) == (10, 5)
    seen = []
    r = remote_client().complete_json("s", "u", None, {}, on_partial=seen.append)
    assert r.data == {"goal": "x"} and seen[-1] == '{"goal": "x"}'
    assert remote.requests[-1][2]["stream"] is True


def test_missing_key_is_a_planner_error_naming_the_variable(remote, monkeypatch):
    monkeypatch.delenv("TEST_REMOTE_KEY", raising=False)
    with pytest.raises(PlannerError, match="TEST_REMOTE_KEY"):
        remote_client().complete_json("s", "u", None, {})
    assert remote.requests == []


def test_key_read_from_secrets_file_when_env_missing(remote, monkeypatch, tmp_path):
    monkeypatch.delenv("TEST_REMOTE_KEY", raising=False)
    (tmp_path / "secrets.env").write_text(f"TEST_REMOTE_KEY={REMOTE_KEY}\n")
    monkeypatch.setattr(config, "DEFAULT_SECRETS_PATH", tmp_path / "secrets.env")
    remote_client().complete_json("s", "u", None, {})
    assert remote.requests[-1][1]["Authorization"] == f"Bearer {REMOTE_KEY}"


@pytest.mark.parametrize("status, body", [
    (401, b'{"error": {"message": "invalid api key"}}'),
    (400, b'{"error": {"message": "bad request"}}'),
])
def test_key_never_appears_in_http_errors(remote, status, body):
    remote.status, remote.error_body = status, body
    with pytest.raises(PlannerError) as exc:
        remote_client().complete_json("s", "u", None, {})
    assert REMOTE_KEY not in str(exc.value)
    assert f"HTTP {status}" in str(exc.value)


def test_http_400_shows_the_provider_message(remote):
    remote.status = 400
    remote.error_body = json.dumps({"error": {"message": "response_format json_schema is not supported"}}).encode()
    with pytest.raises(PlannerError) as exc:
        remote_client().complete_json("s", "u", None, {})
    assert "HTTP 400" in str(exc.value)
    assert "response_format json_schema is not supported" in str(exc.value)


def test_reported_cost_is_used(remote):
    remote.usage = {"prompt_tokens": 10, "completion_tokens": 5, "cost": 0.0123}
    calls = []
    r = remote_client(on_cost=lambda model, usd: calls.append((model, usd))).complete_json("s", "u", None, {})
    assert r.cost_usd == 0.0123
    assert calls == [(REMOTE_MODEL, 0.0123)]


def test_cost_from_price_when_none_reported(remote):
    remote.usage = {"prompt_tokens": 1000, "completion_tokens": 500, "prompt_tokens_details": {"cached_tokens": 200}}
    calls = []
    r = remote_client(on_cost=lambda model, usd: calls.append((model, usd))).complete_json("s", "u", None, {})
    expected = (800 * 1.0 + 200 * 0.5 + 500 * 2.0) / 1e6
    assert r.cost_usd == pytest.approx(expected)
    assert len(calls) == 1 and calls[0][0] == REMOTE_MODEL and calls[0][1] == pytest.approx(expected)


def test_local_model_costs_nothing(stub, profiles):
    stub.usage = {"prompt_tokens": 10, "completion_tokens": 5, "cost": 0.5}
    calls = []
    root = f"http://127.0.0.1:{urllib.parse.urlsplit(stub.base_url).port}"
    client = PlannerClient(root, "local-model", None, 5, on_cost=lambda model, usd: calls.append((model, usd)))
    r = client.complete_json("s", "u", None, {})
    assert r.cost_usd == 0.0 and calls == [("local-model", 0.0)]
    assert stub.requests[-1][0] == "/v1/chat/completions"


@pytest.mark.parametrize("streaming", [False, True])
def test_cut_off_reply_still_records_cost(remote, streaming):
    remote.finish_reason = "length"
    remote.usage = {"prompt_tokens": 10, "completion_tokens": 1024, "cost": 0.02}
    calls = []
    client = remote_client(on_cost=lambda model, usd: calls.append((model, usd)))
    with pytest.raises(ReplyCutOff) as exc:
        client.complete_json("s", "u", None, {}, max_tokens=1024,
                             on_partial=(lambda _: None) if streaming else None)
    assert exc.value.cost_usd == 0.02
    assert calls == [(REMOTE_MODEL, 0.02)]


def test_https_base_uses_https_connection(profiles, monkeypatch):
    write_remote_profile(profiles, "https://example.test/api/v1")
    monkeypatch.setenv("TEST_REMOTE_KEY", REMOTE_KEY)
    made = []

    class FailingHTTPS:
        def __init__(self, host, port=None, **kwargs):
            made.append((host, port))

        def connect(self):
            raise OSError("refused by test")

        def close(self):
            pass

    monkeypatch.setattr(http.client, "HTTPSConnection", FailingHTTPS)
    with pytest.raises(PlannerError, match="planner request failed"):
        remote_client().complete_json("s", "u", None, {})
    assert made == [("example.test", None)]


def test_unreadable_secrets_file_is_a_planner_error(remote, monkeypatch, tmp_path):
    monkeypatch.delenv("TEST_REMOTE_KEY", raising=False)
    path = tmp_path / "secrets.env"
    path.write_bytes(b"\xff\xfe=\x00")  # not UTF-8
    monkeypatch.setattr(config, "DEFAULT_SECRETS_PATH", path)
    with pytest.raises(PlannerError, match="could not read the secrets file: UnicodeDecodeError"):
        remote_client().complete_json("s", "u", None, {})
    assert remote.requests == []


def test_key_echoed_in_http_error_is_redacted(remote):
    remote.status = 401
    remote.error_body = json.dumps({"error": {"message": f"Incorrect API key provided: {REMOTE_KEY}"}}).encode()
    with pytest.raises(PlannerError) as exc:
        remote_client().complete_json("s", "u", None, {})
    assert "<redacted>" in str(exc.value)
    assert REMOTE_KEY not in str(exc.value)


# --- lenient JSON, error details and prompt caching ---


@pytest.mark.parametrize("streaming", [False, True])
def test_trailing_text_after_the_json_object_is_ignored(fake_server, streaming):
    content = '{"thought": "t", "presses": []} assistant to=x {"thought": "t"}'
    client = PlannerClient(fake_server.url, "m", None, 5)
    if streaming:
        fake_server.reply_raw([SSE_HEAD, sse_line(delta(content)), b"data: [DONE]\n\n"])
        r = client.complete_json("s", "u", None, {}, on_partial=lambda _: None)
    else:
        fake_server.reply(envelope(content))
        r = client.complete_json("s", "u", None, {})
    assert r.data == {"thought": "t", "presses": []} and r.trailing_text is True


@pytest.mark.parametrize("content", ['{"thought": "t"}', '\n  {"thought": "t"}\n'])
def test_clean_reply_has_no_trailing_text(fake_server, content):
    fake_server.reply(envelope(content))
    r = PlannerClient(fake_server.url, "m", None, 5).complete_json("s", "u", None, {})
    assert r.data == {"thought": "t"} and r.trailing_text is False


def test_first_value_must_be_a_json_object(fake_server):
    fake_server.reply(envelope("[1, 2] {}"))
    with pytest.raises(PlannerError, match="not a JSON object"):
        PlannerClient(fake_server.url, "m", None, 5).complete_json("s", "u", None, {})
    fake_server.reply(envelope("hello"))
    with pytest.raises(PlannerError, match="not JSON"):
        PlannerClient(fake_server.url, "m", None, 5).complete_json("s", "u", None, {})


OPENROUTER_RAW_ERROR = json.dumps({"error": {
    "message": "Provider returned error", "code": 400,
    "metadata": {"raw": json.dumps({"error": {"message": "Invalid schema for response_format 'plan': Missing 'hold'."}},
                                   indent=2),
                 "provider_name": "OpenAI"},
}}).encode()


def test_http_error_shows_the_provider_raw_reason(remote):
    remote.status, remote.error_body = 400, OPENROUTER_RAW_ERROR
    with pytest.raises(PlannerError) as exc:
        remote_client().complete_json("s", "u", None, {})
    text = str(exc.value)
    assert "Provider returned error" in text and "OpenAI" in text and "Missing 'hold'" in text
    assert "\n" not in text


def test_http_error_redacts_the_key_echoed_in_metadata(remote):
    remote.status = 400
    remote.error_body = json.dumps({"error": {
        "message": "Provider returned error",
        "metadata": {"raw": f"upstream said {REMOTE_KEY}"},
    }}).encode()
    with pytest.raises(PlannerError) as exc:
        remote_client().complete_json("s", "u", None, {})
    assert REMOTE_KEY not in str(exc.value) and "<redacted>" in str(exc.value)


def test_http_error_json_encodes_a_dict_raw_reason(remote):
    remote.status = 400
    remote.error_body = json.dumps({"error": {
        "message": "Provider returned error", "metadata": {"raw": {"reason": "bad schema"}}}}).encode()
    with pytest.raises(PlannerError) as exc:
        remote_client().complete_json("s", "u", None, {})
    assert '{"reason": "bad schema"}' in str(exc.value)


def test_streamed_error_chunk_shows_detail_and_redacts_key(fake_server):
    error = {"error": {"message": "boom", "metadata": {"raw": f"upstream said {REMOTE_KEY}"}}}
    fake_server.reply_raw([SSE_HEAD, sse_line(error), b"data: [DONE]\n\n"])
    with pytest.raises(PlannerError) as exc:
        PlannerClient(fake_server.url, "m", REMOTE_KEY, 5).complete_json(
            "s", "u", None, {}, on_partial=lambda _: None)
    text = str(exc.value)
    assert "boom" in text and "upstream said" in text and "<redacted>" in text
    assert REMOTE_KEY not in text


def test_system_prompt_carries_the_profile_cache_marker(remote, profiles):
    remote_client().complete_json("sys", "hi", None, {}, reasoning="off")
    assert remote.requests[-1][2]["messages"][0]["content"] == "sys"  # no marker in this profile
    path = profiles / "test__remote-model.json"
    data = json.loads(path.read_text())
    data["system_cache_control"] = {"type": "ephemeral"}
    path.write_text(json.dumps(data))
    remote_client().complete_json("sys", "hi", None, {}, reasoning="off")
    assert remote.requests[-1][2]["messages"][0]["content"] == [
        {"type": "text", "text": "sys", "cache_control": {"type": "ephemeral"}}]


# --- basic-auth providers and model lists ---

BASIC_SECRET = "user:correct-horse-battery"
BASIC_TOKEN = base64.b64encode(BASIC_SECRET.encode()).decode()


def test_basic_auth_sends_base64_and_the_upstream_model_id(fake_server, profiles, monkeypatch):
    write_provider(profiles, "swap", label="Swap", base_url=fake_server.url, auth="basic",
                   secret_env="TEST_BASIC_AUTH", price={"input_per_m": 0, "output_per_m": 0}, list_models=True)
    monkeypatch.setenv("TEST_BASIC_AUTH", BASIC_SECRET)
    PlannerClient("http://unused.invalid", "swap/up-model", None, 5).complete_json("s", "u", None, {})
    assert fake_server.last.headers["Authorization"] == f"Basic {BASIC_TOKEN}"
    assert fake_server.last.path == "/chat/completions"
    assert fake_server.last.json["model"] == "up-model"


def test_basic_auth_secret_never_leaks(fake_server, profiles, monkeypatch, caplog):
    write_provider(profiles, "swap", label="Swap", base_url=fake_server.url, auth="basic",
                   secret_env="TEST_BASIC_AUTH", price={"input_per_m": 0, "output_per_m": 0}, list_models=True)
    monkeypatch.setenv("TEST_BASIC_AUTH", BASIC_SECRET)
    fake_server.reply({"error": {"message": f"bad: {BASIC_SECRET} {BASIC_TOKEN} correct-horse-battery"}}, status=500)
    caplog.set_level(logging.DEBUG)
    with pytest.raises(PlannerError) as exc:
        PlannerClient("http://unused.invalid", "swap/up-model", None, 5).complete_json("s", "u", None, {})
    text = str(exc.value)
    assert "<redacted>" in text
    for secret in (BASIC_SECRET, BASIC_TOKEN, "correct-horse-battery"):
        assert secret not in text and secret not in caplog.text


def test_basic_secret_without_colon_names_the_variable_not_the_value(profiles, monkeypatch):
    write_provider(profiles, "swap", label="Swap", base_url="http://127.0.0.1:9", auth="basic",
                   secret_env="TEST_BASIC_AUTH", price={"input_per_m": 0, "output_per_m": 0}, list_models=True)
    monkeypatch.setenv("TEST_BASIC_AUTH", "no-colon-here")
    with pytest.raises(PlannerError, match="TEST_BASIC_AUTH must hold user:password") as exc:
        PlannerClient("http://unused.invalid", "swap/up-model", None, 5).complete_json("s", "u", None, {})
    assert "no-colon-here" not in str(exc.value)


def test_missing_basic_secret_names_the_variable(profiles, monkeypatch, tmp_path):
    write_provider(profiles, "swap", label="Swap", base_url="http://127.0.0.1:9", auth="basic",
                   secret_env="TEST_BASIC_AUTH", price={"input_per_m": 0, "output_per_m": 0}, list_models=True)
    monkeypatch.delenv("TEST_BASIC_AUTH", raising=False)
    monkeypatch.setattr(config, "DEFAULT_SECRETS_PATH", tmp_path / "secrets.env")
    with pytest.raises(PlannerError, match="TEST_BASIC_AUTH"):
        PlannerClient("http://unused.invalid", "swap/up-model", None, 5).complete_json("s", "u", None, {})


def test_auth_header_bearer_and_short_basic_password(monkeypatch):
    monkeypatch.setenv("TEST_AUTH_HEADER", "sk-abc")
    assert auth_header({"secret_env": "TEST_AUTH_HEADER", "auth": "bearer"}) == ("Bearer sk-abc", ("sk-abc",))
    monkeypatch.setenv("TEST_AUTH_HEADER", "u:short")
    token = base64.b64encode(b"u:short").decode()
    # a password under 8 characters is not redacted on its own
    assert auth_header({"secret_env": "TEST_AUTH_HEADER", "auth": "basic"}) == (f"Basic {token}", (token, "u:short"))


MODEL_LIST = {"data": [
    {"id": "a-model"},
    {"id": "b-alias", "meta": {"llamaswap": {"type": "alias"}}},
    {"id": "text-embed-1"},
    {"id": "c-model", "meta": {"llamaswap": {"type": "model"}}},
    "not-a-dict",
    {"id": ""},
]}
LIST_EXCLUDE = [{"field": "meta.llamaswap.type", "equals": "alias"}, {"field": "id", "contains": "EMBED"}]


def list_prov(url, exclude=None, auth="bearer"):
    prov = {"id": "swap", "label": "Swap", "base_url": url, "auth": auth, "secret_env": "TEST_LIST_KEY"}
    if exclude is not None:
        prov["exclude"] = exclude
    return prov


def test_list_provider_models_applies_exclude_rules(fake_server, monkeypatch):
    monkeypatch.setenv("TEST_LIST_KEY", "sk-list-123")
    fake_server.reply(MODEL_LIST)
    assert list_provider_models(list_prov(fake_server.url, LIST_EXCLUDE)) == ["a-model", "c-model"]
    assert fake_server.last.path == "/models"
    assert fake_server.last.headers["Authorization"] == "Bearer sk-list-123"


def test_list_provider_models_401_is_a_planner_error_without_the_secret(fake_server, monkeypatch):
    monkeypatch.setenv("TEST_LIST_KEY", "sk-list-123")
    fake_server.reply({"error": {"message": "sk-list-123 is not valid"}}, status=401)
    with pytest.raises(PlannerError, match="model list returned HTTP 401") as exc:
        list_provider_models(list_prov(fake_server.url))
    assert "sk-list-123" not in str(exc.value)


def test_list_provider_models_rejects_a_non_list_body(fake_server, monkeypatch):
    monkeypatch.setenv("TEST_LIST_KEY", "sk-list-123")
    fake_server.reply({"models": []})
    with pytest.raises(PlannerError, match="not an OpenAI-style list"):
        list_provider_models(list_prov(fake_server.url))


def test_bool_equals_rule_does_not_match_the_number_one(fake_server, monkeypatch):
    monkeypatch.setenv("TEST_LIST_KEY", "sk-list-123")
    fake_server.reply({"data": [{"id": "one", "x": 1}, {"id": "two", "x": True}]})
    assert list_provider_models(list_prov(fake_server.url, [{"field": "x", "equals": True}])) == ["one"]


def test_list_provider_models_does_not_follow_redirects(fake_server, monkeypatch):
    monkeypatch.setenv("TEST_LIST_KEY", "sk-list-123")
    other = FakeServer()  # the redirect target: must never see the Authorization header
    try:
        fake_server.reply_raw([f"HTTP/1.1 302 Found\r\nLocation: {other.url}/models\r\nContent-Length: 0\r\n\r\n".encode()])
        with pytest.raises(PlannerError, match="model list returned HTTP 302"):
            list_provider_models(list_prov(fake_server.url))
        assert other.last is None
    finally:
        other.close()
