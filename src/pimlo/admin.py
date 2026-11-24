"""LAN admin web page: live game view, status, bot controls, notebook and events.

The page lives in admin_static/ and is served from there; /feed streams live video and audio.
No login: access is limited by the Host header (IP addresses, localhost, this machine's name,
PIMLO_ADMIN_HOSTS) and POSTs must be same-origin JSON. Everything is served from one process
with the stdlib HTTP server, each request on its own daemon thread.
"""

from __future__ import annotations

import io
import ipaddress
import json
import math
import socket
import struct
import threading
import time
from collections.abc import Callable, Iterable
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import Any, Protocol
from urllib.parse import parse_qs, urlsplit

import numpy as np
from PIL import Image

from pimlo import config, model_profiles, planner_client, run_settings
from pimlo.audiobus import AudioBus
from pimlo.framebus import FrameBus
from pimlo.progress import F_TURNS, event_kind, upgrade_progress, upgrade_sample


class Controller(Protocol):
    def command(self, name: str, **args) -> None: ...  # raises Unavailable when it cannot take commands now
    def status(self) -> dict: ...
    def latest_frame(self) -> np.ndarray | None: ...
    def restart_stream(self) -> None: ...
    def set_stream(self, on: bool) -> None: ...
    def list_models(self) -> list[str]: ...
    def model_state(self) -> dict: ...
    def list_runs(self) -> list[dict]: ...
    def list_games(self) -> list[dict]: ...
    def create_run(self, game: str, name: str) -> dict: ...
    def switch_run(self, run_id: str) -> None: ...
    def rename_run(self, run_id: str, name: str) -> None: ...
    def archive_run(self, run_id: str) -> None: ...
    def list_prompts(self) -> list[dict]: ...
    def set_prompt(self, prompt_id: str, text: str) -> None: ...
    def reset_prompt(self, prompt_id: str) -> None: ...
    def set_run_setting(self, name: str, value: bool) -> dict: ...
    def set_budget_cap(self, cap_usd: float) -> dict: ...  # raises ValueError or OSError, like set_run_setting
    run_dir: Path


# Command name -> the only args it accepts. The stream commands are handled separately.
COMMAND_ARGS: dict[str, frozenset[str]] = {
    "pause": frozenset(),
    "resume": frozenset(),
    "turn_now": frozenset(),
    "reset": frozenset(),
    "set_models": frozenset({"slow", "escalation"}),
    "say": frozenset({"text"}),
    "restart_stream": frozenset(),
    "stream_on": frozenset(),
    "stream_off": frozenset(),
}
COMMAND_ALIASES = {"look_now": "turn_now"}  # old names still accepted from scripts

# POST /runs... path -> the string fields its JSON body must carry.
RUN_FIELDS: dict[str, tuple[str, ...]] = {
    "/runs": ("game", "name"),
    "/runs/switch": ("id",),
    "/runs/rename": ("id", "name"),
    "/runs/archive": ("id",),
}

# POST /prompts... path -> the string fields its JSON body must carry.
PROMPT_FIELDS: dict[str, tuple[str, ...]] = {
    "/prompts/set": ("id", "text"),
    "/prompts/reset": ("id",),
}

MAX_BODY_BYTES = 65536
_TAIL_BYTES = 256 * 1024  # events.jsonl can be ~50 MB; only its end is needed

STATIC_DIR = Path(__file__).parent / "admin_static"
STATIC = {"app.css": "text/css; charset=utf-8", "app.js": "text/javascript; charset=utf-8",
          "feed.js": "text/javascript; charset=utf-8"}

FEED_MAX_VIEWERS = 3
FEED_TICK_S = 0.008
FEED_KEEPALIVE_S = 1.0
FEED_SNDBUF = 256 * 1024
_HELLO, _FRAME, _AUDIO, _KEEPALIVE = 0, 1, 2, 3  # message types on /feed
_MSG = struct.Struct("<BI")  # type (u8), payload length (u32 LE)


def _msg(kind: int, payload: bytes) -> bytes:
    return _MSG.pack(kind, len(payload)) + payload


def _is_chat_line(e: Any) -> bool:
    """Operator-chat lines shown to the page; "delivered" markers are bookkeeping for the bot."""
    return not (isinstance(e, dict) and e.get("from") == "delivered")


def _current_kinds(events: list) -> list:
    """Events with the kind names of runs written before the look -> turn rename mapped to the new ones."""
    return [{**e, "kind": event_kind(e["kind"])} if isinstance(e, dict) and "kind" in e else e
            for e in events]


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


def _chat_lines(run_dir: Path, n: int) -> list:
    lines = _last_events(run_dir / "operator.jsonl", 2000)
    upto = max((e["upto"] for e in lines if isinstance(e, dict) and e.get("from") == "delivered"
                and isinstance(e.get("upto"), (int, float))), default=float("-inf"))
    gone_kinds = ("operator_undeliverable", "operator_dropped")
    gone = [(e.get("t"), e.get("text")) for e in _last_events(
        run_dir / "events.jsonl", 500,
        lambda e: isinstance(e, dict) and e.get("kind") in gone_kinds)]
    chat = [e for e in lines if _is_chat_line(e)][-n:]
    for e in chat:
        if not (isinstance(e, dict) and e.get("from") == "operator"
                and isinstance(e.get("t"), (int, float))):
            continue
        # shortcut: gave_up matches by text, so two identical messages can both show gave_up;
        # upgrade if the bot ever logs message ids.
        if any(text == e.get("text") and isinstance(gt, (int, float)) and gt >= e["t"]
               for gt, text in gone):
            e["state"] = "gave_up"
        else:
            e["state"] = "delivered" if e["t"] <= upto else "pending"
    return chat


_PROGRESS_KEYS = ("t", "wall_s", F_TURNS, "milestones", "areas")


def _progress_history(path: Path, n: int) -> list[dict]:
    """Samples from progress.jsonl, oldest first, at most n of them (first and last kept)."""
    if not path.exists():
        return []
    samples = []
    for line in path.read_bytes().split(b"\n"):
        if not line.strip():
            continue
        try:
            e = json.loads(line)
        except ValueError:
            continue  # a partly written last line while the bot appends
        if isinstance(e, dict):
            e = upgrade_sample(e)
            samples.append({k: e.get(k) for k in _PROGRESS_KEYS})
    if len(samples) > n:
        samples = [samples[round(i * (len(samples) - 1) / (n - 1))] for i in range(n)]
    return samples


class Unavailable(Exception):
    """The controller cannot take this request now; answered 503 with the message."""


class _Reject(Exception):
    """A request refused before its handler runs: the status code and the error message."""

    def __init__(self, code: int, error: str) -> None:
        super().__init__(error)
        self.code, self.error = code, error


def host_allowed(host_header: str | None, allowed: frozenset[str]) -> bool:
    """True when a Host header names an IP literal or one of the allowed names (port ignored)."""
    if not host_header:
        return False
    if host_header.startswith("["):  # bracketed IPv6, optionally with a port
        end = host_header.find("]")
        if end < 0:
            return False
        name, rest = host_header[1:end], host_header[end + 1:]
        if rest and not (rest[0] == ":" and rest[1:].isdigit()):
            return False
    else:
        if host_header.count(":") > 1:  # an unbracketed IPv6 address is ambiguous
            return False
        name, sep, port = host_header.partition(":")
        if sep and not port.isdigit():
            return False
    name = name.lower().removesuffix(".")
    if not name:
        return False
    try:
        ipaddress.ip_address(name)
        return True
    except ValueError:
        return name in allowed


class _Handler(BaseHTTPRequestHandler):
    server: _AdminServer
    timeout = 10  # seconds; a stalled client must not pin a thread

    def log_message(self, format: str, *args) -> None:
        pass

    def parse_request(self) -> bool:
        # Runs before any method dispatch, so HEAD/OPTIONS/unknown methods are Host-checked too.
        if not super().parse_request():
            return False
        hosts = self.headers.get_all("Host") or []
        # A rebound attacker page reaches us under its own hostname; IPs and known names can't be rebound.
        if len(hosts) != 1 or not host_allowed(hosts[0], self.server.allowed_hosts):
            self.close_connection = True  # a HEAD reply carries bytes the client won't read
            self._json(403, {"error": "host not allowed"})
            return False
        return True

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

    def _static(self, name: str) -> None:
        if name not in STATIC:  # a whitelist: no other request input ever becomes a path
            self._send(404, b"not found", "text/plain; charset=utf-8")
            return
        self._file(STATIC_DIR / name, STATIC[name])

    def _feed(self) -> None:
        slots = self.server.feed_slots
        if not slots.acquire(blocking=False):
            self._json(503, {"error": "too many feed viewers"})
            return
        run_dir = self.server.controller.run_dir
        bus = abus = None
        try:
            if not (run_dir / "frame.bin").exists():
                self._json(503, {"error": "no feed yet"})
                return
            try:
                bus = FrameBus(run_dir / "frame.bin", create=False)
            except (OSError, ValueError):  # file exists but the writer has not grown it yet
                self._json(503, {"error": "no feed yet"})
                return
            if (run_dir / "audio.bin").exists():
                try:
                    abus = AudioBus(run_dir / "audio.bin", create=False)
                except (OSError, ValueError):
                    abus = None
            try:
                self.connection.setsockopt(socket.SOL_SOCKET, socket.SO_SNDBUF, FEED_SNDBUF)
            except OSError:
                pass
            self.send_response(200)
            self.send_header("Content-Type", "application/octet-stream")
            self.send_header("Cache-Control", "no-store")
            self.end_headers()
            hello = {"rate": abus.rate if abus is not None else 0, "channels": 2}
            self.wfile.write(_msg(_HELLO, json.dumps(hello).encode("utf-8")))
            self._feed_loop(bus, abus)
        except OSError:
            pass  # the viewer went away, or stalled past the socket timeout: normal, not an error
        finally:
            if bus is not None:
                bus.close()
            if abus is not None:
                abus.close()
            slots.release()

    def _feed_loop(self, bus: FrameBus, abus: AudioBus | None) -> None:
        last = -1
        quiet_since = time.monotonic()
        while True:
            out = bytearray()
            s = bus.seq()
            if s != last and s != 0:
                seq, frame = bus.read()
                if frame is not None and seq != last:
                    last = seq
                    h, w = frame.shape[:2]
                    out += _msg(_FRAME, struct.pack("<HH", w, h) + frame.tobytes())
            if abus is not None:
                pcm = abus.read_new()
                if len(pcm):
                    out += _msg(_AUDIO, pcm.astype("<i2").tobytes())
            # the keepalive write is what notices a viewer that has closed its end
            if not out and time.monotonic() - quiet_since >= FEED_KEEPALIVE_S:
                out += _msg(_KEEPALIVE, b"")
            if out:
                self.wfile.write(out)
                quiet_since = time.monotonic()
            time.sleep(FEED_TICK_S)

    def do_GET(self) -> None:
        ctl = self.server.controller
        url = urlsplit(self.path)
        run_dir = ctl.run_dir
        if url.path == "/":
            self._file(STATIC_DIR / "index.html", "text/html; charset=utf-8")
        elif url.path.startswith("/static/"):
            self._static(url.path.removeprefix("/static/"))
        elif url.path == "/feed":
            self._feed()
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
        elif url.path == "/turn.png":
            # runs before the rename wrote look.png
            png = run_dir / "turn.png" if (run_dir / "turn.png").exists() else run_dir / "look.png"
            self._file(png, "image/png")
        elif url.path == "/status":
            self._json(200, ctl.status())
        elif url.path == "/notebook":
            self._file(run_dir / "notebook.json", "application/json")
        elif url.path == "/progress":
            try:
                doc = upgrade_progress(json.loads((run_dir / "progress.json").read_text(encoding="utf-8")))
            except (OSError, ValueError):
                doc = None
            if doc is None:  # missing (404) or not a version we know: served as it is
                self._file(run_dir / "progress.json", "application/json")
            else:
                self._json(200, doc)
        elif url.path == "/progress/history":
            try:
                n = int(parse_qs(url.query).get("n", ["300"])[0])
            except ValueError:
                self._json(400, {"error": "n must be an integer"})
                return
            self._json(200, _progress_history(run_dir / "progress.jsonl", min(max(n, 2), 2000)))
        elif url.path == "/prompts":
            self._json(200, ctl.list_prompts())
        elif url.path == "/last_prompt":
            self._file(run_dir / "last_prompt.json", "application/json")
        elif url.path in ("/events", "/chat"):
            try:
                n = int(parse_qs(url.query).get("n", ["50"])[0])
            except ValueError:
                self._json(400, {"error": "n must be an integer"})
                return
            n = min(max(n, 1), 500)
            if url.path == "/events":
                self._json(200, _current_kinds(_last_events(run_dir / "events.jsonl", n)))
            else:
                self._json(200, _chat_lines(run_dir, n))
        elif url.path == "/models":
            ids = ctl.list_models()
            loaded = {i.get("model") for i in (ctl.model_state().get("loaded") or []) if isinstance(i, dict)}
            listed: dict[str, list[str]] = {}
            for pid, prov in _providers().items():
                if prov.get("list_models"):
                    try:
                        listed[pid] = planner_client.list_provider_models(prov)
                    except planner_client.PlannerError:
                        pass  # that provider's profiled models still come through list_models()
            self._json(200, model_catalog(ids, loaded, listed, _local_label()))
        elif url.path == "/models/loaded":
            self._json(200, ctl.model_state())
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

    def _post_allowed(self) -> bool:
        """Send 403 for a cross-origin POST or 415 for a non-JSON one; True when it may proceed."""
        # Cross-site POSTs carry Origin; a non-JSON type lets a page skip the CORS preflight.
        origin = self.headers.get("Origin")
        if origin is not None:
            try:
                netloc = urlsplit(origin).netloc.lower()
            except ValueError:
                netloc = ""
            if not netloc or netloc != (self.headers.get("Host") or "").lower():
                self._json(403, {"error": "cross-origin request refused"})
                return False
        if self.headers.get_content_type() != "application/json":
            self._json(415, {"error": "Content-Type must be application/json"})
            return False
        return True

    def do_POST(self) -> None:
        path = urlsplit(self.path).path
        if path not in ("/command", "/settings", "/budget") and path not in RUN_FIELDS and path not in PROMPT_FIELDS:
            self._send(404, b"not found", "text/plain; charset=utf-8")
            return
        if not self._post_allowed():
            return
        try:
            body = self._read_body()
        except _Reject as e:
            self._json(e.code, {"error": e.error})
            return
        if path == "/command":
            self._command(body)
        elif path == "/settings":
            self._settings_post(body)
        elif path == "/budget":
            self._budget_post(body)
        elif path in RUN_FIELDS:
            self._run_post(path, body)
        else:
            self._prompt_post(path, body)

    def _command(self, body: Any) -> None:
        name = body.get("name") if isinstance(body, dict) else None
        name = COMMAND_ALIASES.get(name, name) if isinstance(name, str) else name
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
                # a listed provider's id is valid even when its listing is down
                if ids and v not in ids and not model_profiles.is_remote(v):
                    self._json(400, {"error": f"unknown model {v}"})
                    return
        try:
            if name == "restart_stream":
                ctl.restart_stream()
            elif name in ("stream_on", "stream_off"):
                ctl.set_stream(name == "stream_on")
            else:
                ctl.command(name, **args)
        except Unavailable as e:
            self._json(503, {"error": str(e)})
            return
        self._json(200, {"ok": True})

    def _fields_ok(self, body: Any, fields: tuple[str, ...]) -> bool:
        if isinstance(body, dict) and all(isinstance(body.get(f), str) for f in fields):
            return True
        self._json(400, {"error": f"body needs string fields: {', '.join(fields)}"})
        return False

    def _prompt_post(self, path: str, body: Any) -> None:
        if not self._fields_ok(body, PROMPT_FIELDS[path]):
            return
        ctl = self.server.controller
        try:
            if path == "/prompts/set":
                ctl.set_prompt(body["id"], body["text"])
            else:
                ctl.reset_prompt(body["id"])
        except ValueError as e:  # validation errors show inline on the page
            self._json(400, {"error": str(e)})
            return
        except OSError as e:  # e.g. override path is a directory, or disk full
            self._json(400, {"error": "could not write the override: " + str(e)})
            return
        self._json(200, {"ok": True})

    def _settings_post(self, body: Any) -> None:
        name = body.get("name") if isinstance(body, dict) else None
        if not isinstance(name, str) or name not in run_settings.DEFAULTS:
            self._json(400, {"error": f"unknown setting: {name!r}"})
            return
        value = body.get("value")
        if not isinstance(value, bool):
            self._json(400, {"error": "value must be true or false"})
            return
        try:
            settings = self.server.controller.set_run_setting(name, value)
        except ValueError as e:
            self._json(400, {"error": str(e)})
            return
        except OSError as e:
            self._json(500, {"error": "could not save the setting: " + str(e)})
            return
        self._json(200, {"ok": True, "settings": settings})

    def _budget_post(self, body: Any) -> None:
        cap = body.get("cap_usd") if isinstance(body, dict) else None
        try:
            cap = float(cap) if isinstance(cap, (int, float)) and not isinstance(cap, bool) else None
        except OverflowError:  # a huge JSON integer
            cap = None
        if not (cap is not None and math.isfinite(cap) and 0 <= cap <= 10000):
            self._json(400, {"error": "cap_usd must be a number from 0 to 10000"})
            return
        try:
            spend = self.server.controller.set_budget_cap(cap)
        except ValueError as e:
            self._json(400, {"error": str(e)})
            return
        except OSError as e:
            self._json(500, {"error": "could not save the cap: " + str(e)})
            return
        self._json(200, {"ok": True, "spend": spend})

    def _run_post(self, path: str, body: Any) -> None:
        if not self._fields_ok(body, RUN_FIELDS[path]):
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
    feed_slots: threading.BoundedSemaphore
    allowed_hosts: frozenset[str]


def _providers() -> dict[str, dict]:
    try:
        return model_profiles.load_providers()
    except (OSError, ValueError):
        return {}


def _local_label() -> str:
    """The configured lmstudio_label (PIMLO_LMSTUDIO_LABEL) when set, else the planner URL's host:
    "aspen · LM Studio" for http://aspen.local...; an IP address is shown as it is."""
    try:
        settings = config.load_settings()
        if settings.lmstudio_label:
            return f"{settings.lmstudio_label} · LM Studio"
        host = urlsplit(settings.planner_url).hostname or ""
    except ValueError:  # bad settings must not break the model list
        host = ""
    try:
        ipaddress.ip_address(host)
        name = host  # an IP address has no short name
    except ValueError:
        name = host.split(".")[0]
    return f"{name} · LM Studio" if name else "LM Studio"


def model_catalog(local_ids: list[str], loaded: set[str], listed: dict[str, list[str]],
                  local_label: str) -> list[dict]:
    """The model picker's entries: local models first, then each provider's, sorted by group and name.
    listed maps a provider id to the upstream ids its GET /models returned."""
    candidates: list[str] = []
    for mid in [*local_ids, *(f"{pid}/{name}" for pid, names in listed.items()
                              for name in names if isinstance(name, str) and name)]:
        if isinstance(mid, str) and mid and mid not in candidates:
            candidates.append(mid)
    try:
        entries = []
        for mid in candidates:
            prov = model_profiles.provider(mid)
            if prov is None:
                entries.append({"id": mid, "name": mid, "group": local_label,
                                "note": "loaded" if mid in loaded else ""})
                continue
            p = model_profiles.price(mid)
            parts = []
            if p and all(v == 0 for v in p.values()):
                parts.append("free")
            elif p:
                parts.append(f"${p['input_per_m']:.2f}/${p['output_per_m']:.2f} per M")
            if model_profiles.not_working(mid):
                parts.append("not working yet")
            entries.append({"id": mid, "name": prov["model"], "group": prov["label"], "note": " · ".join(parts)})
    except (OSError, ValueError):  # profiles cannot be read: every model is a plain local one
        return [{"id": mid, "name": mid, "group": local_label, "note": ""} for mid in candidates]
    return sorted(entries, key=lambda e: (e["group"] != local_label, e["group"].casefold(),
                                          e["name"].casefold()))


def _norm_host_name(name: str) -> str:
    """Lowercase, and drop surrounding space and a trailing dot (FQDN form: "apple.lan.")."""
    return name.strip().lower().rstrip(".")


def serve(controller: Controller, host: str, port: int,
          admin_hosts: Iterable[str] = ()) -> ThreadingHTTPServer:
    name = _norm_host_name(socket.gethostname())
    names = {"localhost", name} | ({name + ".local"} if name and "." not in name else set())
    names |= {_norm_host_name(h) for h in admin_hosts}
    server = _AdminServer((host, port), _Handler)
    server.allowed_hosts = frozenset(n for n in names if n)
    server.controller = controller
    server.feed_slots = threading.BoundedSemaphore(FEED_MAX_VIEWERS)
    threading.Thread(target=server.serve_forever, daemon=True, name="admin-http").start()
    return server
