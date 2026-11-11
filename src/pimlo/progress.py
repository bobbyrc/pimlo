"""Generic progress collector: play time, turns, presses and (when the game supplies a probe)
game progress, written per run for the admin page, the overlay and the benchmark. Knows nothing
about any game: the game's probe module is named by its integration folder, read as data.
Three guards drop bad probe reads: an invalid result records nothing, a sudden burst of
first-time milestones is ignored until it repeats for SUSPECT_CONFIRM_PROBES probes in a row, and
a first-time milestone or area is recorded only after CONFIRM_PROBES valid probes in a row report
it, stamped with the first of them.
Only the probe's facts reach the model: the latest valid "facts" list, and the area id and x/y
("area", "xy") for the time-in-area line, read by the bot at each turn and shown per run setting
facts_<key> (owner ruling 2026-11-10)."""

import dataclasses
import importlib
import json
import os
import time
import traceback
from collections.abc import Callable, Iterable, Iterator, Mapping
from dataclasses import dataclass
from pathlib import Path


PROGRESS_FILE = "progress.json"
HISTORY_FILE = "progress.jsonl"
PROBE_DECL = "progress_probe.json"
VERSION = 2
PROBE_EVERY_FRAMES = 8
WRITE_EVERY_S = 10.0
SAMPLE_EVERY_S = 60.0
MAX_NEW_MILESTONES = 3  # more first-reached milestones than this in one probe is suspect
SUSPECT_CONFIRM_PROBES = 40  # a suspect burst is accepted after this many probes in a row (~5 s)
SUSPECT_KIND = "progress_suspect"
# a new milestone or area counts after this many valid probes in a row (at one probe per
# PROBE_EVERY_FRAMES the streak spans 16 frames, ~0.27 s); it is stamped with the first of them
CONFIRM_PROBES = 3
# Data names (progress format v2 and event kinds). Old names (look -> turn) are read-only
# compatibility for runs written before the rename.
F_TURNS = "turns"
F_TURN_FAILURES = "turn_failures"
EV_TURN_START, EV_TURN, EV_TURN_FAILED = "turn_start", "turn", "turn_failed"
OLD_KINDS = {"look_start": EV_TURN_START, "look": EV_TURN, "look_failed": EV_TURN_FAILED,
             "look_discarded": "turn_discarded", "look_png_failed": "turn_png_failed"}
V1_NAMES = {"looks": F_TURNS, "look_failures": F_TURN_FAILURES}


def event_kind(kind):
    """The current name of an event kind; runs written before the rename use the old names."""
    return OLD_KINDS.get(kind, kind) if isinstance(kind, str) else kind


def _renamed(d):
    """d with v1 key names replaced; a key whose new name is already present is dropped."""
    if not isinstance(d, dict):
        return d
    return {V1_NAMES.get(k, k): v for k, v in d.items()
            if not (k in V1_NAMES and V1_NAMES[k] in d)}


def upgrade_sample(line):
    """A progress.jsonl line under the v2 names (lines written before the rename say "looks")."""
    return _renamed(line)


def upgrade_progress(doc) -> dict | None:
    """progress.json in the v2 format: v2 as is, v1 renamed, anything else None. Never raises;
    malformed parts are copied unchanged for the caller to reject."""
    if not isinstance(doc, dict) or isinstance(doc.get("version"), bool):
        return None
    if doc.get("version") == VERSION:
        return doc
    if doc.get("version") != 1:
        return None
    out = {**doc, "version": VERSION, "totals": _renamed(doc.get("totals"))}
    for key in ("milestones", "areas"):
        items = doc.get(key)
        if isinstance(items, list):
            out[key] = [{**m, "reached": _renamed(m.get("reached"))} if isinstance(m, dict) else m
                        for m in items]
    return out


@dataclass(frozen=True)
class Probe:
    fn: Callable[[Mapping[int, int]], dict]
    catalog: list[dict]  # [{"id", "label", "kind"}], game order


@dataclass
class Counts:
    turns: int = 0
    turn_failures: int = 0
    escalations: int = 0
    presses: int = 0
    fast_presses: int = 0
    stuck: int = 0
    sessions: int = 0
    wall_s: float = 0.0


def read_events(run_dir: Path) -> Iterator[dict]:
    """Events oldest first: the rotated events.jsonl.1, then events.jsonl. Bad lines are skipped."""
    for name in ("events.jsonl.1", "events.jsonl"):
        try:
            f = open(Path(run_dir) / name, encoding="utf-8", errors="replace")
        except OSError:
            continue
        with f:
            for line in f:
                try:
                    e = json.loads(line)
                except ValueError:
                    continue
                if isinstance(e, dict):
                    yield e


def _num(x) -> float | None:
    return float(x) if isinstance(x, (int, float)) and not isinstance(x, bool) else None


def _session_wall(start: float | None, last: float | None) -> float:
    return max(0.0, last - start) if start is not None and last is not None else 0.0


def _apply(c: Counts, kind, fields: Mapping) -> None:
    """One event's effect on the counts; shared by the bootstrap count and the live collector."""
    kind = event_kind(kind)
    if kind == EV_TURN:
        c.turns += 1
        p = fields.get("presses")
        if isinstance(p, int) and not isinstance(p, bool):
            c.presses += p
    elif kind == "fast":
        c.presses += 1
        c.fast_presses += 1
    elif kind == EV_TURN_FAILED:
        c.turn_failures += 1
    elif kind == "escalate":
        c.escalations += 1
    elif kind == "stuck":
        c.stuck += 1
    elif kind == "start":
        c.sessions += 1


def count_events(events: Iterable[dict]) -> Counts:
    c = Counts()
    start = last = None  # t of the open session's "start", and the latest numeric t since then
    for e in events:
        kind, t = e.get("kind"), _num(e.get("t"))
        if kind == "start":
            c.wall_s += _session_wall(start, last)
            start, last = t, t
        elif start is not None and t is not None:
            last = t
        _apply(c, kind, e)
    c.wall_s += _session_wall(start, last)
    return c


def _broken(msg: str) -> Callable[[Mapping[int, int]], dict]:
    def probe(memory: Mapping[int, int]) -> dict:
        raise RuntimeError(msg)
    return probe


def load_probe(integration_dir: Path | None) -> Probe | None:
    """None when there is no declaration. A declaration that cannot be loaded gives a probe that
    fails on its first call, so the collector reports it and keeps the generic totals going."""
    if integration_dir is None:
        return None
    decl = Path(integration_dir) / PROBE_DECL
    if not decl.exists():
        return None
    try:
        mod = importlib.import_module(json.loads(decl.read_text(encoding="utf-8"))["module"])
        catalog = [{"id": e["id"], "label": str(e.get("label", e["id"])),
                    "kind": str(e.get("kind", "other"))}
                   for e in mod.CATALOG if isinstance(e, dict) and isinstance(e.get("id"), str)]
        return Probe(fn=mod.probe, catalog=catalog)
    except Exception as e:  # a broken integration must not stop the bot at startup
        msg = f"progress probe failed to load from {decl}: {type(e).__name__}: {e}"
        return Probe(fn=_broken(msg), catalog=[])


def _atomic_write(path: Path, text: str) -> None:
    tmp = path.with_name(path.name + ".tmp")
    tmp.write_text(text, encoding="utf-8")
    os.replace(tmp, path)


def _load_saved(run_dir: Path) -> tuple | None:
    """The state a previous process saved in progress.json, or None if there is none usable."""
    try:
        doc = upgrade_progress(json.loads((run_dir / PROGRESS_FILE).read_text(encoding="utf-8")))
        if doc is None:
            return None
        t = doc["totals"]
        counts = Counts(**{f.name: (float if f.name == "wall_s" else int)(t[f.name])
                           for f in dataclasses.fields(Counts)})
        return (
            counts,
            int(t["frames"]),
            bool(t["emulated_estimated"]),
            None if t["steps"] is None else int(t["steps"]),
            {str(k): int(v) for k, v in doc["phases"].items()},
            doc["state"],
            list(doc["display"]),
            {m["id"]: m["reached"] for m in doc["milestones"] if m["reached"] is not None},
            [{"id": a["id"], "label": a["label"], "reached": a["reached"]} for a in doc["areas"]],
        )
    except (OSError, ValueError, KeyError, TypeError):
        return None


class ProgressCollector:
    def __init__(self, run_dir: Path, probe: Probe | None,
                 on_error: Callable[[str], None] = lambda msg: None, clock=time.time, *,
                 fps: float):
        self.fps = fps  # the emulator's frame rate; set first, the frame estimates below use it
        self.run_dir = Path(run_dir)
        self.probe = probe
        self.catalog = list(probe.catalog) if probe is not None else []  # kept if the probe is disabled
        self.on_error = on_error
        self.clock = clock
        self.probe_error: str | None = None
        self.session_start: float | None = None
        self.frame_no = 0
        self.last_probe_frame = float("-inf")
        self.last_write = float("-inf")
        self.last_sample = float("-inf")
        self.prev_position = None
        self.prev_phase = None
        self.suspect_streak = 0
        self.pending: dict[str, tuple[int, dict]] = {}  # milestone id -> (probes in a row, reached record of the first)
        self.pending_area: tuple[dict, int] | None = None  # (area entry {"id","label","reached"}, probes in a row)
        self.facts: list[dict] = []  # the latest valid probe's "facts", for the turn prompt; [] while not valid
        self.spot: tuple[str, int, int] | None = None  # (area id, x, y) of the latest valid probe, for the dwell line
        self.failing = {"progress": False, "history": False}
        saved = _load_saved(self.run_dir)
        if saved is None:  # bootstrap from the event log (R4: emulated time estimated)
            self.counts = count_events(read_events(self.run_dir))
            self.base_frames = round(self.counts.wall_s * self.fps)
            self.emulated_estimated = self.counts.wall_s > 0
            self.steps, self.state, self.display = None, None, []
            self.phases, self.milestones, self.areas = {}, {}, []
        else:
            (self.counts, self.base_frames, self.emulated_estimated, self.steps, self.phases,
             self.state, self.display, self.milestones, self.areas) = saved

    # -- events and frames ----------------------------------------------------------------
    def on_event(self, kind: str, fields: dict) -> None:
        if kind == "start":
            if self.session_start is not None:
                self.counts.wall_s += self.clock() - self.session_start
            self.session_start = self.clock()
        _apply(self.counts, kind, fields)

    def observe(self, frame_no: int, memory: Mapping[int, int]) -> None:
        if self.session_start is None:
            self.session_start = self.clock()
        self.frame_no = frame_no
        milestone_new = False
        if self.probe is not None and frame_no - self.last_probe_frame >= PROBE_EVERY_FRAMES:
            self.last_probe_frame = frame_no
            try:
                milestone_new = self._apply_probe(self.probe.fn(memory))
            except Exception as e:  # the game's probe is a bug, not a reason to stop play
                self.probe_error = f"{type(e).__name__}: {e}"
                self.probe = None
                self.facts, self.spot = [], None
                self.on_error(traceback.format_exc())
        now = self.clock()
        if milestone_new or now - self.last_write >= WRITE_EVERY_S:
            self._write()
        if milestone_new or now - self.last_sample >= SAMPLE_EVERY_S:
            self._sample()

    def flush(self) -> None:
        self._write()
        self._sample()

    # -- internals ------------------------------------------------------------------------
    def _apply_probe(self, r: dict) -> bool:
        """Apply one probe result; returns True when a milestone was stamped for the first time."""
        if r.get("valid", True) is False:
            self.state = {}
            self.display = list(r.get("display", []))
            self.prev_position = None
            self.prev_phase = None
            self.suspect_streak = 0
            self.pending = {}
            self.pending_area = None
            self.facts, self.spot = [], None
            return False
        new_ids = list(dict.fromkeys(rid for rid in r.get("reached", [])
                                     if rid not in self.milestones))
        self.pending = {rid: (self.pending[rid][0] + 1, self.pending[rid][1]) if rid in self.pending
                        else (1, self._reached_now()) for rid in new_ids}
        if len(new_ids) > MAX_NEW_MILESTONES:
            self.suspect_streak += 1
            if self.suspect_streak == 1:
                self._sample(suspect=new_ids)
            if self.suspect_streak < SUSPECT_CONFIRM_PROBES:
                self.pending_area = None
                return False
        self.suspect_streak = 0
        self.facts = list(r.get("facts") or [])
        xy, area = r.get("xy"), r.get("area")
        self.spot = (str(area["id"]), int(xy[0]), int(xy[1])) if xy is not None and area is not None else None
        if self.steps is None:
            self.steps = 0
        self.state = r.get("state", {})
        self.display = list(r.get("display", []))
        if r.get("position") is not None:
            pos = list(r["position"])
            if self.prev_position is not None and pos != self.prev_position:
                self.steps += 1
            self.prev_position = pos
        area = r.get("area")
        if area is not None and not any(a["id"] == area["id"] for a in self.areas):
            if self.pending_area is not None and self.pending_area[0]["id"] == area["id"]:
                entry, count = self.pending_area[0], self.pending_area[1] + 1
            else:
                entry = {"id": area["id"], "label": area.get("label", area["id"]),
                         "reached": self._reached_now()}
                count = 1
            if count >= CONFIRM_PROBES:
                self.areas.append(entry)
                self.pending_area = None
            else:
                self.pending_area = (entry, count)
        else:
            self.pending_area = None
        if r.get("phase") is not None:
            phase = r["phase"]
            if self.prev_phase is not None and phase != self.prev_phase:
                self.phases[phase] = self.phases.get(phase, 0) + 1
            self.prev_phase = phase
        new = False
        for rid in new_ids:
            count, rec = self.pending[rid]
            if count >= CONFIRM_PROBES:
                self.milestones[rid] = rec
                del self.pending[rid]
                new = True
        return new

    def _totals(self) -> dict:
        now = self.clock()
        wall = self.counts.wall_s + (now - self.session_start if self.session_start is not None else 0.0)
        frames = self.base_frames + self.frame_no
        c = self.counts
        return {"wall_s": wall, "emulated_s": frames / self.fps,
                "emulated_estimated": self.emulated_estimated, "frames": frames,
                F_TURNS: c.turns, F_TURN_FAILURES: c.turn_failures, "escalations": c.escalations,
                "presses": c.presses, "fast_presses": c.fast_presses, "stuck": c.stuck,
                "sessions": c.sessions, "steps": self.steps}

    def _reached_now(self) -> dict:
        t = self._totals()
        return {"t": self.clock(), "wall_s": t["wall_s"], "emulated_s": t["emulated_s"],
                F_TURNS: t[F_TURNS], "presses": t["presses"]}

    def _milestones(self) -> list[dict]:
        out, seen = [], set()
        for entry in self.catalog:
            rid = entry["id"]
            out.append({"id": rid, "label": entry.get("label", rid), "kind": entry.get("kind", "other"),
                        "reached": self.milestones.get(rid)})
            seen.add(rid)
        for rid, rec in self.milestones.items():
            if rid not in seen:
                out.append({"id": rid, "label": rid, "kind": "other", "reached": rec})
        return out

    def _document(self) -> dict:
        return {"version": VERSION, "updated": self.clock(), "game_probe": self.probe is not None,
                "probe_error": self.probe_error, "totals": self._totals(),
                "phases": self.phases, "state": self.state or {}, "display": self.display,
                "milestones": self._milestones(), "areas": self.areas}

    def _sample_line(self) -> dict:
        t = self._totals()
        return {"t": self.clock(), "wall_s": t["wall_s"], "emulated_s": t["emulated_s"],
                F_TURNS: t[F_TURNS], "presses": t["presses"], "steps": self.steps,
                "milestones": len(self.milestones), "areas": len(self.areas), "state": self.state}

    def _write(self) -> None:
        self.last_write = self.clock()
        try:
            _atomic_write(self.run_dir / PROGRESS_FILE, json.dumps(self._document(), default=str))
        except OSError as e:
            self._failed("progress", e)
        else:
            self.failing["progress"] = False

    def _sample(self, suspect: list[str] | None = None) -> None:
        """Appends one line to progress.jsonl. Readers skip a partial last line. A suspect line is a
        normal sample plus kind and suspect keys, and does not move the sampling cadence."""
        if suspect is None:
            self.last_sample = self.clock()
        try:
            line = self._sample_line()
            if suspect is not None:
                line.update(kind=SUSPECT_KIND, suspect=list(suspect))
            with open(self.run_dir / HISTORY_FILE, "a", encoding="utf-8") as f:
                f.write(json.dumps(line, default=str) + "\n")
        except OSError as e:
            self._failed("history", e)
        else:
            self.failing["history"] = False

    def _failed(self, kind: str, e: OSError) -> None:
        if not self.failing[kind]:  # once per streak of failures, not once per cadence
            self.failing[kind] = True
            self.on_error(f"{kind} write failed: {type(e).__name__}: {e}")
