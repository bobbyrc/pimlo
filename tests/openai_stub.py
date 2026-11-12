"""A fake OpenAI-compatible chat server for tests: answers any path ending in /chat/completions."""
import json
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer


class OpenAIStub:
    """Use as a context manager. State is plain attributes, so a test can change it between calls."""

    def __init__(self):
        self.requests: list[tuple[str, dict, dict | None]] = []  # (path, headers, parsed JSON body)
        self.content = '{"ok": true}'
        self.usage: dict = {"prompt_tokens": 10, "completion_tokens": 5}
        self.status = 200
        self.error_body: bytes = b""  # sent when status != 200
        self.finish_reason = "stop"
        self._server = None

    @property
    def base_url(self) -> str:
        return f"http://127.0.0.1:{self._server.server_address[1]}/api/v1"

    def __enter__(self):
        stub = self

        class Handler(BaseHTTPRequestHandler):
            def log_message(self, *args):
                pass

            def do_POST(self):
                length = int(self.headers.get("Content-Length") or 0)
                raw = self.rfile.read(length) if length else b""
                body = json.loads(raw) if raw else None
                stub.requests.append((self.path, dict(self.headers.items()), body))
                if not self.path.endswith("/chat/completions"):
                    return self._send(404, json.dumps({"error": {"message": "no such route"}}).encode())
                if stub.status != 200:
                    return self._send(stub.status, stub.error_body)
                if body and body.get("stream"):
                    return self._stream()
                reply = {"choices": [{"message": {"content": stub.content}, "finish_reason": stub.finish_reason}],
                         "usage": stub.usage}
                self._send(200, json.dumps(reply).encode())

            def _send(self, code, data: bytes):
                self.send_response(code)
                self.send_header("Content-Type", "application/json")
                self.send_header("Content-Length", str(len(data)))
                self.end_headers()
                self.wfile.write(data)

            def _stream(self):
                chunks = [
                    {"choices": [{"index": 0, "delta": {"content": stub.content}}]},
                    {"choices": [{"index": 0, "delta": {}, "finish_reason": stub.finish_reason}]},
                    {"choices": [], "usage": stub.usage},
                ]
                data = b"".join(b"data: " + json.dumps(c).encode() + b"\n\n" for c in chunks) + b"data: [DONE]\n\n"
                self.send_response(200)
                self.send_header("Content-Type", "text/event-stream")
                self.end_headers()
                self.wfile.write(data)

        self._server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        self._server.daemon_threads = True
        threading.Thread(target=self._server.serve_forever, kwargs={"poll_interval": 0.05}, daemon=True).start()
        return self

    def __exit__(self, *exc):
        self._server.shutdown()
        self._server.server_close()
