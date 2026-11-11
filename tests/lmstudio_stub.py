"""A fake LM Studio server for tests: the REST model endpoints pimlo uses, plus the OpenAI-style lists."""
import json
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

LOAD_KEYS = {"model", "context_length", "eval_batch_size", "flash_attention", "num_experts",
             "offload_kv_cache_to_gpu", "echo_load_config"}


class StubLMStudio:
    """Use as a context manager. State is plain attributes, so a test can change it between calls."""

    def __init__(self, catalog=(), loaded=None, *, api_key: str | None = None):
        self.catalog = list(catalog)
        self.loaded: dict[str, list[str]] = {m: list(ids) for m, ids in (loaded or {}).items()}
        for model in self.loaded:
            if model not in self.catalog:
                self.catalog.append(model)
        self.context: dict[str, int] = {}
        self.requests: list[tuple[str, str, dict | None]] = []
        self.fail_load: set[str] = set()
        self.load_delay_s: float = 0
        self.api_key = api_key
        self._server = None

    def __enter__(self):
        stub = self

        class Handler(BaseHTTPRequestHandler):
            def log_message(self, *args):
                pass

            def _send(self, code, body):
                data = json.dumps(body).encode()
                self.send_response(code)
                self.send_header("Content-Type", "application/json")
                self.send_header("Content-Length", str(len(data)))
                self.end_headers()
                self.wfile.write(data)

            def _authorised(self):
                if stub.api_key is None:
                    return True
                return self.headers.get("Authorization") == f"Bearer {stub.api_key}"

            def _body(self):
                length = int(self.headers.get("Content-Length") or 0)
                raw = self.rfile.read(length) if length else b""
                return json.loads(raw) if raw else None

            def do_GET(self):
                stub.requests.append(("GET", self.path, None))
                if not self._authorised():
                    return self._send(401, {"error": {"message": "invalid api key"}})
                if self.path == "/api/v1/models":
                    return self._send(200, {"models": [stub._model_entry(m) for m in stub.catalog]})
                if self.path == "/v1/models":
                    return self._send(200, {"object": "list", "data": [{"id": m} for m in stub.catalog]})
                if self.path == "/api/v0/models":
                    return self._send(200, {"data": [
                        {"id": m, "type": "vlm", "state": "loaded" if stub.loaded.get(m) else "not-loaded"}
                        for m in stub.catalog]})
                self._send(404, {"error": {"message": "no such route"}})

            def do_POST(self):
                body = self._body()
                stub.requests.append(("POST", self.path, body))
                if not self._authorised():
                    return self._send(401, {"error": {"message": "invalid api key"}})
                if self.path == "/api/v1/models/load":
                    return stub._load(self, body or {})
                if self.path == "/api/v1/models/unload":
                    return stub._unload(self, body or {})
                self._send(404, {"error": {"message": "no such route"}})

        self._server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        self._server.daemon_threads = True
        threading.Thread(target=self._server.serve_forever, daemon=True).start()
        self.url = f"http://127.0.0.1:{self._server.server_address[1]}"
        return self

    def __exit__(self, *exc):
        self._server.shutdown()
        self._server.server_close()

    def _model_entry(self, model):
        return {"key": model, "type": "llm", "loaded_instances": [
            {"id": iid, "config": {"context_length": self.context.get(iid, 4096)}}
            for iid in self.loaded.get(model, [])]}

    def _load(self, handler, body):
        bad = set(body) - LOAD_KEYS
        if bad:
            return handler._send(400, {"error": {"type": "invalid_request", "code": "unrecognized_keys",
                                                 "message": f"Unrecognized key(s) in object: {sorted(bad)[0]!r}"}})
        model = body.get("model")
        if model not in self.catalog:
            return handler._send(404, {"error": {"type": "model_not_found",
                                                 "message": f"Model {model} not found in downloaded models"}})
        if model in self.fail_load:
            return handler._send(500, {"error": {"message": "load failed"}})
        if self.load_delay_s:
            time.sleep(self.load_delay_s)
        ids = self.loaded.setdefault(model, [])
        iid = model if not ids else f"{model}:{len(ids) + 1}"
        ids.append(iid)
        self.context[iid] = int(body.get("context_length", 4096))
        handler._send(200, {"type": "llm", "instance_id": iid, "load_time_seconds": 0.01, "status": "loaded"})

    def _unload(self, handler, body):
        iid = body.get("instance_id")
        for model, ids in self.loaded.items():
            if iid in ids:
                ids.remove(iid)
                if not ids:
                    del self.loaded[model]
                return handler._send(200, {"instance_id": iid})
        handler._send(404, {"error": {"type": "model_not_found",
                                      "message": f"Model with instance identifier '{iid}' is not loaded."}})
