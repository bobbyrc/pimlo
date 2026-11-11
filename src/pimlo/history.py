"""History archive: closed event-log segments (gzipped, kept forever) and one JSON line per model
turn (full prompt, answer and a small lossless PNG of the screen) in hourly segment files, gzipped
once the hour is over and deleted after TURN_RETENTION_DAYS. Never raises and never blocks: all disk
I/O runs on one background thread, so a write the OS holds (an external drive, a privacy prompt)
cannot freeze the bot. Callers only enqueue. A failure or a stalled write is reported once per
outage as a returned message, from a later append_turn, archive_events or poll()."""

import base64
import calendar
import gzip
import hashlib
import io
import json
import os
import queue
import re
import shutil
import threading
import time
from pathlib import Path

import numpy as np
from PIL import Image

SUBDIR = "history"
TURN_RETENTION_DAYS = 90
MAX_THUMB_W, MAX_THUMB_H = 640, 480  # every game pixel is kept up to 640x480 (all common screen modes); larger frames keep every k-th pixel
FORMAT_VERSION = 1
VOLUMES = Path("/Volumes")  # external drives mount here; a missing drive must not fall back to the system disk

_SEGMENT_GZ = re.compile(r"turns-(\d{8})-(\d{2})\.jsonl\.gz")


class HistoryUnavailable(OSError):
    """The history root is missing, typically an unmounted external drive."""


def thumbnail(frame: np.ndarray) -> np.ndarray:
    h, w = frame.shape[:2]
    k = max(1, -(-w // MAX_THUMB_W), -(-h // MAX_THUMB_H))
    return np.ascontiguousarray(frame[::k, ::k, :3], dtype=np.uint8)


def frame_sha(frame: np.ndarray) -> str:
    return hashlib.sha256(thumbnail(frame).tobytes()).hexdigest()[:16]


def frame_png(frame: np.ndarray) -> bytes:
    t = thumbnail(frame)
    h, w = t.shape[:2]
    colours, index = np.unique(t.reshape(-1, 3), axis=0, return_inverse=True)
    if len(colours) <= 256:
        im = Image.frombytes("P", (w, h), index.reshape(h, w).astype(np.uint8).tobytes())
        im.putpalette(colours.astype(np.uint8).tobytes())
    else:
        im = Image.frombytes("RGB", (w, h), t.tobytes())
    buf = io.BytesIO()
    im.save(buf, format="PNG", optimize=True)
    return buf.getvalue()


def prune(directory: Path, now: float, retention_days: float = TURN_RETENTION_DAYS,
          current: str | None = None) -> list[str]:
    """Delete closed turn segments (.jsonl.gz) whose hour ended before the retention cutoff."""
    cutoff = now - retention_days * 86400
    keep = None if current is None else current + ".gz"
    deleted = []
    for p in directory.iterdir():
        m = _SEGMENT_GZ.fullmatch(p.name)
        if m is None or p.name == keep or not p.is_file():
            continue
        try:
            hour_start = calendar.timegm(time.strptime(m[1] + m[2], "%Y%m%d%H"))
        except ValueError:
            continue
        if hour_start + 3600 <= cutoff:
            p.unlink()
            deleted.append(p.name)
    return sorted(deleted)


def _terminate_partial(path: Path) -> None:
    """A crash can leave a last line without its newline; end it so the next record starts clean."""
    if not path.is_file() or path.stat().st_size == 0:
        return
    with open(path, "rb") as f:
        f.seek(-1, os.SEEK_END)
        last = f.read(1)
    if last != b"\n":
        with open(path, "ab") as f:
            f.write(b"\n")


def _gzip_to(src: Path, dest: Path) -> None:
    tmp = dest.with_name(dest.name + ".tmp")
    with open(src, "rb") as f, gzip.open(tmp, "wb", compresslevel=6) as g:
        shutil.copyfileobj(f, g)
    os.replace(tmp, dest)


STALL_S = 10.0           # a worker job blocked this long is reported as a stall
EVENTS_TIMEOUT_S = 5.0   # archive_events waits at most this long for the copy of events.jsonl.1
MAX_PENDING = 64         # queued jobs; beyond this new turn records are dropped (counted)


class HistoryArchive:
    def __init__(self, run_dir: Path, root: Path | None = None,
                 retention_days: float = TURN_RETENTION_DAYS, *, stall_s: float = STALL_S,
                 events_timeout_s: float = EVENTS_TIMEOUT_S,
                 max_pending: int = MAX_PENDING) -> None:
        self.run_dir = run_dir
        self.root = root
        self.retention_days = retention_days
        self.dir = root / run_dir.name if root is not None else run_dir / SUBDIR
        self.stall_s = stall_s
        self.events_timeout_s = events_timeout_s
        self.max_pending = max_pending
        self._segment: str | None = None  # raw turn segment this object last wrote
        self._seen: set[tuple[str, str]] = set()  # system/frame shas stored in that segment
        self._lock = threading.Lock()  # guards _failing, which both threads touch
        self._failing = False
        self._jobs: queue.Queue = queue.Queue(maxsize=max_pending)
        self._msgs: queue.SimpleQueue = queue.SimpleQueue()  # failures for the caller to poll
        self._busy_since: float | None = None  # monotonic start of the worker's current job
        self._stall_reported_for: float | None = None  # the _busy_since already reported
        self._worker: threading.Thread | None = None
        self.dropped = 0

    def _ensure_dir(self) -> None:
        if self.root is None:
            self.dir.mkdir(exist_ok=True)
            return
        try:
            rel = self.root.relative_to(VOLUMES)
        except ValueError:
            rel = None
        if rel is not None and rel.parts:  # under /Volumes/<name>/: that drive must be mounted
            mount = VOLUMES / rel.parts[0]
            if not os.path.ismount(mount):
                raise HistoryUnavailable(
                    f"history dir {self.root} is not available ({mount} is not mounted)")
        self.dir.mkdir(parents=True, exist_ok=True)

    def _fail(self, e: Exception | str) -> str | None:
        msg = e if isinstance(e, str) else f"{type(e).__name__}: {e}"
        with self._lock:
            if self._failing:
                return None
            self._failing = True
        return msg

    def _ok(self) -> None:
        with self._lock:
            self._failing = False

    def _ensure_worker(self) -> None:
        if self._worker is None:
            self._worker = threading.Thread(target=self._run, name="history-archive", daemon=True)
            self._worker.start()

    def _run(self) -> None:
        while True:
            job, done = self._jobs.get()
            self._busy_since = time.monotonic()
            try:
                err = job()
            except Exception as e:  # never let one bad record kill the writer silently; it is reported
                err = self._fail(f"history archive error: {type(e).__name__}: {e}")
            finally:
                self._busy_since = None
            if err:  # queued before done is set, so a waiter that polls sees it
                self._msgs.put(err)
            if done is not None:
                done.set()

    def _submit(self, job, done: threading.Event | None = None) -> bool:
        self._ensure_worker()
        try:
            self._jobs.put_nowait((job, done))
            return True
        except queue.Full:
            self.dropped += 1
            return False

    def _stalled(self) -> bool:
        b = self._busy_since
        return b is not None and time.monotonic() - b > self.stall_s

    def poll(self) -> str | None:
        """Failures reported by the worker since the last call, and a stall report if a write is stuck."""
        msgs = []
        while True:
            try:
                msgs.append(self._msgs.get_nowait())
            except queue.Empty:
                break
        b = self._busy_since
        if self._stalled() and b != self._stall_reported_for:
            self._stall_reported_for = b
            m = self._fail(f"history archive stalled: a write to {self.dir} has been blocked for over {self.stall_s:g} s (a macOS privacy prompt or a hung drive?); new records are dropped while it lasts")
            if m is not None:
                msgs.append(m)
        return "; ".join(msgs) or None

    def flush(self, timeout: float = 5.0) -> bool:
        """Wait until every job queued so far has run. For tests and shutdown."""
        done = threading.Event()
        if not self._submit(lambda: None, done):
            return False
        return done.wait(timeout)

    def append_turn(self, *, t: float, model: str | None, escalated: bool, system: str,
                    user: str, frame: np.ndarray | None, answer: dict | None,
                    latency_s: float | None, prompt_tokens: int | None,
                    completion_tokens: int | None, error: str | None,
                    ttft_s: float | None = None, finish_reason: str | None = None) -> str | None:
        kw = dict(t=t, model=model, escalated=escalated, system=system, user=user,
                  frame=None if frame is None else np.array(frame, copy=True),  # the emulator reuses its buffer
                  answer=answer, latency_s=latency_s, prompt_tokens=prompt_tokens,
                  completion_tokens=completion_tokens, error=error, ttft_s=ttft_s, finish_reason=finish_reason)
        self._submit(lambda: self._append_turn_sync(**kw))
        return self.poll()

    def _append_turn_sync(self, *, t: float, model: str | None, escalated: bool, system: str,
                          user: str, frame: np.ndarray | None, answer: dict | None,
                          latency_s: float | None, prompt_tokens: int | None,
                          completion_tokens: int | None, error: str | None,
                          ttft_s: float | None = None, finish_reason: str | None = None) -> str | None:
        try:
            self._ensure_dir()
            name = f"turns-{time.strftime('%Y%m%d-%H', time.gmtime(t))}.jsonl"
            path = self.dir / name
            changed = name != self._segment
            if changed:
                self._seen = set()
            if changed or self._failing:  # after a failed write the last line may be cut short
                _terminate_partial(path)

            new: set[tuple[str, str]] = set()
            sys_sha = hashlib.sha256(system.encode("utf-8", "surrogatepass")).hexdigest()[:16]
            system_rec: dict = {"sha": sys_sha}
            if ("system", sys_sha) not in self._seen:
                system_rec["text"] = system
                new.add(("system", sys_sha))

            frame_rec = None
            if frame is not None:
                thumb = thumbnail(frame)
                fsha = frame_sha(frame)
                frame_rec = {"sha": fsha, "w": int(thumb.shape[1]), "h": int(thumb.shape[0])}
                if ("frame", fsha) not in self._seen:
                    frame_rec["png"] = base64.b64encode(frame_png(frame)).decode("ascii")
                    new.add(("frame", fsha))

            rec = {"v": FORMAT_VERSION, "t": t, "model": model, "escalated": bool(escalated),
                   "system": system_rec, "user": user, "frame": frame_rec, "answer": answer,
                   "latency_s": latency_s, "ttft_s": ttft_s, "finish_reason": finish_reason,
                   "prompt_tokens": prompt_tokens,
                   "completion_tokens": completion_tokens, "error": error}
            with open(path, "a", encoding="utf-8") as f:
                f.write(json.dumps(rec, default=str) + "\n")
            self._seen |= new

            if changed:
                self._segment = name
                for raw in self.dir.glob("turns-*.jsonl"):
                    if raw.name == name:
                        continue
                    gz = raw.with_name(raw.name + ".gz")
                    if not gz.exists():
                        _gzip_to(raw, gz)
                    raw.unlink()
                prune(self.dir, time.time(), self.retention_days, current=name)
        except (OSError, ValueError) as e:
            return self._fail(e)
        self._ok()
        return None

    def archive_events(self) -> str | None:
        if not (self.run_dir / "events.jsonl.1").exists():
            return self.poll()
        done = threading.Event()
        if self._submit(self._archive_events_sync, done) and not self._stalled():
            if not done.wait(self.events_timeout_s):
                m = self._fail(f"history archive did not copy events.jsonl.1 within "
                               f"{self.events_timeout_s:g} s; rotating without it")
                return m or self.poll()
        return self.poll()

    def _archive_events_sync(self) -> str | None:
        src = self.run_dir / "events.jsonl.1"
        try:  # one handle for the name and the bytes: a rotation may replace the path at any time
            f = open(src, "rb")
        except FileNotFoundError:
            return None
        except OSError as e:
            return self._fail(e)
        try:
            with f:
                self._ensure_dir()
                first = f.readline(1_000_000)
                try:
                    t0 = int(json.loads(first)["t"])
                except (ValueError, KeyError, TypeError, OverflowError):  # OverflowError: "t": Infinity
                    t0 = int(os.fstat(f.fileno()).st_mtime)
                dest = self.dir / f"events-{t0}.jsonl.gz"
                if not dest.exists():
                    f.seek(0)
                    tmp = dest.with_name(dest.name + ".tmp")
                    with gzip.open(tmp, "wb", compresslevel=6) as g:
                        shutil.copyfileobj(f, g)
                    os.replace(tmp, dest)
        except (OSError, ValueError) as e:
            return self._fail(e)
        self._ok()
        return None
