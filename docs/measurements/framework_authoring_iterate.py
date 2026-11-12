"""Phase 0b (iteration): chained tool-building rounds for the framework-authoring experiment.

A builder model writes a tool; the scorer runs it in the emulator; the builder is told what the tool did
(per-press screen and memory changes) and tries again. Two rounds per chain. Rounds are chained: each round's
tool runs from the emulator state the previous round's tool left behind (no going back).

Chains: for T in 1794503931, 1794504231, 1794504531 and form in (dsl, py_long): chain "{T}-{form}".
Scoring reuses framework_authoring_score.py (validation, run, outcome); this module adds per-press capture,
the noise set, the feedback text and the next round's request. Frozen texts: framework_authoring_texts.py.

  uv run python docs/measurements/framework_authoring_iterate.py step --round K --cases CASES.jsonl --replies REPLIES.jsonl --run $IE/run --decoder $SP/ie/input_effects.py --work $SP/iter
  uv run python docs/measurements/framework_authoring_iterate.py summary --work $SP/iter

step writes, under --work: {chain}-s{K+1}.state and .png (the state and screen after the round), cases_r{K+1}.jsonl
(the next round's requests, overwritten each run) and appends one row per chain to scores_iter.jsonl. summary
keeps the last row per (chain, round), so a rerun of a step does not double count.

$IE and $SP are scratch folders: $IE holds copies of the input-effects run folder (snapshots), $SP holds the
inputs and outputs. This module sends no request and reads no credential; it runs model-written code only in
the scorer's sandboxed child process.
"""

import argparse
import base64
import copy
import json
import re
import sys
import tempfile
from collections import Counter
from pathlib import Path

import numpy as np

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
import framework_authoring_score as score
import framework_authoring_texts as texts

from pimlo.buttons import Press, apply_press
from pimlo.config import load_settings
from pimlo.emulator import RetroEmulator
from pimlo.screen import grid_png

T_VALUES = (1794503931, 1794504231, 1794504531)
FORMS = ("dsl", "py_long")
# A chain id: the start time, then a variant named dsl... (DSL rules) or py... (Python rules), as in the cases file.
CHAIN_ID = re.compile(r"\d+-(?:dsl|py)\w*")
IDLE = 30  # the scorer's usual idle frames after a restore and after a run
PRESS_LINES = 64  # most per-press lines a feedback text carries
DIRECTIONS = ("UP", "DOWN", "LEFT", "RIGHT")
WALK_REF_MAX = 32  # the walk reference's press limit (final gate, task 2)


def idle(emu, n):
    for _ in range(n):
        emu.step(frozenset())


def read_all(emu):
    """Every readable byte as {address: value}."""
    out = {}
    for start, length in emu.platform.regions:
        for j, v in enumerate(emu.read_memory(start, length)):
            out[start + j] = int(v)
    return out


def probe_noise(emu):
    """Addresses that changed at any point over IDLE_PROBE_FRAMES idle frames (the run's start is after these)."""
    noisy, prev = set(), read_all(emu)
    for _ in range(texts.IDLE_PROBE_FRAMES):
        emu.step(frozenset())
        cur = read_all(emu)
        noisy.update(a for a in cur if cur[a] != prev[a])
        prev = cur
    return noisy


def press_line(i, label, changed, before, after, noisy, digits):
    diffs = [(a, before[a], after[a]) for a in after if a not in noisy and after[a] != before[a]]
    diffs.sort(key=lambda d: (abs(d[2] - d[1]), d[0]))
    mem = ", ".join(f"0x{a:0{digits}X} {o}→{n}" for a, o, n in diffs[: texts.PER_PRESS_BYTES]) or "none"
    return f"{i}. {label}: screen {'changed' if changed else 'same'}; memory: {mem}"


class CaptureRunner(score.Runner):
    """The scorer's Runner with a per-press line. Both DSL presses (run_step) and Python presses (_py_reply)
    call Runner.press, so both are captured here."""

    def __init__(self, emu, noisy):
        super().__init__(emu)
        self.noisy, self.lines, self.digits = noisy, [], emu.platform.address_digits
        self.pressed: list[frozenset] = []  # the buttons of each press, in order

    def press(self, buttons, hold, wait):
        before = read_all(self.emu)
        changed = super().press(buttons, hold, wait)  # raises Stop at the press limit: no line then
        self.pressed.append(frozenset(buttons))
        after = read_all(self.emu)
        if len(self.lines) < PRESS_LINES:
            label = "+".join(sorted(buttons))
            self.lines.append(press_line(self.presses, label, changed, before, after, self.noisy, self.digits))
        return changed


def save_after(emu, work, chain, k1, frame=None, state=None):
    """Save the state and the grid screenshot after the scorer's usual post-run idle frames (round k1's start).
    A caller that has already left the emulator elsewhere passes the frame and state to save."""
    frame = emu.frame().copy() if frame is None else frame
    state = emu.snapshot() if state is None else state
    (work / f"{chain}-s{k1}.state").write_bytes(state)
    png = grid_png(frame, None, every=emu.platform.grid_px)
    (work / f"{chain}-s{k1}.png").write_bytes(png)
    return png


def image_part_template(payload):
    """The image part of the original user message (the first user message with list content)."""
    for m in payload["messages"]:
        if m["role"] == "user" and isinstance(m["content"], list):
            for part in m["content"]:
                if part.get("type") == "image_url":
                    return part
    raise ValueError("payload has no image part")


def next_case(case, chain, form, k, content, feedback, png, named):
    payload = copy.deepcopy(case["payload"])
    payload["messages"].append({"role": "assistant", "content": content or "(no reply)"})
    part = copy.deepcopy(image_part_template(case["payload"]))
    part["image_url"]["url"] = "data:image/png;base64," + base64.b64encode(png).decode("ascii")
    payload["messages"].append({"role": "user", "content": [
        {"type": "text", "text": feedback + "\n\n" + texts.FIX_CLOSING}, part]})
    return {"id": f"{chain}-r{k + 1}", "rec": case["rec"], "variant": f"{form}-r{k + 1}", "url": case["url"],
            "payload": payload, "snapshot": case["snapshot"], "named": named,
            "chain": chain, "round": k + 1}


def direction_of(tool, variant):
    """The walk direction: the first of UP/DOWN/LEFT/RIGHT in the tool's step buttons (DSL, step order), or the
    earliest quoted one in the code (Python). None when the tool presses none of them."""
    if score.is_py(variant):
        hits = [(tool["code"].index(q), d) for d in DIRECTIONS for q in (f'"{d}"', f"'{d}'") if q in tool["code"]]
        return min(hits)[1] if hits else None
    for step in tool["steps"]:
        for b in step.get("buttons", []):
            if b in DIRECTIONS:
                return b
    return None


def reference_walk(emu, direction, pre, pre_frame):
    """The reference walk: from the state `pre` (whose rendered screen is `pre_frame`), press `direction` one tap
    at a time with the settle wait until a press leaves the screen unchanged (at most WALK_REF_MAX presses).
    Returns (moving presses, presses, end frame after IDLE idle frames). The emulator is left at that end."""
    emu.restore(pre)
    p = emu.platform
    moving = presses = 0
    f0 = pre_frame
    for _ in range(WALK_REF_MAX):
        apply_press(emu, Press(frozenset({direction}), p.tap, 0))
        idle(emu, p.repeat_settle)
        presses += 1
        frame = emu.frame().copy()
        if np.array_equal(f0, frame):
            break
        moving += 1
        f0 = frame
    idle(emu, IDLE)
    return moving, presses, emu.frame().copy()


def pass_of(task, row):
    """Pass for one run: a closed-loop tool that reaches its goal (walk) or types the name (name)."""
    if task == "walk":
        return bool(row["closed_loop"] and row["stop"] == "done" and row["outcome"] == "reached")
    return bool(row["closed_loop"] and row["outcome"] == "typed correct")


def run_tool(ctx, variant, tool, vals, names, start: Path, task: str, direction):
    """Run one validated tool from the state file `start`, scored for `task`. Returns a dict of stop, presses,
    before/after names, outcome, per-press lines and, for walk, direction, ref_moving, ref_presses. The emulator
    is left at the tool's end state (its frame is in tool_frame, its state bytes in tool_state)."""
    emu = ctx.emu
    emu.restore(start.read_bytes())
    idle(emu, IDLE)
    noisy = probe_noise(emu)
    pre, pre_frame = emu.snapshot(), emu.frame().copy()
    before = ctx.decode(emu.frame())
    runner = CaptureRunner(emu, noisy)
    start_frame = runner.frame()
    if score.is_py(variant):
        stop = score.run_py(ctx, runner, tool["code"], {p: vals[p] for p in tool["params"]})
    else:
        stop, _ = score.run_dsl(runner, tool, vals, names, start_frame)
    runner.idle(IDLE)
    after = ctx.decode(emu.frame())
    res = {"stop": stop, "presses": runner.presses, "before": before, "after": after,
           "outcome": score.outcome(before, after), "lines": runner.lines}
    if task == "walk":
        res.update(direction=direction, ref_moving=None, ref_presses=None)
    if task == "walk" and direction is None:
        res["outcome"] = "no direction"
    elif task == "walk":
        tool_frame, tool_state = emu.frame().copy(), emu.snapshot()
        moving, ref_presses, ref_end = reference_walk(emu, direction, pre, pre_frame)
        same = np.array_equal(tool_frame, ref_end)
        tool_presses = sum(direction in b for b in runner.pressed)
        if same and moving >= 2:
            res["outcome"] = "reached"
        elif same:
            res["outcome"] = "reached (trivial)"
        elif tool_presses < moving + 1:
            res["outcome"] = "stopped short"
        else:
            res["outcome"] = "other"
        res.update(ref_moving=moving, ref_presses=ref_presses)
        emu.restore(tool_state)  # the chain continues from where the tool left the game
        res.update(tool_frame=tool_frame, tool_state=tool_state)
    if "tool_frame" not in res:
        res.update(tool_frame=emu.frame().copy(), tool_state=emu.snapshot())
    return res


def run_one(ctx, chain, form, k, rid, case, rec, start, work, task):
    """One chain's round: validate, run from `start`, save the next start. Returns (score row, feedback text, png,
    named map used in this round, what ran: (variant, tool, vals, names) or None when nothing ran)."""
    emu = ctx.emu
    content, error, finish = rec.get("content"), rec.get("error"), rec.get("finish_reason")
    row = {"chain": chain, "round": k, "id": rid, "valid": False, "refusal": None, "stop": None, "presses": 0,
           "before": None, "after": None, "outcome": "refused", "closed_loop": False, "tool": None,
           "names": None, "call": None, "thought": None, "expect": None, "lines": [], "start_idle": None,
           "task": task, "pass_run": False}
    reply, refusal = score.parse_reply(content, error)
    tool = names = vals = None
    if reply is not None:
        row.update(tool=reply.get("tools"), names=reply.get("names"), call=reply.get("call"),
                   thought=reply.get("thought"), expect=reply.get("expect"))
        row["closed_loop"] = score.closed_loop_of(case["variant"], reply)
        notes = []
        try:
            if score.is_py(case["variant"]):
                tool, names = score.validate_py(reply, notes), None
            else:
                tool, names = score.validate_dsl(reply, case.get("named") or {}, emu.platform, notes)
            vals = score.check_call(reply, tool["name"], tool["params"], notes)
        except score.Refuse as e:
            refusal = str(e)
    if reply is None or refusal is not None:
        row["refusal"] = refusal
        emu.restore(start.read_bytes())
        idle(emu, IDLE)
        png = save_after(emu, work, chain, k + 1)
        shown = texts.CUT_OFF if finish == "length" and refusal == "not JSON" else refusal
        return row, texts.FEEDBACK_REFUSED.format(refusal=shown), png, case.get("named") or {}, None

    row["valid"] = True
    direction = direction_of(tool, case["variant"]) if task == "walk" else None
    res = run_tool(ctx, case["variant"], tool, vals, names, start, task, direction)
    row["start_idle"] = IDLE + texts.IDLE_PROBE_FRAMES  # the run starts after these idle frames
    row.update(stop=res["stop"], presses=res["presses"], before=res["before"], after=res["after"],
               outcome=res["outcome"], lines=res["lines"])
    if task == "walk":
        row.update(direction=res["direction"], ref_moving=res["ref_moving"], ref_presses=res["ref_presses"])
    row["pass_run"] = pass_of(task, row)
    png = save_after(emu, work, chain, k + 1, frame=res["tool_frame"], state=res["tool_state"])
    stop_text = "done (all steps ran)" if res["stop"] == "done" else res["stop"]
    feedback = texts.FEEDBACK.format(stop=stop_text, presses=res["presses"],
                                     lines="\n".join(res["lines"]) or "(no presses)")
    named_used = names if names is not None else (case.get("named") or {})
    return row, feedback, png, named_used, (case["variant"], tool, vals, names)


def step(ctx, args):
    k, work = args.round, Path(args.work)
    work.mkdir(parents=True, exist_ok=True)
    cases = {c["id"]: c for c in score.read_jsonl(args.cases)}
    replies = {r["id"]: r for r in score.read_jsonl(args.replies)}
    all_chains = [f"{t}-{form}" for t in T_VALUES for form in FORMS]
    chains = all_chains if not args.chains else [c.strip() for c in args.chains.split(",") if c.strip()]
    bad = [c for c in chains if CHAIN_ID.fullmatch(c) is None]
    if bad:
        raise SystemExit(f"bad chain id(s): {bad}; want <T>-<variant> with a variant starting dsl or py; "
                         f"defaults: {all_chains}")
    rows, next_rows, feedbacks, passed = [], [], [], []
    for chain in chains:
        t, form = chain.rsplit("-", 1)
        rid = f"{t}-{form}-1" if k == 0 else f"{t}-{form}-r{k}"
        if rid not in replies or rid not in cases:
            raise SystemExit(f"missing reply or case for {rid}")
        case = cases[rid]
        start = Path(args.run) / case["snapshot"] if k == 0 else work / f"{chain}-s{k}.state"
        row, feedback, png, named, ran = run_one(ctx, chain, form, k, rid, case, replies[rid], start, work,
                                                 args.task)
        rows.append(row)
        feedbacks.append((chain, feedback))
        next_rows.append(next_case(case, chain, form, k, replies[rid].get("content"), feedback, png, named))
        if row["pass_run"]:
            passed.append((chain, row, ran))
    with (work / "cases_r{}.jsonl".format(k + 1)).open("w", encoding="utf-8") as fh:
        for c in next_rows:
            fh.write(json.dumps(c, ensure_ascii=False) + "\n")
    with (work / "scores_iter.jsonl").open("a", encoding="utf-8") as fh:
        for row in rows:
            fh.write(json.dumps(row, ensure_ascii=False, default=str) + "\n")
    print(f"{'chain':<22} rd valid stop                          presses before        after         outcome"
          f"{'':<18} pass")
    for r in rows:
        print(f"{r['chain']:<22} {r['round']}  {str(r['valid']):<5} {str(r['stop'] or r['refusal'])[:30]:<30} "
              f"{r['presses']:<7} {str((r['before'] or {}).get('name')):<13} {str((r['after'] or {}).get('name')):<13} "
              f"{r['outcome']:<26} {r['pass_run']}")
    for chain, text in feedbacks:
        print(f"\n=== feedback {chain} ===\n{text}")
    print(f"\nwrote {work / ('cases_r%d.jsonl' % (k + 1))} and {len(rows)} rows to scores_iter.jsonl")
    cross = cross_runs(ctx, args, chains, passed)
    with (work / "cross_runs.jsonl").open("a", encoding="utf-8") as fh:
        for c in cross:
            fh.write(json.dumps(c, ensure_ascii=False, default=str) + "\n")
    print(f"cross runs (passing tool from one chain on each other chain's round-0 start): {len(cross)}")
    for c in cross:
        print(f"  from {c['from_chain']} r{c['round']} on {c['on_chain']}: outcome={c['outcome']} "
              f"pass_run={c['pass_run']} stop={c['stop']} presses={c['presses']}")
    return 0


def cross_runs(ctx, args, chains, passed):
    """Each passing run's tool, with its call and named bytes, on every other chain's round-0 start. The round-0
    start is the snapshot its round-0 case names, which build sets to snapshot-<T>.state. Never changes a chain."""
    out = []
    for chain, row, ran in passed:
        variant, tool, vals, names = ran
        direction = direction_of(tool, variant) if args.task == "walk" else None
        for other in chains:
            if other == chain:
                continue
            start = Path(args.run) / f"snapshot-{other.rsplit('-', 1)[0]}.state"
            res = run_tool(ctx, variant, tool, vals, names, start, args.task, direction)
            res_row = {"closed_loop": row["closed_loop"], "stop": res["stop"], "outcome": res["outcome"]}
            out.append({"from_chain": chain, "round": row["round"], "on_chain": other, "outcome": res["outcome"],
                        "pass_run": pass_of(args.task, res_row), "stop": res["stop"], "presses": res["presses"],
                        "closed_loop": row["closed_loop"]})
    return out


def summary(work):
    last = {}
    for r in score.read_jsonl(Path(work) / "scores_iter.jsonl"):
        last[(r["chain"], r["round"])] = r
    rows = [last[key] for key in sorted(last)]
    print("per chain (outcome by round):")
    for chain in sorted({r["chain"] for r in rows}):
        cs = sorted((r for r in rows if r["chain"] == chain), key=lambda r: r["round"])
        print(f"  {chain}: " + "  ".join(f"r{r['round']}={r['outcome']}" for r in cs))
    print("per round across chains:")
    for k in sorted({r["round"] for r in rows}):
        rs = [r for r in rows if r["round"] == k]
        c = Counter(r["outcome"] for r in rs)
        print(f"  round {k}: n={len(rs)} valid={sum(r['valid'] for r in rs)} "
              f"closed_loop={sum(bool(r['closed_loop']) for r in rs)}  "
              + "  ".join(f"{o}={c.get(o, 0)}" for o in score.OUTCOMES))
    print("pass_run per round:")
    for k in sorted({r["round"] for r in rows}):
        rs = [r for r in rows if r["round"] == k]
        print(f"  round {k}: pass_run={sum(bool(r.get('pass_run')) for r in rs)} of {len(rs)}")
    cross_path = Path(work) / "cross_runs.jsonl"
    cross_last = {}
    if cross_path.exists():
        for c in score.read_jsonl(cross_path):
            cross_last[(c["from_chain"], c["round"], c["on_chain"])] = c
    print(f"cross runs: {len(cross_last)}")
    for key in sorted(cross_last):
        c = cross_last[key]
        print(f"  from {c['from_chain']} r{c['round']} on {c['on_chain']}: outcome={c['outcome']} "
              f"pass_run={c['pass_run']} stop={c['stop']} presses={c['presses']}")
    return 0


def walk_refs(ctx, args):
    """Reference moving counts for UP, DOWN, LEFT, RIGHT from each snapshot's state after 30 + 60 idle frames
    (the same start as a round). Prints one row per snapshot and direction."""
    emu = ctx.emu
    for T in (int(x) for x in args.snapshots.split(",") if x.strip()):
        emu.restore((Path(args.run) / f"snapshot-{T}.state").read_bytes())
        idle(emu, IDLE)
        probe_noise(emu)
        pre, pre_frame = emu.snapshot(), emu.frame().copy()
        for d in DIRECTIONS:
            moving, presses, _ = reference_walk(emu, d, pre, pre_frame)
            print(f"T={T} {d}: ref_moving={moving} ref_presses={presses}")
    return 0


def selftest_walk(ctx, args):
    """Offline check of the walk scoring on snapshot-1794505131.state: the reference counts, then three tools
    whose outcomes are known in advance."""
    emu = ctx.emu
    snap = Path(args.run) / "snapshot-1794505131.state"
    emu.restore(snap.read_bytes())
    idle(emu, IDLE)
    probe_noise(emu)
    pre, pre_frame = emu.snapshot(), emu.frame().copy()
    moving = {}
    for d in DIRECTIONS:
        moving[d], presses, _ = reference_walk(emu, d, pre, pre_frame)
        print(f"reference {d}: moving={moving[d]} presses={presses}")
    direction = next((d for d in DIRECTIONS if moving[d] >= 2), None)
    if direction is None:
        print("FAIL no direction with moving >= 2")
        return 1
    print(f"direction used: {direction}")
    notes: list = []

    def tool_of(steps):
        reply = {"thought": "t", "names": [], "expect": "e", "call": {"tool": "walk", "args": []},
                 "tools": [{"name": "walk", "purpose": "p", "params": [], "steps": steps}]}
        tool, names = score.validate_dsl(reply, {}, emu.platform, notes)
        vals = score.check_call(reply, tool["name"], tool["params"], notes)
        return reply, tool, names, vals

    until = [{"do": "until", "buttons": [direction], "when": {"screen": "same"}, "max": 16}]
    checks = [
        ("1 until same", until, True, "reached", True),
        ("2 press times=moving", [{"do": "press", "buttons": [direction], "times": moving[direction]}], False,
         "reached", False),
        ("3 press times=1", [{"do": "press", "buttons": [direction], "times": 1}], False, "stopped short", False),
    ]
    ok_all = True
    for label, steps, closed, want_outcome, want_pass in checks:
        reply, tool, names, vals = tool_of(steps)
        res = run_tool(ctx, "dsl_selftest", tool, vals, names, snap, "walk", direction)
        row = {"closed_loop": score.closed_loop_of("dsl", reply), "stop": res["stop"], "outcome": res["outcome"]}
        got_pass = pass_of("walk", row)
        good = got_pass == want_pass and (res["outcome"] == want_outcome or label.startswith("2"))
        ok_all &= good
        print(f"{'PASS' if good else 'FAIL'} {label}: stop={res['stop']} presses={res['presses']} "
              f"outcome={res['outcome']} (expected {want_outcome}) pass_run={got_pass} (expected {want_pass}) "
              f"ref_moving={res['ref_moving']}")
    print("selftest-walk", "PASS" if ok_all else "FAIL")
    return 0 if ok_all else 1


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    sub = ap.add_subparsers(dest="cmd", required=True)
    st = sub.add_parser("step")
    st.add_argument("--round", type=int, required=True)
    st.add_argument("--cases", required=True)
    st.add_argument("--replies", required=True)
    st.add_argument("--run", required=True)
    st.add_argument("--decoder", required=True, help=score.DECODER_HELP)
    st.add_argument("--work", required=True)
    st.add_argument("--chains", default="",
                    help="comma-separated chain ids <T>-<variant> (variant dsl... or py...); default all six")
    st.add_argument("--task", choices=["name", "walk"], default="name",
                    help="name: pass = typed correct; walk: pass = reaches the reference walk's goal")
    sm = sub.add_parser("summary")
    sm.add_argument("--work", required=True)
    sw = sub.add_parser("selftest-walk", help="offline check of the walk scoring (no request sent)")
    sw.add_argument("--run", required=True)
    sw.add_argument("--decoder", required=True, help=score.DECODER_HELP)
    sw.add_argument("--work", required=True)
    wr = sub.add_parser("walk-refs", help="reference moving counts per direction for snapshots (no request sent)")
    wr.add_argument("--run", required=True)
    wr.add_argument("--decoder", required=True, help=score.DECODER_HELP)
    wr.add_argument("--work", required=True)
    wr.add_argument("--snapshots", required=True, help="comma-separated unix times")
    args = ap.parse_args(argv)
    if args.cmd == "summary":
        return summary(args.work)
    with tempfile.TemporaryDirectory() as tmp:
        tmp = Path(tmp)
        child = tmp / "tool_child.py"
        child.write_text(score.CHILD, encoding="utf-8")
        sandbox, prefix = score.detect_sandbox(tmp)
        decoder = score.load_decoder(args.decoder)
        s = load_settings()
        emu_dir = tmp / "emu"
        emu_dir.mkdir()
        emu = RetroEmulator(s.game, score.INT, s.rom_path, emu_dir)
        try:
            ctx = score.Ctx(emu, decoder.decode, Path(args.run), sandbox, prefix, child)
            print(f"sandbox: {sandbox}")
            if args.cmd == "selftest-walk":
                return selftest_walk(ctx, args)
            if args.cmd == "walk-refs":
                return walk_refs(ctx, args)
            return step(ctx, args)
        finally:
            emu.close()


if __name__ == "__main__":
    sys.exit(main())
