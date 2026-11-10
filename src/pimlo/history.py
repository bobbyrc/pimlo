"""History archive: closed event-log segments (gzipped, kept forever) and one JSON line per model
turn (full prompt, answer and a small lossless PNG of the screen) in hourly segment files, gzipped
once the hour is over and deleted after TURN_RETENTION_DAYS. Never raises: the bot runs unattended,
so a failure is reported once per outage (a returned message) and the bot carries on."""

import base64
import calendar
import gzip
import hashlib
import io
import json
import os
import re
import shutil
import time
from pathlib import Path

import numpy as np
from PIL import Image

SUBDIR = "history"
TURN_RETENTION_DAYS = 90
MAX_THUMB_W, MAX_THUMB_H = 256, 240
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


class HistoryArchive:
    def __init__(self, run_dir: Path, root: Path | None = None,
                 retention_days: float = TURN_RETENTION_DAYS) -> None:
        self.run_dir = run_dir
        self.root = root
        self.retention_days = retention_days
        self.dir = root / run_dir.name if root is not None else run_dir / SUBDIR
        self._segment: str | None = None  # raw turn segment this object last wrote
        self._seen: set[tuple[str, str]] = set()  # system/frame shas stored in that segment
        self._failing = False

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

    def _fail(self, e: Exception) -> str | None:
        if self._failing:
            return None
        self._failing = True
        return f"{type(e).__name__}: {e}"

    def append_turn(self, *, t: float, model: str | None, escalated: bool, system: str,
                    user: str, frame: np.ndarray | None, answer: dict | None,
                    latency_s: float | None, prompt_tokens: int | None,
                    completion_tokens: int | None, error: str | None) -> str | None:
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
                   "latency_s": latency_s, "prompt_tokens": prompt_tokens,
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
        self._failing = False
        return None

    def archive_events(self) -> str | None:
        src = self.run_dir / "events.jsonl.1"
        if not src.exists():
            return None
        try:
            self._ensure_dir()
            with open(src, "rb") as f:
                first = f.readline(1_000_000)
            try:
                t0 = int(json.loads(first)["t"])
            except (ValueError, KeyError, TypeError, OverflowError):  # OverflowError: "t": Infinity
                t0 = int(src.stat().st_mtime)
            dest = self.dir / f"events-{t0}.jsonl.gz"
            if not dest.exists():
                _gzip_to(src, dest)
        except (OSError, ValueError) as e:
            return self._fail(e)
        self._failing = False
        return None
