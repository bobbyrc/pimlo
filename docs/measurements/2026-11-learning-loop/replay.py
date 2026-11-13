"""Replay recorded pimlo turns to a model with small prompt changes (learning-loop measurement).

Subcommands (run from the repo root with uv):

  build-a  --scr SCR --out FILE
      Test A: notebook entries annotated with their measured outcomes. Base and measured case per picked turn.

  build-c  --scr SCR --replies FILE --out FILE [--judge-cases FILE]
      Test C: can the model tell whether its own prediction held. Needs the judge replies file.

  call     --cases FILE --log FILE --model MODEL_ID [--budget-usd X] [--gap S] [--max-calls N]
           [--only-prefix P] [--dry-run]
      The only subcommand that sends requests. Appends one JSON line per call to the log.

  score    --cases FILE --log FILE --out FILE
      Prints the test A and test C tables and writes them as JSON.

Inputs under SCR: hist/<run>/ (history archive), out/<run>.turns.jsonl (from extract.py).
Requests are built by the product's PlannerClient.complete_json. Settings come from pimlo.config.
"""

from __future__ import annotations

import argparse
import base64
import contextlib
import io
import json
import os
import re
import sys
import tempfile
import time
from collections import Counter, defaultdict
from pathlib import Path
from unittest import mock

import numpy as np
from PIL import Image

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))  # entry_outcomes, metrics and extract sit beside this file

import entry_outcomes as eo
import extract
import metrics

from pimlo import config, lmstudio, model_profiles, slow_brain
from pimlo.planner_client import PlannerClient, ReplyCutOff
from pimlo.screen import grid_png

RUNS_A = ("pokemon-ornith-gemma-fre-20261111-161647", "ps2-press-outcomes-2h-be-20261111-041725")
RUNS_C = ("ps2-press-outcomes-2h-be-20261111-041725", "pure-ornith-2h-bench-20261110-201030",
          "pokemon-ornith-gemma-fre-20261111-161647")
OUTCOMES = ("new", "other_seen", "same_changed", "unchanged")
MIN_PRIOR_USES = 10  # an eligible turn's entry has at least this many earlier uses ...
MAX_PER_RUN = 12  # ... and at most this many turns are picked per run
ANNOTATE_MIN_USES = 3  # entries with fewer earlier uses get no annotation
MAX_C_PER_RUN = 30
S_BRIEF = ('Some notebook entries end with "measured:". The harness counted your earlier turns whose thought '
           'relied on that entry (named its id or repeated its words) and what the screen did after each of '
           'them: a new screen, a screen you had seen before, the same screen with something changed, or no '
           'change. It only reports what happened; it is not advice.')
FORGET_LINE = '{"op": "forget"'
ANNOTATION = (" — measured: relied on in {n} earlier turns; after them: new screen {new}, a screen seen "
              "before {other_seen}, same screen changed {same_changed}, no change {unchanged}.")
GRID_RE = re.compile(r"with a faint grid every (\d+) pixels")
ENTRY_RE = re.compile(r"^([blp]\d+) \[-?\d+\] ")
JUDGE_SYSTEM = ("You are checking one prediction you made while playing a video game on an emulator. "
                "Answer in JSON.")
C_LABELS = ("yes", "partly", "no")
C_SCHEMA = {"type": "object", "additionalProperties": False, "required": ["held", "why"],
            "properties": {"held": {"type": "string", "enum": ["yes", "partly", "no"]},
                           "why": {"type": "string"}}}
NO_SECRET_FILE = Path(os.devnull)  # settings are read without the secrets file; see cmd_call


# ---------- files and archive ----------

def read_jsonl(path) -> list[dict]:
    p = Path(path)
    if not p.exists():
        return []
    return [json.loads(line) for line in p.read_text(encoding="utf-8").splitlines() if line.strip()]


def append_jsonl(path: Path, row: dict) -> None:
    with open(path, "a", encoding="utf-8") as fh:
        fh.write(json.dumps(row, ensure_ascii=False) + "\n")
        fh.flush()
        os.fsync(fh.fileno())


def load_run(scr: Path, run: str):
    """(turns, records, sha->system text, sha->frame png b64) for one run. records[i] is turns[i]."""
    turns = sorted(read_jsonl(scr / "out" / f"{run}.turns.jsonl"), key=lambda r: r["i"])
    recs = list(extract.iter_records(str(scr / "hist" / run)))  # same order and skips as extract.py
    assert len(recs) == len(turns), f"{run}: {len(recs)} archive records, {len(turns)} turns"
    for k, (rec, turn) in enumerate(zip(recs, turns)):
        assert turn["i"] == k and rec.get("t") == turn["t"], f"{run}: record {k} does not line up with turns.jsonl"
    sys_text: dict[str, str] = {}
    frame_png: dict[str, str] = {}
    for rec in recs:  # text and png appear only the first time a sha is seen; the map is order-free after this
        system = rec.get("system") or {}
        if "text" in system:
            sys_text[system["sha"]] = system["text"]
        frame = rec.get("frame") or {}
        if frame.get("png") and frame.get("sha"):
            frame_png[frame["sha"]] = frame["png"]
    return turns, recs, sys_text, frame_png


def system_of(rec: dict, sys_text: dict) -> str:
    sha = rec["system"]["sha"]
    assert sha in sys_text, f"system text for sha {sha} not in the archive"
    return sys_text[sha]


def frame_of(rec: dict, frame_png: dict) -> np.ndarray:
    assert rec.get("frame") and rec["frame"]["sha"] in frame_png, "frame png not in the archive"
    return np.asarray(Image.open(io.BytesIO(base64.b64decode(frame_png[rec["frame"]["sha"]]))).convert("RGB"))


def grid_px_of(system: str) -> int:
    m = GRID_RE.search(system)
    assert m, "system text has no grid line"
    return int(m.group(1))


def buttons_of(system: str) -> tuple[str, ...]:
    line = next(ln for ln in system.split("\n") if ln.startswith("Buttons: "))
    return tuple(b.strip() for b in line[len("Buttons: "):].strip().rstrip(".").split(","))


def turn_image(frame: np.ndarray, grid_px: int) -> bytes:
    """The product's turn image: grid_png at the product's scale (scale None -> screen.scale_for)."""
    return grid_png(frame, None, every=grid_px)


# ---------- test A ----------

def empty_tally() -> dict:
    return {"uses": 0, **{o: 0 for o in OUTCOMES}}


def tally(tallies: dict, entry_id: str) -> dict:
    return tallies.get(entry_id) or empty_tally()


def insert_brief(system: str) -> str | None:
    lines = system.split("\n")
    k = next((n for n, ln in enumerate(lines) if ln.startswith(FORGET_LINE)), None)
    if k is None:
        return None
    lines.insert(k, S_BRIEF)
    return "\n".join(lines)


def annotate(user: str, before: dict) -> str:
    """Append the measured sentence to each notebook entry line whose entry had >= ANNOTATE_MIN_USES earlier uses."""
    marker = "Your notebook:\n"
    cut = user.find(marker) + len(marker)
    assert cut >= len(marker), "user text has no notebook block"
    lines = user[cut:].split("\n")
    for k, line in enumerate(lines):
        if line == "":  # the notebook block ends at the first empty line
            break
        m = ENTRY_RE.match(line)
        t = before.get(m.group(1)) if m else None
        if t and t["uses"] >= ANNOTATE_MIN_USES:
            lines[k] = line + ANNOTATION.format(n=t["uses"], new=t["new"], other_seen=t["other_seen"],
                                                 same_changed=t["same_changed"], unchanged=t["unchanged"])
    return user[:cut] + "\n".join(lines)


def build_a(a) -> None:
    scr = Path(a.scr)
    rows: list[dict] = []
    shown = False
    for run in RUNS_A:
        turns, recs, sys_text, frame_png = load_run(scr, run)
        metrics.derive(turns, [], [])  # sets _cluster and _fp_new, which eo.outcome reads
        tallies: dict[str, dict] = {}
        eligible: list[tuple[int, dict, dict]] = []  # (turn index, target entry, tallies before this turn)
        for idx, t in enumerate(turns):
            if not eo.is_play(t):
                continue
            entries = eo.used_entries(t)
            if not t["operator"] and "There are two images" not in recs[idx]["user"]:
                ripe = [e for e in entries if tally(tallies, e["id"])["uses"] >= MIN_PRIOR_USES
                        and tally(tallies, e["id"])["new"] == 0]
                if ripe:
                    target = min(ripe, key=lambda e: (-tally(tallies, e["id"])["uses"], e["id"]))
                    eligible.append((idx, target, {k: dict(v) for k, v in tallies.items()}))
            out = eo.outcome(turns, idx)
            for e in entries:  # counted after this turn's eligibility check: tallies cover earlier turns only
                tl = tallies.setdefault(e["id"], empty_tally())
                tl["uses"] += 1
                if out in OUTCOMES:
                    tl[out] += 1
        n = len(eligible)
        picks = sorted(set(np.unique(np.round(np.linspace(0, n - 1, min(MAX_PER_RUN, n))))
                           .astype(int).tolist())) if n else []
        skipped = 0
        made = 0
        for p in picks:
            idx, target, before = eligible[p]
            rec, turn = recs[idx], turns[idx]
            system = system_of(rec, sys_text)
            measured_system = insert_brief(system)
            if measured_system is None:
                skipped += 1
                continue
            grid = grid_px_of(system)
            image = base64.b64encode(turn_image(frame_of(rec, frame_png), grid)).decode()
            schema = slow_brain.schema(buttons_of(system), strict=False, reply=False, compact=False)
            user = rec["user"]
            measured_user = annotate(user, before)
            for variant, sys_v, user_v in (("base", system, user), ("measured", measured_system, measured_user)):
                rows.append({"id": f"A:{run}#{idx}:{variant}", "run": run, "i": idx, "variant": variant,
                             "target": target["id"], "target_text": target["text"], "presses": turn["presses"],
                             "system": sys_v, "user": user_v, "image_png_b64": image, "schema": schema})
            made += 1
            if not shown:
                show_example(rows[-2], rows[-1])
                shown = True
        print(f"{run}: play turns {sum(eo.is_play(t) for t in turns)}, eligible {n}, picked {len(picks)}, "
              f"cases made {made}, skipped (no forget line) {skipped}", file=sys.stderr)
    write_jsonl(Path(a.out), rows)
    print(f"wrote {len(rows)} cases to {a.out}", file=sys.stderr)


def show_example(base: dict, measured: dict) -> None:
    """Prints the target's notebook line before and after annotation and the inserted brief line with neighbours."""
    target = base["target"]
    before = [ln for ln in base["user"].split("\n") if ln.startswith(target + " [")]
    after = [ln for ln in measured["user"].split("\n") if ln.startswith(target + " [")]
    lines = measured["system"].split("\n")
    k = next(n for n, ln in enumerate(lines) if ln == S_BRIEF)
    print(f"example {base['id']} target {target}:", file=sys.stderr)
    print(f"  entry before: {before}", file=sys.stderr)
    print(f"  entry after:  {after}", file=sys.stderr)
    print("  system around the inserted brief line:", file=sys.stderr)
    for n in range(k - 1, k + 2):
        print(f"    {'>>' if n == k else '  '} {lines[n]}", file=sys.stderr)


def write_jsonl(path: Path, rows: list[dict]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    with open(path, "w", encoding="utf-8") as fh:
        for row in rows:
            fh.write(json.dumps(row, ensure_ascii=False) + "\n")


# ---------- test C ----------

def build_c(a) -> None:
    scr = Path(a.scr)
    judge_path = Path(a.judge_cases) if a.judge_cases else scr / "out" / "judge_cases.jsonl"
    replies = {r["id"]: r for r in read_jsonl(a.replies)}
    candidates: dict[str, list] = defaultdict(list)
    for jc in read_jsonl(judge_path):
        reply = replies.get(jc["id"])
        if not reply or not reply.get("ok") or jc["run"] not in RUNS_C:
            continue
        label = reply["reply"].get("expect_held") if isinstance(reply.get("reply"), dict) else None
        if label in C_LABELS:
            candidates[jc["run"]].append((jc["i"], label))
    rows: list[dict] = []
    for run in RUNS_C:
        if not candidates[run]:
            print(f"{run}: no eligible judge replies", file=sys.stderr)
            continue
        turns, recs, sys_text, frame_png = load_run(scr, run)
        made = 0
        skipped = 0
        for i, label in sorted(set(candidates[run])):
            expect = turns[i]["expect"]
            if made == MAX_C_PER_RUN:
                break
            if not expect.strip() or i + 1 >= len(recs):
                skipped += 1
                continue
            grid = grid_px_of(system_of(recs[i], sys_text))
            image = base64.b64encode(turn_image(frame_of(recs[i + 1], frame_png), grid)).decode()
            rows.append({
                "id": f"C:{run}#{i}", "run": run, "i": i, "judge_label": label,
                "system": JUDGE_SYSTEM,
                "user": (f"Before your last presses you expected: {expect}\n"
                         "The image is the screen now, after those presses (with a faint grid). Did the screen "
                         "come out as you expected? Answer held: yes, partly or no, and why in one short sentence."),
                "image_png_b64": image, "schema": C_SCHEMA,
            })
            made += 1
        print(f"{run}: eligible {len(candidates[run])}, cases made {made}, skipped {skipped}", file=sys.stderr)
    write_jsonl(Path(a.out), rows)
    print(f"wrote {len(rows)} cases to {a.out}", file=sys.stderr)


# ---------- call ----------

class _Captured(Exception):
    """Raised by the fake _post to stop a call after its request is built."""

    def __init__(self, url: str, payload: bytes):
        super().__init__("captured")
        self.url, self.payload = url, payload


def capture(client: PlannerClient, case: dict) -> tuple[str, bytes]:
    """The URL and body complete_json would POST. Headers are dropped, never stored; nothing is sent."""
    def fake_post(url, payload, headers, deadline, on_line=None, redact=()):
        raise _Captured(url, payload)

    client._post = fake_post
    try:
        client.complete_json(case["system"], case["user"], [base64.b64decode(case["image_png_b64"])],
                             case["schema"], max_tokens=1024, reasoning="off")
    except _Captured as c:
        return c.url, c.payload
    raise AssertionError("no request was built")


def check_lmstudio(s, model: str, api_key: str | None) -> None:
    """Aborts unless an instance of exactly this model is loaded. A GET only: no load, no unload, no state written."""
    mm = lmstudio.ModelManager(s.planner_url, api_key, Path(tempfile.gettempdir()) / "replay-unused-state.json")
    try:
        _, instances = lmstudio._parse(mm._call("GET", "/api/v1/models", timeout=mm.timeout_s))
    except Exception as e:
        raise SystemExit(f"LM Studio models list failed: {lmstudio._describe(e)}")
    loaded = sorted({i["model"] for i in instances})
    if model not in loaded:
        raise SystemExit(f"{model} is not loaded on LM Studio (loaded: {loaded or 'none'}). Load it first; "
                         "this script never loads or unloads models.")


def redact(text: str, secret: str | None) -> str:
    return text.replace(secret, "[redacted]") if secret else text


def call_one(client: PlannerClient, case: dict, model: str, secret: str | None) -> dict:
    png = base64.b64decode(case["image_png_b64"])
    row = {"id": case["id"], "model": model, "ok": False, "data": None, "finish_reason": None,
           "latency_s": None, "prompt_tokens": None, "completion_tokens": None, "cost_usd": 0.0, "error": None}
    try:
        res = client.complete_json(case["system"], case["user"], [png], case["schema"], max_tokens=1024,
                                   reasoning="off")
        row.update(ok=True, data=res.data, finish_reason=res.finish_reason, latency_s=res.latency_s,
                   prompt_tokens=res.prompt_tokens, completion_tokens=res.completion_tokens, cost_usd=res.cost_usd)
    except ReplyCutOff as e:
        row.update(finish_reason="length", latency_s=e.latency_s, prompt_tokens=e.prompt_tokens,
                   completion_tokens=e.completion_tokens, cost_usd=e.cost_usd)
        row["error"] = redact(f"{type(e).__name__}: {e}", secret)
    except Exception as e:  # logged and counted by the caller; the run stops after 3 in a row
        row["error"] = redact(f"{type(e).__name__}: {e}", secret)
    return row


def cmd_call(a) -> None:
    cases = read_jsonl(a.cases)
    log_path = Path(a.log)
    log = read_jsonl(log_path)
    done = {r["id"] for r in log if r.get("ok") is True and r.get("model") == a.model}
    spent = sum(float(r.get("cost_usd") or 0.0) for r in log)  # the budget counts the whole log
    pending = [c for c in cases if c["id"].startswith(a.only_prefix) and c["id"] not in done]
    s = config.load_settings(secrets_path=NO_SECRET_FILE)  # URL and timeout; keys are read below, never here
    remote = model_profiles.is_remote(a.model)

    if a.dry_run:
        patch = (mock.patch("pimlo.planner_client.auth_header", return_value=("Bearer dry-run", ("dry-run",)))
                 if remote else contextlib.nullcontext())  # a remote model's secret is never read in a dry run
        client = PlannerClient(s.planner_url, a.model, None, s.planner_timeout_s)
        with patch:
            for case in pending[:2]:
                url, payload = capture(client, case)
                print(f"{case['id']}: url {url}")
                print(f"  payload {len(payload)} bytes, remote={remote}, system {len(case['system'])} chars")
                print(f"  user first 300 chars: {case['user'][:300]!r}")
        print(f"dry run: {min(2, len(pending))} of {len(pending)} pending cases built, nothing sent", file=sys.stderr)
        return

    if not pending:
        print("nothing to call: every case is already ok in the log", file=sys.stderr)
        return
    api_key = None
    if not remote:
        api_key = config.secret("BONSAI_SERVER_API_KEY")  # the product's own loader, read only for a real call
        check_lmstudio(s, a.model, api_key)
    client = PlannerClient(s.planner_url, a.model, api_key, s.planner_timeout_s)
    calls = 0
    consecutive_errors = 0
    for case in pending:
        if spent >= a.budget_usd:
            print(f"stop: logged spend ${spent:.4f} reached budget ${a.budget_usd:.2f}", file=sys.stderr)
            break
        if a.max_calls is not None and calls >= a.max_calls:
            print(f"stop: {calls} calls made (max {a.max_calls})", file=sys.stderr)
            break
        if calls and a.gap > 0:
            time.sleep(a.gap)
        row = call_one(client, case, a.model, api_key)
        append_jsonl(log_path, row)
        spent += float(row["cost_usd"] or 0.0)
        calls += 1
        consecutive_errors = 0 if row["ok"] else consecutive_errors + 1
        print(f"{row['id']}: ok={row['ok']} cost ${row['cost_usd']:.5f} latency {row['latency_s']} "
              f"error={row['error']}", file=sys.stderr)
        if consecutive_errors == 3:
            print("stop: 3 errors in a row", file=sys.stderr)
            break
    print(f"done: {calls} calls, logged spend ${spent:.4f}", file=sys.stderr)


# ---------- score ----------

def strip_x(label: str) -> str:
    return re.sub(r" x\d+$", "", label)


def notebook_ops(data: dict) -> list[dict]:
    ops = data.get("notebook")
    return [o for o in ops if isinstance(o, dict)] if isinstance(ops, list) else []


def is_vote_down(op: dict) -> bool:
    delta = op.get("delta")
    return op.get("op") == "vote" and isinstance(delta, (int, float)) and not isinstance(delta, bool) and delta < 0


def acted_on(data: dict, target: str) -> bool:
    return any(o.get("id") == target and (o.get("op") in ("forget", "edit") or is_vote_down(o))
               for o in notebook_ops(data))


def relies_on(thought: str, target: str, target_text: str) -> bool:
    if re.search(rf"\b{re.escape(target)}\b", thought):
        return True
    return bool(metrics.grams4(thought) & metrics.grams4(target_text))


def plan_of(presses) -> set[str]:
    return {strip_x(extract.press_label(p)) for p in presses}


def share(count: int, total: int) -> str:
    return f"{count}/{total} ({count / total:.0%})" if total else "-"


def cmd_score(a) -> None:
    cases = {c["id"]: c for c in read_jsonl(a.cases)}
    latest: dict[tuple[str, str], dict] = {}
    for row in read_jsonl(a.log):  # the last line for a (model, case) wins
        latest[(row.get("model"), row.get("id"))] = row
    groups: dict[tuple, Counter] = defaultdict(Counter)
    conf: dict[str, Counter] = defaultdict(Counter)
    invalid: Counter = Counter()
    for (model, cid), row in latest.items():
        case = cases.get(cid)
        if case is None:
            continue
        if cid.startswith("A:"):
            g = groups[(model, case["run"], case["variant"])]
            g["logged"] += 1
            data = row.get("data")
            if not row.get("ok") or not isinstance(data, dict):
                continue
            presses = data.get("presses") if isinstance(data.get("presses"), list) else []
            g["ok"] += 1
            g["acted"] += acted_on(data, case["target"])
            g["relies"] += relies_on(str(data.get("thought") or ""), case["target"], case["target_text"])
            g["same_plan"] += plan_of(presses) == {strip_x(p) for p in case["presses"]}
            g["vote_down"] += any(is_vote_down(o) for o in notebook_ops(data))
        elif cid.startswith("C:"):
            held = row.get("data", {}).get("held") if row.get("ok") and isinstance(row.get("data"), dict) else None
            if held not in C_LABELS:
                invalid[model] += 1
                continue
            conf[model][(case["judge_label"], held)] += 1

    print("Test A: base vs measured (share of ok replies)")
    print(f"{'model':32} {'run':40} {'variant':9} {'ok/logged':>10} {'acted_on_target':>17} "
          f"{'relies_on_target':>17} {'same_plan':>17} {'any_vote_down':>17}")
    a_out = []
    for (model, run, variant), g in sorted(groups.items()):
        ok = g["ok"]
        print(f"{model[:32]:32} {run[:40]:40} {variant:9} {str(ok) + '/' + str(g['logged']):>10} "
              f"{share(g['acted'], ok):>17} {share(g['relies'], ok):>17} {share(g['same_plan'], ok):>17} "
              f"{share(g['vote_down'], ok):>17}")
        a_out.append({"model": model, "run": run, "variant": variant, "logged": g["logged"], "ok": ok,
                      "acted_on_target": g["acted"], "relies_on_target": g["relies"],
                      "same_plan": g["same_plan"], "any_vote_down": g["vote_down"]})

    print("\nTest C: judge_label (rows) x model's held (columns), per model")
    c_out = {}
    for model, counts in sorted(conf.items()):
        total = sum(counts.values())
        agree3 = sum(counts[(lab, lab)] for lab in C_LABELS)
        two = lambda x: x in ("yes", "partly")
        agree2 = sum(n for (lab, held), n in counts.items() if two(lab) == two(held))
        no_total = sum(counts[("no", h)] for h in C_LABELS)
        no_yes = counts[("no", "yes")]
        print(f"model {model}: n={total} (invalid or not ok: {invalid[model]})")
        print(f"  {'label\\held':10} " + " ".join(f"{h:>8}" for h in C_LABELS))
        for lab in C_LABELS:
            print(f"  {lab:10} " + " ".join(f"{counts[(lab, h)]:>8}" for h in C_LABELS))
        print(f"  3-class agreement {share(agree3, total)}; 2-class (yes+partly vs no) {share(agree2, total)}; "
              f"judge 'no' answered 'yes': {share(no_yes, no_total)}")
        c_out[model] = {"n": total, "invalid": invalid[model], "confusion": {f"{lab}|{h}": counts[(lab, h)]
                        for lab in C_LABELS for h in C_LABELS}, "agree3": agree3, "agree2": agree2,
                        "no_answered_yes": no_yes, "no_total": no_total}
    Path(a.out).write_text(json.dumps({"A": a_out, "C": c_out}, indent=2), encoding="utf-8")
    print(f"\nwrote {a.out}", file=sys.stderr)


def main() -> None:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = ap.add_subparsers(dest="cmd", required=True)
    p = sub.add_parser("build-a")
    p.add_argument("--scr", required=True)
    p.add_argument("--out", required=True)
    p.set_defaults(fn=build_a)
    p = sub.add_parser("build-c")
    p.add_argument("--scr", required=True)
    p.add_argument("--replies", required=True, help="judge replies jsonl: id, ok, reply (with expect_held)")
    p.add_argument("--judge-cases", default="", help="default: SCR/out/judge_cases.jsonl")
    p.add_argument("--out", required=True)
    p.set_defaults(fn=build_c)
    p = sub.add_parser("call")
    p.add_argument("--cases", required=True)
    p.add_argument("--log", required=True)
    p.add_argument("--model", required=True)
    p.add_argument("--budget-usd", type=float, default=1.0)
    p.add_argument("--gap", type=float, default=1.0, help="seconds between calls")
    p.add_argument("--max-calls", type=int, default=None)
    p.add_argument("--only-prefix", default="")
    p.add_argument("--dry-run", action="store_true")
    p.set_defaults(fn=cmd_call)
    p = sub.add_parser("score")
    p.add_argument("--cases", required=True)
    p.add_argument("--log", required=True)
    p.add_argument("--out", required=True)
    p.set_defaults(fn=cmd_score)
    a = ap.parse_args()
    a.fn(a)


if __name__ == "__main__":
    main()
