"""Laya question-style experiment: 20 grid-navigation cases scored in five prompt styles.

Run: uv run python docs/measurements/laya_styles.py
Styles: A live-slot, B single cue, C yes/no per option (noul), D = A on GPU bundle, E = B on GPU bundle.
"""

import statistics as st
import time

import laya_coreml as laya

from pimlo.laya_client import LayaBudgetError, _raise_if_cut

ANE = "aac6fef/laya-multilingual-coreml-ane"
GPU = "aac6fef/laya-multilingual-coreml-adaptive-fp16"
MOVES = {"UP": (0, -1), "DOWN": (0, 1), "LEFT": (-1, 0), "RIGHT": (1, 0)}
RULE = "Tie: prefer horizontal."
MIN_CONF = 0.6


def dist(x, y, tx, ty):
    return abs(x - tx) + abs(y - ty)


def truth(x, y, tx, ty, blocked):
    """Moves that reduce Manhattan distance, minus blocked; ties go horizontal (RIGHT/LEFT first)."""
    ok = [m for m in ("RIGHT", "LEFT", "UP", "DOWN")
          if m not in blocked and dist(x + MOVES[m][0], y + MOVES[m][1], tx, ty) < dist(x, y, tx, ty)]
    return ok[0]


# (x, y, tx, ty, blocked): 10 single-axis, 6 diagonal ties (stated rule), 4 blocked-last-time.
CASES = [(5, 6, 9, 6, ()), (9, 6, 5, 6, ()), (5, 6, 5, 2, ()), (5, 2, 5, 6, ()), (3, 8, 3, 3, ()),
         (12, 4, 7, 4, ()), (2, 2, 8, 2, ()), (6, 9, 6, 12, ()), (10, 10, 4, 10, ()), (7, 1, 7, 5, ()),
         (3, 3, 7, 7, ()), (8, 8, 4, 4, ()), (2, 9, 6, 5, ()), (9, 2, 5, 6, ()), (4, 4, 9, 1, ()), (11, 7, 6, 10, ()),
         (3, 3, 7, 7, ("RIGHT",)), (8, 8, 4, 4, ("LEFT",)), (2, 9, 6, 5, ("RIGHT",)), (9, 2, 5, 6, ("DOWN",))]


def state_line(x, y, tx, ty, blocked):
    s = f"x {x} y {y} · target x {tx} y {ty}. {RULE}"
    return s + (f" Blocked last time: {', '.join(blocked)}." if blocked else "")


def opts_a(x, y, tx, ty, blocked):
    out = {}
    for m, (dx, dy) in MOVES.items():
        axis = f"x {x}→{x + dx}, target x {tx}" if dx else f"y {y}→{y + dy}, target y {ty}"
        out[m] = axis + (", blocked last time" if m in blocked else "")
    return out


def cue(m, x, y, tx, ty, blocked):
    if m in blocked:
        return "Blocked last time."
    dx, dy = MOVES[m]
    return "Moves toward the target." if dist(x + dx, y + dy, tx, ty) < dist(x, y, tx, ty) else "Moves away from the target."


def opts_b(x, y, tx, ty, blocked):
    return {m: cue(m, x, y, tx, ty, blocked) for m in MOVES}


QUESTION = "Which move gets closer to the target?"


def p50(v):
    return st.median(v) if v else float("nan")


def valid(c, m):
    """Any non-blocked move that reduces distance (ignores the tie rule)."""
    x, y, tx, ty, blocked = c
    return m not in blocked and dist(x + MOVES[m][0], y + MOVES[m][1], tx, ty) < dist(x, y, tx, ty)


def run_choice(agent, make_opts):
    rows = []
    for c in CASES:
        x, y, tx, ty, blocked = c
        q = {"q": {"type": "choice", "instructions": QUESTION, "criteria": make_opts(*c)}}
        t0 = time.perf_counter()
        try:
            r = agent.predict(state_line(*c), q, min_confidence=MIN_CONF)
        except ValueError as e:
            rows.append(dict(ok=False, err=str(e)[:80]))
            continue
        ms = (time.perf_counter() - t0) * 1000
        try:
            _raise_if_cut(r.get("usage") or {})
        except LayaBudgetError as e:
            rows.append(dict(ok=False, err=str(e)[:80]))
            continue
        a = r["answers"]["q"]
        p = max(a["probabilities"].values())
        rows.append(dict(ok=a["choice"] == truth(*c), valid=valid(c, a["choice"]), p=p, low=p < MIN_CONF, ms=ms, tokens=r["usage"].get("input_tokens")))
    return rows


def c_state(x, y, tx, ty, blocked):
    facts = " ".join(f"{m}: {cue(m, x, y, tx, ty, blocked)}" for m in MOVES)
    return f"{state_line(x, y, tx, ty, blocked)} {facts}"


def c_questions(m):
    return {m: {"type": "noul", "instructions": f"Does pressing {m} move toward the target?"}}


def run_yesno(agent, mode):
    """mode: seq = 4 predict calls; multi = 1 predict with 4 noul questions; batch = predict_batch, 4 states."""
    rows = []
    for c in CASES:
        err, pt, t0 = None, {}, time.perf_counter()
        try:
            if mode == "seq":
                for m in MOVES:
                    r = agent.predict(c_state(*c), c_questions(m), min_confidence=MIN_CONF)
                    _raise_if_cut(r.get("usage") or {})
                    pt[m] = r["answers"][m]["noul"]
            elif mode == "multi":
                qs = {m: c_questions(m)[m] for m in MOVES}
                r = agent.predict(c_state(*c), qs, min_confidence=MIN_CONF)
                _raise_if_cut(r.get("usage") or {})
                pt = {m: r["answers"][m]["noul"] for m in MOVES}
            else:  # same question text for all four, direction named in the state
                states = [f"{c_state(*c)} Move considered: {m}." for m in MOVES]
                q = {"q": {"type": "noul", "instructions": "Does the move considered move toward the target?"}}
                rs = agent.predict_batch(states, q, min_confidence=MIN_CONF)
                for m, r in zip(MOVES, rs):
                    _raise_if_cut(r.get("usage") or {})
                    pt[m] = r["answers"]["q"]["noul"]
        except (ValueError, LayaBudgetError) as e:
            err = str(e)[:80]
        ms = (time.perf_counter() - t0) * 1000
        if err:
            rows.append(dict(ok=False, err=err))
            continue
        best = max(pt, key=pt.get)
        rows.append(dict(ok=best == truth(*c), valid=valid(c, best), p=pt[best], low=pt[best] < MIN_CONF, ms=ms, tokens=None))
    return rows


def summarize(name, rows):
    good = [r for r in rows if "p" in r]
    errs = len(rows) - len(good)
    print(f"| {name} | {sum(r['ok'] for r in rows)}/{len(rows)} | {sum(r.get('valid', False) for r in rows)} | {sum(r['ok'] for r in rows[:10])}/10 | {st.mean(r['p'] for r in good):.2f} | "
          f"{min(r['p'] for r in good):.2f} | {sum(r['low'] for r in good)}/{len(rows)} | {errs} | {p50([r['ms'] for r in good]):.1f} |")
    for r in rows:
        if "err" in r:
            print("  error:", r["err"])


def main():
    assert len(CASES) == 20 and sum(bool(c[4]) for c in CASES) == 4
    print("| style | acc | valid (any toward, ignoring tie rule) | single-axis acc | mean top p | min top p | low-conf@0.6 | budget errs | p50 ms/decision |")
    print("|---|---|---|---|---|---|---|---|---|")
    ane = laya.load(ANE)
    run_choice(ane, opts_b)  # warm-up
    summarize("A live-slot (ANE)", run_choice(ane, opts_a))
    summarize("B single cue (ANE)", run_choice(ane, opts_b))
    for mode in ("seq", "multi", "batch"):
        summarize(f"C yes/no {mode} (ANE)", run_yesno(ane, mode))
    gpu = laya.load(GPU)
    run_choice(gpu, opts_b)
    summarize("D live-slot (GPU)", run_choice(gpu, opts_a))
    summarize("E single cue (GPU)", run_choice(gpu, opts_b))


if __name__ == "__main__":
    main()
