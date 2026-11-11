"""Focus-shift measurements on one run: goal segments, new-screen choices, and a rules-reminder replay.

Subcommands (run from the repo root; the run and events paths are yours):

  goals EVENTS [--topic 0.45] [--k 3]
      Groups consecutive turns into goal segments (a goal at or above the topic cosine joins the
      segment), then sweeps the stuck-trip threshold K over segments. "total" counts every stuck
      trip in a segment; "since_new" restarts the count at each turn that saw a new screen. Only
      turns after the first turn_start that carries screen_new count.
  choices EVENTS
      Share of turns on a new screen, the choice-like thoughts and how many were on a new screen,
      and the thoughts that mention a name, with time (UTC), new or seenN, buttons and thought.
  replay RUN_DIR --t T [--model ternary-bonsai-2-9b] [--n 10] [--gap 20] [--log PATH] [--dry-run]
      Replays one recorded turn prompt N times without (A) and N times with (B) a one-line rules
      reminder, and logs what the model pressed (one JSON line per call, appended to --log).
      --dry-run loads the record from the history archive and prints both prompts; no network.
      Never writes into RUN_DIR.

Rerun commands for this stream's data. <apple run> is the copied events.jsonl of the apple live run
first-run-20261109-070832; <bench run> is the night-bench CONTROL run first-run-20261110-003012:

    uv run python docs/measurements/focus_shift.py goals <apple run>/events.jsonl
    uv run python docs/measurements/focus_shift.py goals <bench run>/events.jsonl
    uv run python docs/measurements/focus_shift.py choices <bench run>/events.jsonl
    uv run python docs/measurements/focus_shift.py replay <bench run> --t 1794288892.750716 --n 10 --gap 20 --log replay.jsonl
"""

import argparse
import base64
import io
import json
import re
import sys
import time
from datetime import datetime
from pathlib import Path

import numpy as np
from PIL import Image

from pimlo import brief, prompts, replay, screen
from pimlo.config import load_settings
from pimlo.notebook import TOPIC, _topic_similarity
from pimlo.planner_client import PlannerClient, PlannerError
from pimlo.slow_brain import schema

from pimlo.platform import Platform
# The replayed runs played a Game Boy game: its core's buttons (old prompt order), frame rate, screen and readable memory.
GB = Platform(("A", "B", "SELECT", "START", "UP", "DOWN", "LEFT", "RIGHT"), 59.7275, 160, 144, ((0xC000, 0x2000), (0xFF80, 0x7F)))

# A copy of the old-name map in pimlo.progress: runs written before the look -> turn rename.
OLD_KINDS = {"look_start": "turn_start", "look": "turn", "look_failed": "turn_failed",
             "look_discarded": "turn_discarded", "look_png_failed": "turn_png_failed"}
KS = (2, 3, 4, 5, 6, 8)
MODES = ("total", "since_new")
CHOICE = re.compile(r"\b(name|names|naming|yes/no|YES|NO\b|choose|choice|select (an|one|the) option"
                    r"|options|confirm|menu)\b", re.I)
NAME = re.compile(r"\bname", re.I)
DEFAULT_MODEL = "ternary-bonsai-2-9b"
ANCHOR = "This screen is new"  # the reminder goes in the paragraph after the one starting with this


def load_events(path: Path) -> list[dict]:
    events = [json.loads(line) for line in path.read_text(encoding="utf-8").splitlines() if line.strip()]
    for e in events:
        if isinstance(e.get("kind"), str):
            e["kind"] = OLD_KINDS.get(e["kind"], e["kind"])
    return events


# ---- goals ----

def turn_records(events: list[dict]) -> list[tuple]:
    """Per turn: (goal, new screens before it, stuck trips before it, t)."""
    recs = []
    pn = ps = 0
    started = False
    for e in events:
        k = e["kind"]
        if k == "turn_start" and "screen_new" in e:
            started = True
        if not started:
            continue
        if k == "turn_start":
            pn += bool(e.get("screen_new"))
        elif k == "stuck":
            ps += 1
        elif k == "turn":
            recs.append((e.get("goal") or "", pn, ps, e["t"]))
            pn = ps = 0
    return recs


def goal_segments(recs: list[tuple], topic: float) -> list[dict]:
    segs: list[dict] = []
    for g, n, s, t in recs:
        if segs and (g == segs[-1]["g"] or (g and segs[-1]["g"] and _topic_similarity(g, segs[-1]["g"]) >= topic)):
            seg = segs[-1]
            seg["texts"].add(g)
            seg["g"] = g
        else:
            seg = {"g": g, "texts": {g}, "r": []}
            segs.append(seg)
        seg["r"].append((n, s, t))
    return segs


def fire_index(r: list[tuple], k: int, mode: str):
    """Index of the turn where the stuck count reaches k within a segment, or None."""
    c = 0
    fired = None
    for i, (n, s, _t) in enumerate(r):
        if n and mode == "since_new":
            c = 0
        c += s
        if c >= k and fired is None:
            fired = i
    return fired


def cmd_goals(args) -> None:
    segs = goal_segments(turn_records(load_events(args.events)), args.topic)
    print(f"topic segments (cos>={args.topic}):", len(segs))
    for seg in sorted(segs, key=lambda x: -len(x["r"]))[:10]:
        r = seg["r"]
        print(f"{len(r):5d}t {(r[-1][2] - r[0][2]) / 60:6.1f}m new={sum(x[0] for x in r):3d} "
              f"stuck={sum(x[1] for x in r):3d} variants={len(seg['texts'])} | {seg['g'][:80]}")
    for K in KS:
        for mode in MODES:
            fires = wasted = prog_after = 0
            for seg in segs:
                if not seg["g"]:
                    continue
                f = fire_index(seg["r"], K, mode)
                if f is not None:
                    rest = seg["r"][f + 1:]
                    fires += 1
                    wasted += len(rest)
                    prog_after += sum(x[0] for x in rest)
            print(f"K={K} {mode:9s}: segments it fires in {fires}, turns left under the goal after "
                  f"firing {wasted}, new screens in those turns {prog_after}")
    print(f"--- fire turn index per segment, K={args.k}")
    for seg in segs:
        if not seg["g"]:
            continue
        out = [fire_index(seg["r"], args.k, mode) for mode in MODES]
        print(len(seg["r"]), sum(x[0] for x in seg["r"]), out, seg["g"][:60])


# ---- choices ----

def cmd_choices(args) -> None:
    events = load_events(args.events)
    last_start = None
    rows = []
    nstart = nnew = 0
    for e in events:
        if e["kind"] == "turn_start":
            last_start = e
            if "screen_new" in e:
                nstart += 1
                nnew += bool(e["screen_new"])
        elif e["kind"] == "turn" and last_start and "screen_new" in last_start:
            th = e.get("thought") or ""
            if CHOICE.search(th):
                rows.append((bool(last_start["screen_new"]), last_start.get("screen_seen"), e["t"],
                             ",".join(e.get("buttons", [])), th))
    print("turns with screen info", nstart, "new", nnew, f"{nnew / max(nstart, 1):.1%}")
    print("choice-like thoughts", len(rows), "on new screen", sum(r[0] for r in rows))
    for r in rows:
        if NAME.search(r[4]):
            print(time.strftime("%H:%M:%S", time.gmtime(r[2])), "new" if r[0] else f"seen{r[1]}",
                  r[3], "|", r[4][:150])


# ---- replay ----

def load_record(run_dir: Path, t: float) -> dict:
    dirs = replay.history_dirs(run_dir, None)
    stems = {replay._stem(t), replay._stem(t + 3600)}
    for rec in replay.iter_records(dirs, stems):
        if abs(rec["t"] - t) < 1e-3:
            if not isinstance(rec.get("system"), dict) or not isinstance(rec["system"].get("text"), str):
                raise SystemExit("record's system text is not in the archive segments read")
            return rec
    raise SystemExit(f"no record with t={t} under {dirs}")


def decode_frame(rec: dict) -> np.ndarray:
    frame = rec.get("frame")
    if not isinstance(frame, dict) or not isinstance(frame.get("png"), str):
        raise SystemExit("record has no frame png")
    im = Image.open(io.BytesIO(base64.b64decode(frame["png"])))
    return np.array(im.convert("RGB"), dtype=np.uint8)


def build_users(system: str, user: str) -> tuple[str, str, int, str]:
    """(user A, user B, index of the anchor paragraph, reminder text)."""
    paras = user.split("\n\n")
    idx = next((i for i, p in enumerate(paras) if p.startswith(ANCHOR)), None)
    if idx is None:
        raise SystemExit(f"no paragraph starts with {ANCHOR!r}")
    reminder = prompts.fill(prompts.defaults()["turn_rules_reminder"],
                            {"rules": brief.rules_section(system) or brief.RULES_FALLBACK})
    b_paras = paras[:idx + 1] + [reminder] + paras[idx + 1:]
    return user, "\n\n".join(b_paras), idx, reminder


def classify(presses) -> str:
    buttons: list[str] = []
    for p in presses or []:
        if isinstance(p, dict):
            buttons += [b for b in (p.get("buttons") or []) if isinstance(b, str)]
    for b in buttons:
        if b == "A":
            return "new_name"
        if b in ("UP", "DOWN"):
            return "preset"
    return "other"


def dry_run(args, rec: dict, user_a: str, user_b: str, idx: int, reminder: str, frame: np.ndarray) -> None:
    print(f"record t: {rec['t']}")
    print(f"model: {rec.get('model')}  (call model: {args.model})")
    print(f"user A length: {len(user_a)} characters")
    print(f"user B length: {len(user_b)} characters")
    print(f"anchor paragraph index: {idx}")
    print("inserted paragraph (B):")
    print(reminder)
    b_paras = user_b.split("\n\n")
    print("B context, two paragraphs before the anchor through two after the inserted one:")
    lo, hi = max(0, idx - 2), min(len(b_paras), idx + 4)
    for i in range(lo, hi):
        tag = "INSERTED" if i == idx + 1 else ("ANCHOR" if i == idx else "")
        print(f"--- B paragraph {i} {tag}")
        print(b_paras[i])
    print(f"frame shape: {frame.shape}")
    answer = rec.get("answer")
    presses = answer.get("presses") if isinstance(answer, dict) else None
    print(f"recorded presses: {json.dumps(presses, ensure_ascii=False)}")
    print(f"recorded answer classification: {classify(presses)}")


def run_calls(args, system: str, user_a: str, user_b: str, frame: np.ndarray) -> None:
    s = load_settings()
    client = PlannerClient(s.planner_url, args.model, s.bonsai_server_api_key, s.planner_timeout_s)
    png = screen.grid_png(frame, every=GB.grid_px)
    args.log.parent.mkdir(parents=True, exist_ok=True)
    total = 2 * args.n
    results = []
    for k in range(total):
        variant = "A" if k % 2 == 0 else "B"
        user = user_a if variant == "A" else user_b
        entry = {"wall": datetime.now().isoformat(timespec="seconds"), "variant": variant,
                 "latency_s": None, "classification": None, "thought": None,
                 "presses": None, "error": None}
        try:
            res = client.complete_json(system, user, png, schema(GB.buttons), reasoning="off")
            entry.update(latency_s=res.latency_s, thought=res.data.get("thought"),
                         presses=res.data.get("presses"),
                         classification=classify(res.data.get("presses")))
        except PlannerError as e:
            entry["error"] = str(e)
        with args.log.open("a", encoding="utf-8") as f:
            f.write(json.dumps(entry, ensure_ascii=False) + "\n")
        results.append(entry)
        print(f"[{k + 1}/{total}] {entry['wall']} {variant} "
              f"{entry['classification'] or 'ERROR'} {entry['error'] or ''}", flush=True)
        if k < total - 1:
            time.sleep(args.gap)

    print()
    print(f"{'variant':<8}{'new_name':>10}{'preset':>8}{'other':>8}{'errors':>8}{'pimlo':>8}")
    for v in ("A", "B"):
        rows = [r for r in results if r["variant"] == v]
        ok = [r for r in rows if r["error"] is None]
        cls = lambda c: sum(1 for r in ok if r["classification"] == c)  # noqa: E731
        pimlo = sum(1 for r in ok if isinstance(r["thought"], str) and "pimlo" in r["thought"].lower())
        errors = len(rows) - len(ok)
        print(f"{v:<8}{cls('new_name'):>10}{cls('preset'):>8}{cls('other'):>8}{errors:>8}{pimlo:>8}")
    walls = [r["wall"] for r in results]
    print(f"first call: {walls[0]}")
    print(f"last call: {walls[-1]}")


def cmd_replay(args, p: argparse.ArgumentParser) -> None:
    if args.n < 1:
        p.error("--n must be at least 1")
    if not args.dry_run and args.log is None:
        p.error("--log is required unless --dry-run")
    rec = load_record(args.run_dir, args.t)
    system = rec["system"]["text"]
    user = rec.get("user")
    if not isinstance(user, str):
        raise SystemExit("record has no user text")
    user_a, user_b, idx, reminder = build_users(system, user)
    frame = decode_frame(rec)
    if args.dry_run:
        dry_run(args, rec, user_a, user_b, idx, reminder, frame)
        return
    run_calls(args, system, user_a, user_b, frame)


def main(argv: list[str] | None = None) -> int:
    p = argparse.ArgumentParser(description="Focus-shift measurements on one run (see module docstring).")
    sub = p.add_subparsers(dest="cmd", required=True)

    g = sub.add_parser("goals", help="goal segments and the stuck-trip threshold sweep")
    g.add_argument("events", type=Path)
    g.add_argument("--topic", type=float, default=TOPIC, help=f"segment cosine; default {TOPIC}")
    g.add_argument("--k", type=int, default=3, help="stuck trips for the per-segment fire index; default 3")

    c = sub.add_parser("choices", help="choice-like thoughts on new vs seen screens")
    c.add_argument("events", type=Path)

    r = sub.add_parser("replay", help="replay one recorded turn prompt with and without a reminder")
    r.add_argument("run_dir", type=Path)
    r.add_argument("--t", type=float, required=True, help="record time (the turn's t)")
    r.add_argument("--model", default=DEFAULT_MODEL)
    r.add_argument("--n", type=int, default=10, help="pairs of calls (A then B); default 10")
    r.add_argument("--gap", type=float, default=20.0, help="seconds between calls; default 20")
    r.add_argument("--log", type=Path, help="JSON-lines log, appended to (required unless --dry-run)")
    r.add_argument("--dry-run", action="store_true", help="no network: load the record and print both prompts")

    args = p.parse_args(argv)
    if args.cmd == "goals":
        cmd_goals(args)
    elif args.cmd == "choices":
        cmd_choices(args)
    else:
        cmd_replay(args, r)
    return 0


if __name__ == "__main__":
    sys.exit(main())
