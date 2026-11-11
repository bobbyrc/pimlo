"""Smoke-run pimlo's service locally against a stub LLM or a counting proxy to LM Studio.

The script copies a ROM into a fresh data dir, starts a local HTTP proxy on 127.0.0.1, and starts
`python -m pimlo.service` with its planner URL pointed at that proxy. It polls the run's
events.jsonl once a second and stops the service after --turns turns, on a fatal event, on exit, or
on --timeout-s. Everything is written under --data-dir: service.log, proxy_requests.jsonl,
chat_requests.jsonl, chat_responses.jsonl (aspen mode only) and smoke_summary.json.

  stub:  the proxy answers every chat request itself, with a fixed button sequence. No LLM, no network.
  aspen: the proxy forwards up to --cap chat requests to LM Studio at --aspen-url and refuses the rest.
         Model load/unload calls are always refused.

Rerun commands (fill in PATH and DIR):
  stub:  uv run python docs/measurements/genesis_smoke.py --mode stub --rom PATH --data-dir DIR --turns 30
  aspen: uv run python docs/measurements/genesis_smoke.py --mode aspen --rom PATH --data-dir DIR --turns 25 --cap 28
"""

from __future__ import annotations

import argparse
import http.client
import http.server
import json
import os
import shutil
import signal
import subprocess
import sys
import threading
import time
import urllib.parse
from collections import Counter
from pathlib import Path

MODEL = "ornith-1.5-35b-a3b"
GAME = "PhantasyStarII-Genesis-v0"
REPO = Path(__file__).resolve().parents[2]

TURN_KINDS = {"turn", "turn_failed", "turn_discarded", "look", "look_failed", "look_discarded"}
STUB_SEQ = ["START", "START", "A", "DOWN", "A", "UP", "START", "C", "B", "RIGHT", "LEFT", "A"]

# Guards STATE["n"] and every write to the data-dir JSONL files. Never held during a forward.
LOCK = threading.Lock()
STATE: dict = {"n": 0, "data_dir": None, "mode": "stub", "aspen_url": "", "cap": 28}


def _write(name: str, obj: dict) -> None:
    """Append one JSON line. Caller holds LOCK."""
    with open(STATE["data_dir"] / name, "a", encoding="utf-8") as f:
        f.write(json.dumps(obj) + "\n")


def button_enum(req: dict):
    try:
        return req["response_format"]["json_schema"]["schema"]["properties"]["presses"]["items"][
            "anyOf"
        ][0]["properties"]["buttons"]["items"]["enum"]
    except (KeyError, IndexError, TypeError):
        return None


def user_text(messages: list):
    last = next((m for m in reversed(messages) if m.get("role") == "user"), None)
    if last is None:
        return None
    content = last.get("content")
    if isinstance(content, str):
        return content
    if isinstance(content, list):
        return "\n".join(
            p.get("text", "") for p in content if isinstance(p, dict) and p.get("type") == "text"
        )
    return None


class Handler(http.server.BaseHTTPRequestHandler):
    def log_message(self, *args) -> None:  # never log headers or request lines
        pass

    def _json(self, status: int, obj: dict) -> None:
        body = json.dumps(obj).encode("utf-8")
        self.send_response(status)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def _log(self, method: str, action: str) -> None:
        with LOCK:
            _write(
                "proxy_requests.jsonl",
                {"t": time.time(), "method": method, "path": self.path, "action": action},
            )

    def do_GET(self) -> None:
        if self.path == "/api/v1/models":
            self._log("GET", "local")
            self._json(
                200,
                {
                    "models": [
                        {
                            "key": MODEL,
                            "loaded_instances": [
                                {"id": MODEL, "config": {"context_length": 8192}}
                            ],
                        }
                    ]
                },
            )
        elif self.path == "/v1/models":
            self._log("GET", "local")
            self._json(200, {"object": "list", "data": [{"id": MODEL}]})
        else:
            self._log("GET", "refused")
            self._json(404, {"error": {"message": "not found"}})

    def do_POST(self) -> None:
        body = self.rfile.read(int(self.headers.get("Content-Length") or 0))
        if self.path != "/v1/chat/completions":
            self._log("POST", "refused")
            self._json(403, {"error": {"message": "refused by genesis_smoke"}})
            return

        req = json.loads(body)
        messages = req.get("messages") or []
        with LOCK:
            STATE["n"] += 1
            n = STATE["n"]
            _write(
                "chat_requests.jsonl",
                {
                    "n": n,
                    "t": time.time(),
                    "model": req.get("model"),
                    "button_enum": button_enum(req),
                    "system": next(
                        (m.get("content") for m in messages if m.get("role") == "system"), None
                    ),
                    "user_text": user_text(messages),
                },
            )

        if STATE["mode"] == "aspen":
            if n > STATE["cap"]:
                self._log("POST", "refused")
                self._json(503, {"error": {"message": "genesis_smoke cap reached"}})
            else:
                self._forward(body, n)
        else:
            self._stub(req, n)

    def _stub(self, req: dict, n: int) -> None:
        enum = button_enum(req) or []
        b = STUB_SEQ[(n - 1) % len(STUB_SEQ)]
        if enum and b not in enum:
            b = enum[(n - 1) % len(enum)]
        content = json.dumps(
            {"thought": f"stub turn {n}", "expect": "stub", "presses": [{"buttons": [b]}]}
        )
        self._log("POST", "stub")
        if req.get("stream"):
            self.send_response(200)
            self.send_header("Content-Type", "text/event-stream")
            self.end_headers()
            events = [
                json.dumps({"choices": [{"index": 0, "delta": {"content": content}}]}),
                json.dumps(
                    {
                        "choices": [{"index": 0, "delta": {}, "finish_reason": "stop"}],
                        "usage": {"prompt_tokens": 0, "completion_tokens": 0},
                    }
                ),
                "[DONE]",
            ]
            for ev in events:
                self.wfile.write(f"data: {ev}\n\n".encode("utf-8"))
                self.wfile.flush()
        else:
            self._json(
                200,
                {
                    "choices": [{"message": {"content": content}, "finish_reason": "stop"}],
                    "usage": {},
                },
            )

    def _forward(self, body: bytes, n: int) -> None:
        self._log("POST", "forwarded")
        u = urllib.parse.urlsplit(STATE["aspen_url"])
        headers = {"Content-Type": "application/json"}
        auth = self.headers.get("Authorization")
        if auth is not None:
            headers["Authorization"] = auth
        conn = None
        sent = False
        chunks: list[bytes] = []
        try:
            conn = http.client.HTTPConnection(u.hostname, u.port, timeout=200)
            conn.request("POST", "/v1/chat/completions", body=body, headers=headers)
            resp = conn.getresponse()
            self.send_response(resp.status)
            ctype = resp.getheader("Content-Type")
            if ctype:
                self.send_header("Content-Type", ctype)
            self.end_headers()
            sent = True
            while True:
                chunk = resp.read1(65536)
                if not chunk:
                    break
                chunks.append(chunk)
                self.wfile.write(chunk)
                self.wfile.flush()
            with LOCK:
                _write(
                    "chat_responses.jsonl",
                    {
                        "n": n,
                        "status": resp.status,
                        "body": b"".join(chunks).decode("utf-8", "replace"),
                    },
                )
        except Exception as e:
            with LOCK:
                _write("chat_responses.jsonl", {"n": n, "error": repr(e)})
            if not sent:
                self._json(502, {"error": {"message": f"genesis_smoke forward failed: {e!r}"}})
        finally:
            if conn is not None:
                conn.close()


def read_run(data_dir: Path):
    """Return (run_dir, Counter of event kinds). run_dir is None until runs/current exists."""
    try:
        run_dir = data_dir / "runs" / (data_dir / "runs" / "current").read_text().strip()
    except OSError:
        return None, Counter()
    counts: Counter = Counter()
    try:
        lines = (run_dir / "events.jsonl").read_text(encoding="utf-8", errors="replace").splitlines()
    except OSError:
        return run_dir, counts
    for line in lines:
        try:
            ev = json.loads(line)
        except json.JSONDecodeError:
            continue
        if isinstance(ev, dict):
            counts[ev.get("kind")] += 1
    return run_dir, counts


def turn_count(counts: Counter) -> int:
    return sum(counts[k] for k in TURN_KINDS)


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    ap.add_argument("--mode", choices=["stub", "aspen"], required=True)
    ap.add_argument("--rom", required=True)
    ap.add_argument("--data-dir", required=True)
    ap.add_argument("--turns", type=int, required=True)
    ap.add_argument("--cap", type=int, default=28)
    ap.add_argument("--aspen-url", default="http://100.64.0.1:1234")
    ap.add_argument("--port", type=int, default=8797)
    ap.add_argument("--proxy-port", type=int, default=8798)
    ap.add_argument("--timeout-s", type=float, default=1800)
    args = ap.parse_args(argv)

    data_dir = Path(args.data_dir).resolve()
    pimlo_home = Path("~/.local/share/pimlo").expanduser().resolve()
    if data_dir.is_relative_to(pimlo_home) or data_dir.is_relative_to(REPO):
        print(
            f"refused: --data-dir {data_dir} is inside {pimlo_home} or the repo {REPO}",
            file=sys.stderr,
        )
        return 2
    if data_dir.exists() and any(data_dir.iterdir()):
        print(
            f"refused: --data-dir {data_dir} is not empty (pimlo would resume the old run and append to its logs)",
            file=sys.stderr,
        )
        return 2
    (data_dir / "roms").mkdir(parents=True, exist_ok=True)
    shutil.copyfile(args.rom, data_dir / "roms" / "phantasy_star_ii.md")

    STATE.update(data_dir=data_dir, mode=args.mode, aspen_url=args.aspen_url, cap=args.cap)
    server = http.server.ThreadingHTTPServer(("127.0.0.1", args.proxy_port), Handler)
    threading.Thread(target=server.serve_forever, daemon=True).start()

    env = os.environ | {
        "PIMLO_DATA_DIR": str(data_dir),
        "PIMLO_ROM_PATH": str(data_dir / "roms" / "phantasy_star_ii.md"),
        "PIMLO_GAME": GAME,
        "PIMLO_PLANNER_URL": f"http://127.0.0.1:{args.proxy_port}",
        "PIMLO_SLOW_MODEL": MODEL,
        "PIMLO_ESCALATION_MODEL": MODEL,
        "PIMLO_HISTORY_DIR": str(data_dir / "history"),
    }
    with open(data_dir / "service.log", "ab") as log:
        proc = subprocess.Popen(
            [
                sys.executable,
                "-m",
                "pimlo.service",
                "--no-stream",
                "--no-laya",
                "--port",
                str(args.port),
            ],
            cwd=REPO,
            env=env,
            stdout=log,
            stderr=subprocess.STDOUT,
        )
    print(f"service pid {proc.pid}", flush=True)

    start = time.monotonic()
    stop_reason = None
    while True:
        _, counts = read_run(data_dir)
        if turn_count(counts) >= args.turns:
            stop_reason = "turns"
            break
        if counts["fatal"] > 0:
            stop_reason = "fatal"
            break
        if proc.poll() is not None:
            stop_reason = "exited"
            break
        if time.monotonic() - start > args.timeout_s:
            stop_reason = "timeout"
            break
        time.sleep(1)

    if proc.poll() is None:
        proc.send_signal(signal.SIGTERM)
        try:
            proc.wait(timeout=25)
        except subprocess.TimeoutExpired:
            proc.kill()
            proc.wait()
    server.shutdown()
    server.server_close()

    run_dir, counts = read_run(data_dir)
    refused = []
    proxy_log = data_dir / "proxy_requests.jsonl"
    if proxy_log.exists():
        for line in proxy_log.read_text(encoding="utf-8").splitlines():
            try:
                row = json.loads(line)
            except json.JSONDecodeError:
                continue
            if row.get("action") == "refused":
                refused.append(row.get("path"))

    summary = {
        "mode": args.mode,
        "run_dir": str(run_dir) if run_dir is not None else None,
        "turns": turn_count(counts),
        "turn_failed": counts["turn_failed"] + counts["look_failed"],
        "fatal": counts["fatal"],
        "chat_requests": STATE["n"],
        "refused": refused,
        "exit_code": proc.returncode,
        "stop_reason": stop_reason,
    }
    (data_dir / "smoke_summary.json").write_text(json.dumps(summary, indent=2) + "\n", encoding="utf-8")
    print(json.dumps(summary, indent=2))
    return 0


if __name__ == "__main__":
    sys.exit(main())
