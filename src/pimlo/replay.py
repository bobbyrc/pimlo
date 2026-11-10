"""Look back at what pimlo saw, thought and did at a turn. Read-only: it writes nothing except
the --png file.

It reads the run's events (archived event files, then the live log) and the per-turn archive of
model calls (one file per UTC hour), and joins them by time.

    uv run python -m pimlo.replay RUN_DIR [--history-dir DIR] (--turn N | --at TIME | --list)
        [--from TIME] [--to TIME] [--png PATH] [--system]
"""

import argparse
import base64
import bisect
import gzip
import json
import math
import re
import sys
import time
from collections.abc import Iterable, Iterator
from dataclasses import dataclass
from datetime import datetime
from pathlib import Path

from pimlo.config import load_settings
from pimlo.progress import event_kind

END_KINDS = {"turn", "turn_failed", "turn_discarded"}
EVENT_ARCHIVE = re.compile(r"events-(\d+)\.jsonl\.gz")
TURN_SEGMENT = re.compile(r"(turns-\d{8}-\d{2}\.jsonl)(\.gz)?")


@dataclass
class Turn:
    n: int  # 1-based turn number in the run
    t: float  # its turn_start time
    start: dict  # the turn_start event
    events: list[dict]
    end: dict | None  # its first END_KINDS event, or None


def history_dirs(run_dir: Path, root: Path | None) -> list[Path]:
    """The run's own history folder, then root/<run name>; missing and duplicate ones dropped."""
    candidates = [run_dir / "history"]
    if root is not None:
        candidates.append(root / run_dir.resolve().name)
    dirs, seen = [], set()
    for d in candidates:
        if not d.is_dir() or d.resolve() in seen:
            continue
        seen.add(d.resolve())
        dirs.append(d)
    return dirs


def _is_time(v) -> bool:
    return isinstance(v, (int, float)) and not isinstance(v, bool)


def _json_lines(path: Path, gz: bool) -> Iterator[dict]:
    """The JSON-object lines of a file. Bad lines are skipped; a truncated or corrupt gzip
    ends the file quietly."""
    try:
        f = gzip.open(path, "rt", encoding="utf-8", errors="replace") if gz \
            else open(path, encoding="utf-8", errors="replace")
        with f:
            for line in f:
                try:
                    obj = json.loads(line)
                except ValueError:
                    continue
                if isinstance(obj, dict):
                    yield obj
    except (EOFError, OSError):
        return


def _first_time(path: Path) -> float | None:
    """The t of the first line of a file that has a numeric t, or None."""
    for e in _json_lines(path, False):
        if _is_time(e.get("t")):
            return e["t"]
    return None


def iter_events(run_dir: Path, dirs: list[Path]) -> Iterator[dict]:
    """The run's events, oldest first, with kinds mapped to their current names."""
    archives = {}
    for d in dirs:
        for p in d.iterdir():
            m = EVENT_ARCHIVE.fullmatch(p.name)
            if m and p.is_file():
                archives.setdefault(p.name, (int(m.group(1)), p))
    # A crash after the writer gzipped events.jsonl.1 into events-<T>.jsonl.gz, before the
    # rotation finished, leaves that archive and .1 holding the same events: T is .1's first t.
    rotated = run_dir / "events.jsonl.1"
    first = _first_time(rotated) if rotated.is_file() else None
    if first is not None and math.isfinite(first):
        archives = {k: v for k, v in archives.items() if v[0] != int(first)}
    files = [p for _, p in sorted(archives.values(), key=lambda x: x[0])]
    files += [rotated, run_dir / "events.jsonl"]

    for path in files:
        if not path.is_file():
            continue
        for e in _json_lines(path, path.name.endswith(".gz")):
            if not (_is_time(e.get("t")) and isinstance(e.get("kind"), str)):
                continue
            e["kind"] = event_kind(e["kind"])
            yield e


def iter_turns(events: Iterable[dict]) -> Iterator[Turn]:
    """Group events into turns, lazily. Events before a turn_start (stuck, escalate) belong to
    that turn; events after a turn's end wait for the next turn_start. A turn is yielded when the
    next turn_start arrives (the last one when the input ends), so only one is held at a time."""
    pending: list[dict] = []
    current: Turn | None = None
    n = 0
    for e in events:
        if e["kind"] == "turn_start":
            if current is not None:
                yield current
            n += 1
            current = Turn(n=n, t=e["t"], start=e, events=pending + [e], end=None)
            pending = []
        elif current is not None and current.end is None:
            current.events.append(e)
            if e["kind"] in END_KINDS:
                current.end = e
        else:
            pending.append(e)
    if current is not None:
        yield current


def build_turns(events: Iterable[dict]) -> list[Turn]:
    return list(iter_turns(events))


def _stem(t: float) -> str:
    """The turn-archive segment that holds a time (UTC hour)."""
    return "turns-" + time.strftime("%Y%m%d-%H", time.gmtime(t)) + ".jsonl"


def _segments(dirs: list[Path]) -> dict[str, Path]:
    """Turn-archive segments by stem (turns-YYYYMMDD-HH.jsonl). A .gz copy wins over a raw one."""
    gz, raw = {}, {}
    for d in dirs:
        for p in d.iterdir():
            m = TURN_SEGMENT.fullmatch(p.name)
            if m and p.is_file():
                (gz if m.group(2) else raw).setdefault(m.group(1), p)
    return {**raw, **gz}


def _fill(rec: dict, texts: dict, pngs: dict) -> dict:
    """A copy of rec with the system text and frame png filled in from earlier records of the
    same segment, which carry them only the first time their sha appears."""
    out = dict(rec)
    system = rec.get("system")
    if isinstance(system, dict) and isinstance(system.get("sha"), str):
        system = dict(system)
        sha = system["sha"]
        if "text" in system:
            texts[sha] = system["text"]
        elif sha in texts:
            system["text"] = texts[sha]
        out["system"] = system
    frame = rec.get("frame")
    if isinstance(frame, dict) and isinstance(frame.get("sha"), str):
        frame = dict(frame)
        sha = frame["sha"]
        if "png" in frame:
            pngs[sha] = frame["png"]
        elif sha in pngs:
            frame["png"] = pngs[sha]
        out["frame"] = frame
    return out


def iter_records(dirs: list[Path], stems: set[str] | None = None) -> Iterator[dict]:
    """Turn records, oldest segment first, with repeated system text and frame png filled in.
    With stems, only those segments are read."""
    segments = _segments(dirs)
    for stem in sorted(segments):
        if stems is not None and stem not in stems:
            continue
        path = segments[stem]
        texts: dict = {}
        pngs: dict = {}
        for rec in _json_lines(path, path.name.endswith(".gz")):
            if _is_time(rec.get("t")):
                yield _fill(rec, texts, pngs)


def link(turns: list[Turn], records: Iterable[dict]) -> dict[int, dict]:
    """The first record of each turn: the record's time falls after that turn's start."""
    starts = [tu.t for tu in turns]
    linked: dict[int, dict] = {}
    for rec in records:
        i = bisect.bisect_right(starts, rec["t"]) - 1
        if i >= 0 and turns[i].n not in linked:
            linked[turns[i].n] = rec
    return linked


def parse_time(s: str) -> float:
    return datetime.fromisoformat(s).timestamp()


def fmt(t: float) -> str:
    return datetime.fromtimestamp(t).strftime("%Y-%m-%d %H:%M:%S")


def _hms(t: float) -> str:
    return datetime.fromtimestamp(t).strftime("%H:%M:%S.%f")[:-4]


def _fail(msg: str) -> int:
    print(msg, file=sys.stderr)
    return 1


def _summary(end: dict | None) -> str:
    if end is None:
        return "unfinished"
    if end["kind"] == "turn":
        thought = str(end.get("thought", "")).replace("\n", " ")[:100]
        return " ".join(map(str, end.get("buttons") or [])) + "  " + thought
    if end["kind"] == "turn_failed":
        return "failed: " + str(end.get("error", ""))[:100]
    return "discarded"


def _missing_reason(turn: Turn, stems: list[str]) -> str:
    if not stems:
        return "no record: no turn archive found"
    if _stem(turn.t) < min(stems):
        return "no record: pruned (older than the archive's oldest hour)"
    return "no record: the turn's call did not finish, or the archive was unavailable"


def _print_turn(tu: Turn) -> None:
    print(f"turn {tu.n} at {fmt(tu.t)}  model {tu.start.get('model')}  "
          f"escalated {'yes' if tu.start.get('escalated') else 'no'}")
    print("events:")
    for e in tu.events:
        fields = {k: v for k, v in e.items() if k not in ("t", "kind")}
        print(f"  {_hms(e['t'])} {e['kind']} {json.dumps(fields, ensure_ascii=False)}")


def _print_record(rec: dict, show_system: bool) -> None:
    system = rec.get("system") if isinstance(rec.get("system"), dict) else {}
    text = system.get("text")
    if isinstance(text, str):
        print(f"system prompt: sha {system.get('sha')}, {len(text)} characters")
        if show_system:
            print(text)
    else:
        print(f"system prompt: sha {system.get('sha')}, text not in archive")
    print("user prompt:")
    print(rec.get("user"))
    print("answer:")
    answer = rec.get("answer")
    print("none" if answer is None else json.dumps(answer, indent=2, ensure_ascii=False))
    if rec.get("error") is not None:
        print(f"error: {rec['error']}")
    frame = rec.get("frame")
    if isinstance(frame, dict):
        print(f"frame: {frame.get('w')}x{frame.get('h')} sha {frame.get('sha')}")
    else:
        print("frame: none")


def main(argv: list[str] | None = None) -> int:
    p = argparse.ArgumentParser(description="Look back at what pimlo saw, thought and did.")
    p.add_argument("run_dir", type=Path)
    p.add_argument("--history-dir", type=Path,
                   help="turn archive root (default: PIMLO_HISTORY_DIR)")
    which = p.add_mutually_exclusive_group(required=True)
    which.add_argument("--turn", type=int, metavar="N")
    which.add_argument("--at", metavar="TIME", help="the last turn that started at or before TIME")
    which.add_argument("--list", action="store_true", help="one line per turn")
    p.add_argument("--from", dest="start", metavar="TIME", help="with --list")
    p.add_argument("--to", dest="end", metavar="TIME", help="with --list")
    p.add_argument("--png", type=Path, metavar="PATH", help="write the turn's frame as PNG")
    p.add_argument("--system", action="store_true", help="print the system prompt text")
    a = p.parse_args(argv)

    try:
        lo = parse_time(a.start) if a.start else -math.inf
        hi = parse_time(a.end) if a.end else math.inf
        at = parse_time(a.at) if a.at else None
    except ValueError as e:
        return _fail(f"bad time: {e}")
    if not a.run_dir.is_dir():
        return _fail(f"not a directory: {a.run_dir}")

    root = a.history_dir if a.history_dir is not None else load_settings().history_dir
    dirs = history_dirs(a.run_dir, root)
    # Turns stream in: one is yielded when the next one starts, so the run is never held whole.
    turns = iter_turns(iter_events(a.run_dir, dirs))

    if a.list:
        for tu in turns:
            if tu.t > hi:
                break
            if lo <= tu.t:
                print(f"{tu.n:>6}  {fmt(tu.t)}  {_summary(tu.end)}")
        return 0

    # target: the turn asked for; next_t: the start of the turn after it (None if none).
    target: Turn | None = None
    next_t: float | None = None
    seen = 0
    for tu in turns:
        seen += 1
        if a.turn is not None:
            if target is not None:
                next_t = tu.t
                break
            if tu.n == a.turn:
                target = tu
        elif tu.t > at:
            next_t = tu.t
            break
        else:
            target = tu
    if target is None:
        if a.turn is not None:
            return _fail(f"no turn {a.turn} (the run has {seen} turns)")
        return _fail(f"no turn started at or before {a.at}")

    _print_turn(target)
    # A turn's record is written within seconds of its start, so its hour or the next one holds it.
    stems = {_stem(target.t), _stem(target.t + 3600)}
    rec = next((r for r in iter_records(dirs, stems) if r["t"] >= target.t
                and (next_t is None or r["t"] < next_t)), None)
    tu = target
    if rec is None:
        print(_missing_reason(tu, sorted(_segments(dirs))))
    else:
        _print_record(rec, a.system)

    if a.png is not None:
        frame = rec.get("frame") if rec is not None else None
        png = frame.get("png") if isinstance(frame, dict) else None
        if not isinstance(png, str):
            return _fail(f"no frame for turn {tu.n}")
        try:
            data = base64.b64decode(png)
        except ValueError:
            return _fail(f"turn {tu.n}: frame data is not valid base64")
        a.png.write_bytes(data)
        print(f"frame written to {a.png}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
