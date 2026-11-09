"""LAN admin web page: live game view, status, bot controls, notebook and events.

No login: the deployment binds this to a LAN address. Everything is served from one process
with the stdlib HTTP server, each request on its own daemon thread.
"""

from __future__ import annotations

import io
import json
import threading
from collections.abc import Callable
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import Any, Protocol
from urllib.parse import parse_qs, urlsplit

import numpy as np
from PIL import Image


class Controller(Protocol):
    def command(self, name: str, **args) -> None: ...
    def status(self) -> dict: ...
    def latest_frame(self) -> np.ndarray | None: ...
    def restart_stream(self) -> None: ...
    def list_models(self) -> list[str]: ...
    def list_runs(self) -> list[dict]: ...
    def list_games(self) -> list[dict]: ...
    def create_run(self, game: str, name: str) -> dict: ...
    def switch_run(self, run_id: str) -> None: ...
    def rename_run(self, run_id: str, name: str) -> None: ...
    def archive_run(self, run_id: str) -> None: ...
    run_dir: Path


# Command name -> the only args it accepts. "restart_stream" is handled separately.
COMMAND_ARGS: dict[str, frozenset[str]] = {
    "pause": frozenset(),
    "resume": frozenset(),
    "look_now": frozenset(),
    "reset": frozenset(),
    "set_models": frozenset({"slow", "escalation"}),
    "say": frozenset({"text"}),
    "restart_stream": frozenset(),
}

# POST /runs... path -> the string fields its JSON body must carry.
RUN_FIELDS: dict[str, tuple[str, ...]] = {
    "/runs": ("game", "name"),
    "/runs/switch": ("id",),
    "/runs/rename": ("id", "name"),
    "/runs/archive": ("id",),
}

MAX_BODY_BYTES = 65536
_TAIL_BYTES = 256 * 1024  # events.jsonl can be ~50 MB; only its end is needed

PAGE = """<!doctype html>
<html lang="en"><head><meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<title>pimlo admin</title>
<style>
  :root { --bg:#0e0f14; --panel:#171923; --border:#2a2d3a; --text:#d8dbe6;
          --dim:#8a90a6; --accent:#c9a2ff; --teal:#5fd4c4; }
  body { margin:0; padding:16px; background:var(--bg); color:var(--text);
         font:14px/1.4 ui-monospace, Menlo, monospace; }
  h2 { font-size:12px; text-transform:uppercase; letter-spacing:.08em; color:var(--accent);
       margin:0 0 8px; }
  .wrap { display:flex; flex-wrap:wrap; gap:16px; align-items:flex-start; }
  .col { flex:1 1 480px; min-width:0; display:flex; flex-direction:column; gap:16px; }
  .panel { background:var(--panel); border:1px solid var(--border); border-radius:6px;
           padding:12px; min-width:0; }
  img.game, img.stream { width:480px; max-width:100%; display:block; background:#000; }
  img.game { image-rendering:pixelated; }
  pre { margin:0; white-space:pre-wrap; word-break:break-word; color:var(--text);
        max-height:320px; overflow:auto; }
  .status { color:var(--teal); max-height:260px; }
  .dim { color:var(--dim); }
  button, select { font:inherit; color:var(--text); background:#1f2230;
                   border:1px solid var(--border); border-radius:4px; padding:6px 10px; }
  button { cursor:pointer; }
  button:hover { border-color:var(--accent); }
  button.primary { color:var(--accent); border-color:var(--accent); }
  .row { display:flex; flex-wrap:wrap; gap:8px; align-items:center; margin-bottom:8px; }
  .row label { color:var(--dim); min-width:80px; }
  select { min-width:220px; }
  #msg { color:var(--dim); min-height:1.4em; margin-top:8px; }
  table { width:100%; border-collapse:collapse; margin-bottom:12px; }
  th, td { text-align:left; padding:4px 6px; border-bottom:1px solid var(--border); }
  th { color:var(--dim); font-weight:normal; }
  td.brk { word-break:break-word; }
  td.acts { white-space:nowrap; }
  td.acts button { padding:2px 8px; margin-left:4px; }
  .cur { color:var(--teal); margin-right:4px; }
  .sub { color:var(--dim); margin:4px 0 8px; }
  input[type=text] { font:inherit; color:var(--text); background:#1f2230; min-width:0;
                     border:1px solid var(--border); border-radius:4px; padding:6px 10px; }
  textarea { box-sizing:border-box; width:100%; font:inherit; color:var(--text); background:#1f2230;
             border:1px solid var(--border); border-radius:4px; padding:6px 10px; resize:vertical; }
  .chat { max-height:300px; overflow-y:auto; margin-bottom:8px; }
  .msg { margin:4px 0; max-width:85%; white-space:pre-wrap; word-break:break-word; }
  .msg.op { margin-left:auto; text-align:right; color:var(--accent); }
  .msg.pimlo { margin-right:auto; color:var(--teal); }
  .msg .t { color:var(--dim); font-size:12px; }
</style></head>
<body>
<div class="wrap">
  <div class="col">
    <div class="panel">
      <h2>Live game</h2>
      <img class="game" id="game" alt="game frame" src="/frame.png">
    </div>
    <div class="panel">
      <h2>Stream preview</h2>
      <img class="stream" id="stream" alt="stream preview" src="/stream.jpg">
    </div>
  </div>
  <div class="col">
    <div class="panel">
      <h2>Status</h2>
      <pre class="status" id="status">loading...</pre>
    </div>
    <div class="panel">
      <h2>Controls</h2>
      <div class="row">
        <button class="primary" onclick="cmd('pause')">Pause</button>
        <button class="primary" onclick="cmd('resume')">Resume</button>
        <button onclick="cmd('look_now')">Look now</button>
        <button onclick="cmd('restart_stream')">Restart stream</button>
        <button onclick="resetEmu()">Reset emulator</button>
      </div>
      <div id="msg"></div>
    </div>
    <div class="panel">
      <h2>Operator chat</h2>
      <div class="chat" id="chat"></div>
      <textarea id="say" maxlength="1000" rows="2" placeholder="Message pimlo (Enter sends, Shift+Enter adds a line)"
        onkeydown="sayKey(event)"></textarea>
      <div class="row"><button class="primary" onclick="sendSay()">Send</button>
        <span class="dim" id="pending"></span></div>
    </div>
    <div class="panel">
      <h2>Models</h2>
      <div class="row"><label for="slow">Slow</label><select id="slow"></select></div>
      <div class="row"><label for="esc">Escalation</label><select id="esc"></select></div>
      <div class="row"><button class="primary" onclick="applyModels()">Apply</button></div>
    </div>
    <div class="panel">
      <h2>Runs</h2>
      <table><thead><tr><th>name</th><th>game</th><th>created</th><th></th></tr></thead>
        <tbody id="runs"></tbody></table>
      <div class="sub">New run</div>
      <form id="newrun" onsubmit="createRun(event)">
        <div class="row"><label for="rgame">Game</label><select id="rgame" required></select></div>
        <div class="row"><label for="rname">Name</label>
          <input type="text" id="rname" maxlength="60" required placeholder="1-60 characters"></div>
        <div class="row"><label><input type="checkbox" id="rswitch"> switch now</label>
          <button class="primary" type="submit">Create</button></div>
      </form>
    </div>
    <div class="panel">
      <h2>Notebook</h2>
      <pre id="notebook" class="dim">loading...</pre>
    </div>
    <div class="panel">
      <h2>Recent events</h2>
      <pre id="events" class="dim">loading...</pre>
    </div>
  </div>
</div>
<script>
const $ = (id) => document.getElementById(id);
const msg = (text) => { $("msg").textContent = text; };

async function post(name, args) {
  const r = await fetch("/command", {method: "POST",
    headers: {"Content-Type": "application/json"},
    body: JSON.stringify({name: name, args: args || {}})});
  if (!r.ok) { msg(name + " failed: HTTP " + r.status); return false; }
  msg(name + " sent");
  return true;
}
function cmd(name) { post(name); }
function resetEmu() { if (confirm("Reset the emulator? The console restarts.")) cmd("reset"); }
function sendSay() {
  const text = $("say").value.trim();
  if (!text) return;
  post("say", {text: text}).then((ok) => { if (ok) { $("say").value = ""; loadChat(); } });
}
function sayKey(ev) {
  if (ev.key === "Enter" && !ev.shiftKey && !ev.isComposing) { ev.preventDefault(); sendSay(); }
}
async function loadChat() {
  let items;
  try { items = await (await fetch("/chat?n=50")).json(); } catch (e) { return; }
  const box = $("chat");
  const atBottom = box.scrollTop + box.clientHeight >= box.scrollHeight - 20;
  box.textContent = "";
  for (const e of items) {
    const div = document.createElement("div");
    div.className = "msg " + (e.from === "operator" ? "op" : "pimlo");
    const t = document.createElement("span");
    t.className = "t"; t.textContent = new Date(e.t * 1000).toLocaleTimeString() + " ";
    div.appendChild(t);
    div.appendChild(document.createTextNode(e.text));
    box.appendChild(div);
  }
  if (atBottom) box.scrollTop = box.scrollHeight;
}
function applyModels() {
  post("set_models", {slow: $("slow").value, escalation: $("esc").value});
}

function fill(sel, models, current) {
  sel.textContent = "";
  for (const m of models) {
    const o = document.createElement("option");
    o.value = m; o.textContent = m;
    if (m === current) o.selected = true;
    sel.appendChild(o);
  }
}
async function loadModels() {
  try {
    const [models, status] = await Promise.all([
      fetch("/models").then((r) => r.json()),
      fetch("/status").then((r) => r.json())]);
    fill($("slow"), models, status.slow_model);
    fill($("esc"), models, status.escalation_model);
  } catch (e) { msg("could not load models"); }
}

function bump(id, src) { $(id).src = src + "?t=" + Date.now(); }
setInterval(() => bump("game", "/frame.png"), 200);
setInterval(() => bump("stream", "/stream.jpg"), 2000);

async function pollStatus() {
  try {
    const r = await fetch("/status");
    const st = await r.json();
    $("status").textContent = JSON.stringify(st, null, 2);
    $("pending").textContent = "pending: " + (st.operator_pending || 0);
  } catch (e) { $("status").textContent = "status unavailable"; }
}
async function pollNotebook() {
  try { $("notebook").textContent = await (await fetch("/notebook")).text(); }
  catch (e) { $("notebook").textContent = "notebook unavailable"; }
}
async function pollEvents() {
  try {
    const lines = await (await fetch("/events?n=50")).json();
    $("events").textContent = lines.map((l) => JSON.stringify(l)).join("\\n");
  } catch (e) { $("events").textContent = "events unavailable"; }
}

function cell(text, cls) {
  const td = document.createElement("td");
  td.textContent = text;
  if (cls) td.className = cls;
  return td;
}
function button(text, onclick, disabled) {
  const b = document.createElement("button");
  b.textContent = text; b.onclick = onclick; b.disabled = !!disabled;
  return b;
}
async function runPost(path, body) {
  try {
    const r = await fetch(path, {method: "POST", headers: {"Content-Type": "application/json"},
      body: JSON.stringify(body)});
    const data = await r.json().catch(() => ({}));
    if (!r.ok) { msg(data.error || ("HTTP " + r.status)); return null; }
    return data;
  } catch (e) { msg("request failed"); return null; }
}
async function loadRuns() {
  let runs;
  try { runs = await (await fetch("/runs")).json(); }
  catch (e) { return; }  // keep the last table: the service restarts during a switch
  const tbody = $("runs");
  tbody.textContent = "";
  for (const r of runs) {
    const tr = document.createElement("tr");
    tr.appendChild(cell(r.name, "brk"));
    tr.appendChild(cell(r.game, "brk"));
    tr.appendChild(cell(new Date(r.created * 1000).toLocaleString()));
    const acts = cell("", "acts");
    if (r.current) {
      const mark = document.createElement("span");
      mark.className = "cur"; mark.textContent = "current";
      acts.appendChild(mark);
    } else {
      acts.appendChild(button("Switch", () => switchRun(r.id)));
    }
    acts.appendChild(button("Rename", () => renameRun(r.id, r.name)));
    acts.appendChild(button("Archive", () => archiveRun(r.id, r.name), r.current));
    tr.appendChild(acts);
    tbody.appendChild(tr);
  }
}
async function loadGames() {
  try {
    const games = await (await fetch("/games")).json();
    const sel = $("rgame");
    sel.textContent = "";
    for (const g of games) {
      const why = !g.playable ? "no ROM" : (!g.supported ? "console not supported yet" : "");
      const o = document.createElement("option");
      o.value = g.id;
      o.textContent = why ? g.id + " (" + why + ")" : g.id;
      o.disabled = !!why;
      sel.appendChild(o);
    }
  } catch (e) { msg("could not load games"); }
}
async function switchRun(id) {
  if (!confirm("Switch to this run? The bot restarts and is off air for about a minute.")) return;
  if (await runPost("/runs/switch", {id: id})) msg("Switching — back in about a minute");
  loadRuns();
}
async function renameRun(id, current) {
  const name = prompt("New name (1-60 characters)", current);
  if (name === null) return;
  if (await runPost("/runs/rename", {id: id, name: name})) msg("renamed");
  loadRuns();
}
async function archiveRun(id, name) {
  if (!confirm("Archive '" + name + "'? It moves to runs/.archive; you can restore it by hand.")) return;
  if (await runPost("/runs/archive", {id: id})) msg("archived " + name);
  loadRuns();
}
async function createRun(ev) {
  ev.preventDefault();
  const switchNow = $("rswitch").checked;
  const data = await runPost("/runs", {game: $("rgame").value, name: $("rname").value,
    switch: switchNow});
  if (!data) return;
  $("rname").value = "";
  msg(switchNow ? "Switching — back in about a minute" : "created " + data.run.name);
  loadRuns();
}

loadModels();
loadGames(); loadRuns();
pollStatus(); pollNotebook(); pollEvents(); loadChat();
setInterval(pollStatus, 1000);
setInterval(loadChat, 2000);
setInterval(pollNotebook, 5000);
setInterval(pollEvents, 2000);
setInterval(loadRuns, 5000);
</script>
</body></html>
"""


def _is_chat_line(e: Any) -> bool:
    """Operator-chat lines shown to the page; "delivered" markers are bookkeeping for the bot."""
    return not (isinstance(e, dict) and e.get("from") == "delivered")


def _last_events(path: Path, n: int, keep: Callable[[Any], bool] = lambda e: True) -> list[Any]:
    if not path.exists():
        return []
    with path.open("rb") as f:
        size = f.seek(0, io.SEEK_END)
        start = max(0, size - _TAIL_BYTES)
        f.seek(start)
        lines = f.read().split(b"\n")
    if start > 0:
        lines = lines[1:]  # the first piece may be the end of a line we did not read
    events = []
    for line in reversed(lines):
        if not line.strip():
            continue
        try:
            e = json.loads(line)
        except ValueError:
            continue  # a partly written last line while the bot appends
        if keep(e):
            events.append(e)
        if len(events) == n:
            break
    return events[::-1]


class _Reject(Exception):
    """A request refused before its handler runs: the status code and the error message."""

    def __init__(self, code: int, error: str) -> None:
        super().__init__(error)
        self.code, self.error = code, error


class _Handler(BaseHTTPRequestHandler):
    server: _AdminServer
    timeout = 10  # seconds; a stalled client must not pin a thread

    def log_message(self, format: str, *args) -> None:
        pass

    def _send(self, code: int, body: bytes, content_type: str) -> None:
        self.send_response(code)
        self.send_header("Content-Type", content_type)
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Cache-Control", "no-store")
        self.end_headers()
        self.wfile.write(body)

    def _json(self, code: int, obj: Any) -> None:
        self._send(code, json.dumps(obj).encode("utf-8"), "application/json")

    def _file(self, path: Path, content_type: str) -> None:
        if not path.is_file():
            self._send(404, b"not found", "text/plain; charset=utf-8")
            return
        self._send(200, path.read_bytes(), content_type)

    def do_GET(self) -> None:
        ctl = self.server.controller
        url = urlsplit(self.path)
        run_dir = ctl.run_dir
        if url.path == "/":
            self._send(200, PAGE.encode("utf-8"), "text/html; charset=utf-8")
        elif url.path == "/frame.png":
            frame = ctl.latest_frame()
            if frame is None:
                self._send(503, b"no frame yet", "text/plain; charset=utf-8")
                return
            buf = io.BytesIO()
            Image.fromarray(frame).save(buf, format="PNG")
            self._send(200, buf.getvalue(), "image/png")
        elif url.path == "/stream.jpg":
            self._file(run_dir / "stream.jpg", "image/jpeg")
        elif url.path == "/look.png":
            self._file(run_dir / "look.png", "image/png")
        elif url.path == "/status":
            self._json(200, ctl.status())
        elif url.path == "/notebook":
            self._file(run_dir / "notebook.json", "application/json")
        elif url.path in ("/events", "/chat"):
            try:
                n = int(parse_qs(url.query).get("n", ["50"])[0])
            except ValueError:
                self._json(400, {"error": "n must be an integer"})
                return
            n = min(max(n, 1), 500)
            if url.path == "/events":
                self._json(200, _last_events(run_dir / "events.jsonl", n))
            else:
                self._json(200, _last_events(run_dir / "operator.jsonl", n, _is_chat_line))
        elif url.path == "/models":
            self._json(200, ctl.list_models())
        elif url.path == "/runs":
            self._json(200, ctl.list_runs())
        elif url.path == "/games":
            self._json(200, ctl.list_games())
        else:
            self._send(404, b"not found", "text/plain; charset=utf-8")

    def _read_body(self) -> Any:
        """The parsed JSON body; raises _Reject for a bad Content-Length, size or JSON."""
        try:
            length = int(self.headers.get("Content-Length", "0"))
        except ValueError:
            raise _Reject(400, "Content-Length must be an integer")
        if length < 0:
            raise _Reject(400, "Content-Length must not be negative")
        if length > MAX_BODY_BYTES:
            raise _Reject(413, f"body over {MAX_BODY_BYTES} bytes")
        try:
            return json.loads(self.rfile.read(length) or b"null")
        except ValueError:
            raise _Reject(400, "body must be JSON")

    def do_POST(self) -> None:
        path = urlsplit(self.path).path
        if path != "/command" and path not in RUN_FIELDS:
            self._send(404, b"not found", "text/plain; charset=utf-8")
            return
        try:
            body = self._read_body()
        except _Reject as e:
            self._json(e.code, {"error": e.error})
            return
        if path == "/command":
            self._command(body)
        else:
            self._run_post(path, body)

    def _command(self, body: Any) -> None:
        name = body.get("name") if isinstance(body, dict) else None
        args = body.get("args", {}) if isinstance(body, dict) else None
        if not isinstance(name, str) or name not in COMMAND_ARGS:
            self._json(400, {"error": f"unknown command: {name!r}"})
            return
        if not isinstance(args, dict) or not set(args) <= COMMAND_ARGS[name]:
            self._json(400, {"error": f"bad args for {name}"})
            return
        if any(not isinstance(v, str) for v in args.values()):
            self._json(400, {"error": "args must be strings"})
            return
        ctl = self.server.controller
        if name == "set_models":
            ids = ctl.list_models()  # empty when the planner is unreachable: accept unchecked
            for v in args.values():
                if ids and v not in ids:
                    self._json(400, {"error": f"unknown model {v}"})
                    return
        if name == "restart_stream":
            ctl.restart_stream()
        else:
            ctl.command(name, **args)
        self._json(200, {"ok": True})

    def _run_post(self, path: str, body: Any) -> None:
        fields = RUN_FIELDS[path]
        if not isinstance(body, dict) or not all(isinstance(body.get(f), str) for f in fields):
            self._json(400, {"error": f"body needs string fields: {', '.join(fields)}"})
            return
        switch = body.get("switch", False) if path == "/runs" else False
        if not isinstance(switch, bool):
            self._json(400, {"error": "switch must be true or false"})
            return
        ctl = self.server.controller
        try:
            if path == "/runs":
                run = ctl.create_run(body["game"], body["name"])
                if switch:
                    ctl.switch_run(run["id"])
                self._json(200, {"ok": True, "run": run})
            elif path == "/runs/switch":
                ctl.switch_run(body["id"])
                self._json(200, {"ok": True})
            elif path == "/runs/rename":
                ctl.rename_run(body["id"], body["name"])
                self._json(200, {"ok": True})
            else:
                ctl.archive_run(body["id"])
                self._json(200, {"ok": True})
        except KeyError as e:
            self._json(404, {"error": str(e)})
        except ValueError as e:
            self._json(400, {"error": str(e)})


class _AdminServer(ThreadingHTTPServer):
    daemon_threads = True
    controller: Controller


def serve(controller: Controller, host: str, port: int) -> ThreadingHTTPServer:
    server = _AdminServer((host, port), _Handler)
    server.controller = controller
    threading.Thread(target=server.serve_forever, daemon=True, name="admin-http").start()
    return server
