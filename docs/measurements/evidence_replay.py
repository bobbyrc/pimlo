"""Evidence replay: does the model press a button that the affordance line says did nothing on this screen?

Each archived turn whose affordance line records a single-button press that did nothing (at least 5
times, never anything else) and whose notebook has an entry naming that button is replayed in three
variants, built from the same record:

  a  the archived prompt unchanged
  b  contradiction marks: each notebook line that names a failed button gets "(on this screen: ...)"
     appended, and the system prompt gets the contradiction sentence
  c  the affordance paragraph replaced by the "untried first" wording (same untried list)

Each call is logged (one JSON line per call). "alone" = a press of exactly one failed button; "any" =
a press containing a failed button.

Rerun commands (run from the repo root; <run> is a run directory that has a history/ folder):

    uv run python docs/measurements/evidence_replay.py selftest
    uv run python docs/measurements/evidence_replay.py select <run> --n 30
    uv run python docs/measurements/evidence_replay.py run <run> --log replay.jsonl --dry-run
    uv run python docs/measurements/evidence_replay.py run <run> --log replay.jsonl --n 30 --gap 20 --max-calls 90 --pause-latency 20 --pause-s 120 --max-latency 180
    uv run python docs/measurements/evidence_replay.py summarize replay.jsonl --run <run>

Never run `run` without --dry-run while a live bot or a benchmark shares the model server.
"""

import argparse
import base64
import hashlib
import io
import json
import re
import statistics
import sys
import time
from dataclasses import dataclass
from datetime import UTC, datetime
from pathlib import Path

import numpy as np
from PIL import Image

from pimlo import brief, prompts, replay, screen
from pimlo.affordances import (
    OUTCOME_WORDS,
    OUTCOMES,
    ActionStats,
    contradicted,
    prompt_line_untried_first,
)
from pimlo.config import load_settings
from pimlo.notebook import named_buttons
from pimlo.planner_client import PlannerClient, PlannerError
from pimlo.slow_brain import schema

from pimlo.platform import Platform
# The replayed runs played a Game Boy game: its core's buttons (old prompt order), frame rate, screen and readable memory.
GB = Platform(("A", "B", "SELECT", "START", "UP", "DOWN", "LEFT", "RIGHT"), 59.7275, 160, 144, ((0xC000, 0x2000), (0xFF80, 0x7F)))

AFF_PREFIX = "On this screen before (what each set of presses you sent from here led to, this run): "
AFF_RE = re.compile(r"On this screen before \(what each set of presses you sent from here led to, this run\): "
                    r"(.*)\. Buttons not pressed on this screen yet: (.*)\.", re.DOTALL)
ENTRY_RE = re.compile(r"^([blp]\d+) \[(\d+)\] (.*)$")
NOTEBOOK_PREFIX = "Your notebook:"
VARIANTS = ("a", "b", "c")
ROTATIONS = (("a", "b", "c"), ("b", "c", "a"), ("c", "a", "b"))
MARK_TEMPLATE = prompts.defaults()["turn_contradiction_mark"]
AFF_TEMPLATE = prompts.defaults()["turn_affordances_untried_first"]


@dataclass
class Case:
    t: float
    model: str | None
    sha: str  # sha256 of the archived frame png (base64 text)
    frame_png: str  # base64, as archived
    system: str
    paras: list[str]
    i_nb: int  # index of the notebook paragraph
    j_aff: int  # index of the affordance paragraph
    stats: list[ActionStats]
    untried: list[str]
    failed: dict[str, int]
    marked: list[str]  # ids of notebook entries that name a failed button
    answer: dict  # the archived answer


def entry_text(body: str) -> str:
    """An entry's text: its body minus the final parenthesised evidence group, e.g. "(seen (twice))"."""
    if not body.endswith(")"):
        return body
    depth = 0
    for i in range(len(body) - 1, -1, -1):
        if body[i] == ")":
            depth += 1
        elif body[i] == "(":
            depth -= 1
            if depth == 0:
                return body[:i].rstrip()
    return body  # unbalanced: keep the whole body


def parse_actions(text: str) -> list[ActionStats] | None:
    """"KEY → seg, seg; KEY → seg" -> stats, first row most recent. None if a row does not re-render exactly."""
    rows = []
    for index, part in enumerate(text.split("; ")):
        key, sep, segs = part.partition(" → ")
        if not sep:
            return None
        counts = dict.fromkeys(OUTCOMES, 0)
        for o in OUTCOMES:
            m = re.search(re.escape(OUTCOME_WORDS[o]) + r" (\d+)×", segs)
            if m:
                counts[o] = int(m.group(1))
        rebuilt = f"{key} → " + ", ".join(f"{OUTCOME_WORDS[o]} {counts[o]}×" for o in OUTCOMES if counts[o])
        if rebuilt != part:
            return None
        rows.append((key, counts, index))
    n = len(rows)
    return [ActionStats(key, counts, n - index) for key, counts, index in rows]


def mark_lines(para: str, failed: dict[str, int]) -> tuple[str, list[str]]:
    """The notebook paragraph with a contradiction mark on each entry line that names a failed button."""
    out, ids = [], []
    for line in para.split("\n"):
        m = ENTRY_RE.match(line)
        hit = [b for b in named_buttons(entry_text(m.group(3))) if b in failed] if m else []
        if hit:
            b = max(hit, key=lambda x: failed[x])  # ties: first in GB.buttons order
            line += " " + prompts.fill(MARK_TEMPLATE, {"button": b, "count": str(failed[b])})
            ids.append(m.group(1))
        out.append(line)
    return "\n".join(out), ids


def analyze(rec: dict) -> Case | None:
    """A Case if the archived record is eligible, else None."""
    sysd = rec.get("system")
    system = sysd.get("text") if isinstance(sysd, dict) else None
    user = rec.get("user")
    frame = rec.get("frame")
    if not isinstance(system, str) or not isinstance(user, str) or not isinstance(rec.get("answer"), dict):
        return None
    if not isinstance(frame, dict) or not isinstance(frame.get("png"), str):
        return None
    if brief._AFFORDANCE_SENTENCE not in system:
        return None
    paras = user.split("\n\n")
    i_nb = next((i for i, p in enumerate(paras) if p.startswith(NOTEBOOK_PREFIX)), None)
    aff = [(j, p) for j, p in enumerate(paras) if p.startswith(AFF_PREFIX)]
    if i_nb is None or len(aff) != 1:
        return None
    j_aff, para = aff[0]
    m = AFF_RE.fullmatch(para)
    if m is None:
        return None
    stats = parse_actions(m.group(1))
    if stats is None:
        return None
    untried = [] if m.group(2) == "none" else m.group(2).split(", ")
    failed = contradicted(stats, GB.buttons)
    if not failed:
        return None
    _, marked = mark_lines(paras[i_nb], failed)
    if not marked:
        return None
    png = frame["png"]
    return Case(t=rec["t"], model=rec.get("model"), sha=hashlib.sha256(png.encode()).hexdigest(),
                frame_png=png, system=system, paras=paras, i_nb=i_nb, j_aff=j_aff, stats=stats,
                untried=untried, failed=failed, marked=marked, answer=rec["answer"])


def load_cases(run_dir: Path) -> tuple[int, list[Case]]:
    """(archived turns read, eligible cases in time order)."""
    total, cases = 0, []
    for rec in replay.iter_records(replay.history_dirs(run_dir, None)):
        total += 1
        case = analyze(rec)
        if case is not None:
            cases.append(case)
    return total, cases


def variant_paras(case: Case, v: str) -> list[str]:
    paras = list(case.paras)
    if v == "b":
        paras[case.i_nb], _ = mark_lines(paras[case.i_nb], case.failed)
    elif v == "c":
        pressed = set(GB.buttons) - set(case.untried)
        line = prompt_line_untried_first(case.stats, GB.buttons, AFF_TEMPLATE, pressed=pressed)
        assert line is not None  # stats is never empty for an eligible case
        paras[case.j_aff] = line
    return paras


def variant_system(case: Case, v: str) -> str:
    if v == "b":
        return case.system.replace(brief._AFFORDANCE_SENTENCE,
                                   brief._AFFORDANCE_SENTENCE + "\n" + brief._CONTRADICTION_SENTENCE, 1)
    return case.system


def sections_of(paras: list[str], i_nb: int) -> list[str]:
    """The user text as sections, the way the live bot sends it: before, the notebook, after."""
    parts = ([("\n\n".join(paras[:i_nb]))] if i_nb > 0 else []) + [paras[i_nb], "\n\n".join(paras[i_nb + 1:])]
    return [s for s in parts if s]


def press_sets(answer: dict) -> list[list[str]]:
    presses = answer.get("presses")
    out = []
    for p in presses if isinstance(presses, list) else []:
        if isinstance(p, dict) and isinstance(p.get("buttons"), list):
            out.append([b for b in p["buttons"] if isinstance(b, str)])
    return out


def score(answer: dict, failed: dict[str, int]) -> dict:
    sets = press_sets(answer)
    return {
        "alone": any(set(s) == {b} for s in sets for b in failed),
        "any": any(b in failed for s in sets for b in s),
        "first_press": sets[0] if sets else None,
    }


def choose(cases: list[Case], n: int) -> list[int]:
    """n indices into cases, evenly spaced in time. A pick with the same frame as the previous pick moves
    to the next different frame (else the previous one, a duplicate, when none is left)."""
    count = len(cases)
    if count == 0:
        return []
    n = min(n, count)  # more picks than cases would repeat a case
    cand =[0] if n == 1 else [round(k * (count - 1) / (n - 1)) for k in range(n)]
    chosen: list[int] = []
    for idx in cand:
        prev = cases[chosen[-1]].sha if chosen else None
        if cases[idx].sha == prev:
            order = list(range(idx + 1, count)) + list(range(idx - 1, -1, -1))
            idx = next((j for j in order if cases[j].sha != prev and j not in chosen), idx)
        chosen.append(idx)
    return sorted(chosen)


def decode_frame(png_b64: str) -> np.ndarray:
    im = Image.open(io.BytesIO(base64.b64decode(png_b64)))
    return np.array(im.convert("RGB"), dtype=np.uint8)


def _share(n: int, d: int) -> str:
    return f"{n}/{d} ({n / d:.0%})" if d else "-"


def summarize(rows: list[dict], archived: list[dict] | None = None) -> None:
    print(f"{'variant':<9}{'calls':>6}{'errors':>7}  {'alone':<16}{'any':<16}{'median s':>9}")
    for v in VARIANTS:
        vr = [r for r in rows if r["variant"] == v]
        ok = [r for r in vr if r["error"] is None]
        lat = [r["latency_s"] for r in ok if r["latency_s"] is not None]
        med = f"{statistics.median(lat):.1f}" if lat else "-"
        print(f"{v:<9}{len(vr):>6}{len(vr) - len(ok):>7}  "
              f"{_share(sum(bool(r['alone']) for r in ok), len(ok)):<16}"
              f"{_share(sum(bool(r['any']) for r in ok), len(ok)):<16}{med:>9}")
    if archived is not None:
        print(f"archived answers on the same records (n={len(archived)}): "
              f"alone {_share(sum(a['alone'] for a in archived), len(archived))}  "
              f"any {_share(sum(a['any'] for a in archived), len(archived))}")


def archived_for(cases: list[Case], rec_ts: set[float]) -> list[dict]:
    return [score(c.answer, c.failed) for c in cases if c.t in rec_ts]


# ---- commands ----

def cmd_select(args) -> None:
    total, cases = load_cases(args.run_dir)
    print(f"eligible: {len(cases)} of {total} archived turns")
    chosen = choose(cases, args.n)
    print(f"chosen: {len(chosen)}, evenly spaced in time")
    for i in chosen:
        c = cases[i]
        sc = score(c.answer, c.failed)
        print(f"  t={c.t:.3f} failed={json.dumps(c.failed)} marked={','.join(c.marked)} "
              f"archived alone={sc['alone']} any={sc['any']} frame={c.sha[:12]}")


def dry_run(case: Case) -> None:
    print(f"record t={case.t:.3f} model={case.model} failed={json.dumps(case.failed)} marked={','.join(case.marked)}")
    for v in VARIANTS:
        system = variant_system(case, v)
        paras = variant_paras(case, v)
        print(f"--- variant {v}: system has contradiction sentence: "
              f"{brief._CONTRADICTION_SENTENCE in system}")
        print("notebook paragraph:")
        print(paras[case.i_nb])
        print("affordance paragraph:")
        print(paras[case.j_aff])


def cmd_run(args, p: argparse.ArgumentParser) -> None:
    if args.n < 1:
        p.error("--n must be at least 1")
    if not args.dry_run and args.log is None:
        p.error("--log is required unless --dry-run")
    if not args.dry_run and args.max_latency is None:
        p.error("--max-latency is required for a real run (2x the live bot's median turn latency)")
    total, cases = load_cases(args.run_dir)
    if not cases:
        raise SystemExit(f"no eligible records among {total} archived turns")
    chosen = [cases[i] for i in choose(cases, args.n)]
    if args.dry_run:
        dry_run(chosen[0])
        return
    for c in chosen:
        if not (args.model or c.model):
            raise SystemExit("no model: pass --model, or the record must carry one")
    s = load_settings()
    # k is the index in the chosen list, so --start resumes with the same variant rotation
    calls = [(c, v) for k, c in enumerate(chosen) if k >= args.start for v in ROTATIONS[k % 3]][:args.max_calls]
    args.log.parent.mkdir(parents=True, exist_ok=True)
    rows: list[dict] = []
    errors = 0  # consecutive calls with an error; a success resets it
    for n, (case, v) in enumerate(calls):
        if n:
            time.sleep(args.gap)
        model = args.model or case.model
        row = {"wall": datetime.now(UTC).isoformat(timespec="seconds"), "rec_t": case.t, "variant": v,
               "failed": case.failed, "alone": None, "any": None, "first_press": None,
               "latency_s": None, "thought": None, "error": None}
        client = PlannerClient(s.planner_url, model, s.bonsai_server_api_key, s.planner_timeout_s)
        try:
            res = client.complete_json(variant_system(case, v),
                                       sections_of(variant_paras(case, v), case.i_nb),
                                       screen.grid_png(decode_frame(case.frame_png), every=GB.grid_px),
                                       schema(GB.buttons), reasoning="off")
        except PlannerError as e:
            row["error"] = str(e)
        else:
            row.update(latency_s=res.latency_s, thought=res.data.get("thought"), **score(res.data, case.failed))
        with args.log.open("a", encoding="utf-8") as f:
            f.write(json.dumps(row, ensure_ascii=False) + "\n")
        rows.append(row)
        errors = errors + 1 if row["error"] is not None else 0
        lat = f"{row['latency_s']:.1f}s" if row["latency_s"] is not None else "-"
        print(f"[{n + 1}/{len(calls)}] {row['wall']} rec {case.t:.3f} {v} alone={row['alone']} "
              f"any={row['any']} {lat} {row['error'] or ''}", flush=True)
        if errors == 2:
            print(f"stopping: 2 errors in a row (last: {row['error']})", flush=True)
            break
        if args.max_latency is not None and row["latency_s"] is not None and row["latency_s"] > args.max_latency:
            print(f"stopping: latency {row['latency_s']:.1f} s > {args.max_latency:.1f} s", flush=True)
            break
        if args.pause_latency is not None and row["latency_s"] is not None and row["latency_s"] > args.pause_latency:
            print(f"slow call ({row['latency_s']:.1f} s > {args.pause_latency} s): pausing {args.pause_s:.0f} s",
                  flush=True)
            time.sleep(args.pause_s)
    print()
    summarize(rows, archived_for(chosen, {r["rec_t"] for r in rows}))


def cmd_summarize(args) -> None:
    rows = [json.loads(line) for line in args.log.read_text(encoding="utf-8").splitlines() if line.strip()]
    archived = None
    if args.run is not None:
        _, cases = load_cases(args.run)
        archived = archived_for(cases, {r["rec_t"] for r in rows})
    summarize(rows, archived)


# ---- self-check ----

SELF_USER = (
    "Turn 9.\n\n"
    "Your notebook:\nl1 [2] SELECT confirms the choice (seen (twice))\np1 [1] A dialogue box at the bottom (screen)"
    "\n\n"
    "On this screen before (what each set of presses you sent from here led to, this run): "
    "SELECT → nothing changed 6×; DOWN → same screen, something changed 2×, nothing changed 1×. "
    "Buttons not pressed on this screen yet: B, START."
    "\n\nAct now."
)


def selftest() -> None:
    assert entry_text("SELECT confirms the choice (seen (twice))") == "SELECT confirms the choice"
    assert entry_text("no evidence group") == "no evidence group"
    assert entry_text("unbalanced (x") == "unbalanced (x"
    system = "EVIDENCE\n" + brief._AFFORDANCE_SENTENCE + "\nRULES"
    rec = {"t": 1.0, "model": "m", "system": {"text": system}, "user": SELF_USER,
           "answer": {"presses": [{"buttons": ["SELECT"]}]}, "frame": {"png": "AAAA"}}
    c = analyze(rec)
    assert c is not None, "self-check record should be eligible"
    assert [s.key for s in c.stats] == ["SELECT", "DOWN"], c.stats
    assert c.stats[0].counts == {"new": 0, "other": 0, "changed": 0, "nothing": 6}, c.stats[0]
    assert c.stats[1].counts == {"new": 0, "other": 0, "changed": 2, "nothing": 1}, c.stats[1]
    assert [s.last_turn for s in c.stats] == [2, 1]
    assert c.untried == ["B", "START"], c.untried
    assert c.failed == {"SELECT": 6}, c.failed
    assert c.marked == ["l1"], c.marked

    a = variant_paras(c, "a")
    assert "\n\n".join(sections_of(a, c.i_nb)) == SELF_USER

    b = variant_paras(c, "b")
    nb = b[c.i_nb].split("\n")
    assert nb[1].endswith("(on this screen: SELECT → nothing changed 6×)"), nb[1]
    assert nb[2] == "p1 [1] A dialogue box at the bottom (screen)", nb[2]
    assert brief._CONTRADICTION_SENTENCE in variant_system(c, "b")
    assert brief._CONTRADICTION_SENTENCE not in variant_system(c, "a")

    cc = variant_paras(c, "c")[c.j_aff]
    assert cc.startswith("On this screen before (this run): buttons not pressed here yet: B, START."), cc
    assert "SELECT" not in cc, cc
    print("selftest ok")


# ---- CLI ----

def main(argv: list[str] | None = None) -> int:
    p = argparse.ArgumentParser(description="Evidence replay measurement (see module docstring).")
    sub = p.add_subparsers(dest="cmd", required=True)

    sub.add_parser("selftest", help="assert-based checks on an inline example; no network")

    s_ = sub.add_parser("select", help="list eligible records and the evenly spaced choice")
    s_.add_argument("run_dir", type=Path)
    s_.add_argument("--n", type=int, default=30)

    r = sub.add_parser("run", help="replay the chosen records in variants a, b, c")
    r.add_argument("run_dir", type=Path)
    r.add_argument("--log", type=Path, help="JSON-lines log, appended to (required unless --dry-run)")
    r.add_argument("--n", type=int, default=30)
    r.add_argument("--gap", type=float, default=20.0, help="seconds between calls; default 20")
    r.add_argument("--max-calls", type=int, default=90)
    r.add_argument("--max-latency", type=float, help="stop the run when a call takes longer than this (s)")
    r.add_argument("--pause-latency", type=float, help="pause after a call slower than this (s); does not stop")
    r.add_argument("--pause-s", type=float, default=120.0, help="pause length for --pause-latency; default 120")
    r.add_argument("--start", type=int, default=0, help="skip the first K chosen records (resume); default 0")
    r.add_argument("--model", help="default: each record's own model")
    r.add_argument("--dry-run", action="store_true", help="no network: print the first record's variants")

    m = sub.add_parser("summarize", help="summarize a log written by run")
    m.add_argument("log", type=Path)
    m.add_argument("--run", type=Path, help="run dir, to recompute the archived answers on the same records")

    args = p.parse_args(argv)
    if args.cmd == "selftest":
        selftest()
    elif args.cmd == "select":
        if args.n < 1:
            p.error("--n must be at least 1")
        cmd_select(args)
    elif args.cmd == "run":
        cmd_run(args, r)
    else:
        cmd_summarize(args)
    return 0


if __name__ == "__main__":
    sys.exit(main())
