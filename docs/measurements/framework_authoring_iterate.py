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

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
import framework_authoring_score as score
import framework_authoring_texts as texts

from pimlo.config import load_settings
from pimlo.emulator import RetroEmulator
from pimlo.screen import grid_png

T_VALUES = (1794503931, 1794504231, 1794504531)
FORMS = ("dsl", "py_long")
# A chain id: the start time, then a variant named dsl... (DSL rules) or py... (Python rules), as in the cases file.
CHAIN_ID = re.compile(r"\d+-(?:dsl|py)\w*")
IDLE = 30  # the scorer's usual idle frames after a restore and after a run
PRESS_LINES = 64  # most per-press lines a feedback text carries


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

    def press(self, buttons, hold, wait):
        before = read_all(self.emu)
        changed = super().press(buttons, hold, wait)  # raises Stop at the press limit: no line then
        after = read_all(self.emu)
        if len(self.lines) < PRESS_LINES:
            label = "+".join(sorted(buttons))
            self.lines.append(press_line(self.presses, label, changed, before, after, self.noisy, self.digits))
        return changed


def save_after(emu, work, chain, k1):
    """Save the state and the grid screenshot after the scorer's usual post-run idle frames (round k1's start)."""
    frame = emu.frame().copy()
    (work / f"{chain}-s{k1}.state").write_bytes(emu.snapshot())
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


def run_one(ctx, chain, form, k, rid, case, rec, start, work):
    """One chain's round: validate, run from `start`, save the next start. Returns (score row, feedback text, png,
    named map used in this round)."""
    emu = ctx.emu
    content, error, finish = rec.get("content"), rec.get("error"), rec.get("finish_reason")
    row = {"chain": chain, "round": k, "id": rid, "valid": False, "refusal": None, "stop": None, "presses": 0,
           "before": None, "after": None, "outcome": "refused", "closed_loop": False, "tool": None,
           "names": None, "call": None, "thought": None, "expect": None, "lines": [], "start_idle": None}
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
        return row, texts.FEEDBACK_REFUSED.format(refusal=shown), png, case.get("named") or {}

    row["valid"] = True
    emu.restore(start.read_bytes())
    idle(emu, IDLE)
    noisy = probe_noise(emu)
    row["start_idle"] = IDLE + texts.IDLE_PROBE_FRAMES  # the run starts after these idle frames
    before = ctx.decode(emu.frame())
    runner = CaptureRunner(emu, noisy)
    start_frame = runner.frame()
    if score.is_py(case["variant"]):
        stop = score.run_py(ctx, runner, tool["code"], {p: vals[p] for p in tool["params"]})
    else:
        stop, _ = score.run_dsl(runner, tool, vals, names, start_frame)
    runner.idle(IDLE)
    after = ctx.decode(emu.frame())
    row.update(stop=stop, presses=runner.presses, before=before, after=after,
               outcome=score.outcome(before, after), lines=runner.lines)
    png = save_after(emu, work, chain, k + 1)
    stop_text = "done (all steps ran)" if stop == "done" else stop
    feedback = texts.FEEDBACK.format(stop=stop_text, presses=runner.presses,
                                     lines="\n".join(runner.lines) or "(no presses)")
    named_used = names if names is not None else (case.get("named") or {})
    return row, feedback, png, named_used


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
    rows, next_rows, feedbacks = [], [], []
    for chain in chains:
        t, form = chain.rsplit("-", 1)
        rid = f"{t}-{form}-1" if k == 0 else f"{t}-{form}-r{k}"
        if rid not in replies or rid not in cases:
            raise SystemExit(f"missing reply or case for {rid}")
        case = cases[rid]
        start = Path(args.run) / case["snapshot"] if k == 0 else work / f"{chain}-s{k}.state"
        row, feedback, png, named = run_one(ctx, chain, form, k, rid, case, replies[rid], start, work)
        rows.append(row)
        feedbacks.append((chain, feedback))
        next_rows.append(next_case(case, chain, form, k, replies[rid].get("content"), feedback, png, named))
    with (work / "cases_r{}.jsonl".format(k + 1)).open("w", encoding="utf-8") as fh:
        for c in next_rows:
            fh.write(json.dumps(c, ensure_ascii=False) + "\n")
    with (work / "scores_iter.jsonl").open("a", encoding="utf-8") as fh:
        for row in rows:
            fh.write(json.dumps(row, ensure_ascii=False, default=str) + "\n")
    print(f"{'chain':<22} rd valid stop                          presses before        after         outcome")
    for r in rows:
        print(f"{r['chain']:<22} {r['round']}  {str(r['valid']):<5} {str(r['stop'] or r['refusal'])[:30]:<30} "
              f"{r['presses']:<7} {str((r['before'] or {}).get('name')):<13} {str((r['after'] or {}).get('name')):<13} "
              f"{r['outcome']}")
    for chain, text in feedbacks:
        print(f"\n=== feedback {chain} ===\n{text}")
    print(f"\nwrote {work / ('cases_r%d.jsonl' % (k + 1))} and {len(rows)} rows to scores_iter.jsonl")
    return 0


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
    return 0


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
    sm = sub.add_parser("summary")
    sm.add_argument("--work", required=True)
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
            return step(ctx, args)
        finally:
            emu.close()


if __name__ == "__main__":
    sys.exit(main())
