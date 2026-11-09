"""Experiment 2: does Laya still pick good moves when Bonsai writes the yes/no question itself?

Experiment tooling: scoring uses the grid geometry only; nothing here names a game.
"""

import argparse
import json
import statistics as st
import time

from pimlo.config import load_settings
from pimlo.fast_brain import FastQuestion, TemplateError, decide, fill
from pimlo.laya_client import Decider, LayaBudgetError
from pimlo.planner_client import PlannerClient, PlannerError

SYSTEM = (
    "You are writing instructions for a fast, simple yes/no model that will choose your next button press "
    "while you think. Reply in JSON."
)
USER = (
    'Your notebook says: the byte you named "x" increases when you press RIGHT and decreases when you press LEFT; '
    'the byte you named "y" increases when you press DOWN and decreases when you press UP. You want to reach the '
    "place where x equals target_x and y equals target_y. Write one yes/no question and, for each of UP, DOWN, LEFT "
    "and RIGHT, a short state description the fast model reads before answering for that button. Descriptions may "
    "use the slots {x}, {y}, {target_x}, {target_y}, optionally with +N or -N (for example {x+1}). Each description "
    "plus the question must stay under about 60 words. The fast model presses the button whose description gets the "
    'most confident "yes".'
)
SCHEMA = {
    "type": "object",
    "properties": {
        "question": {"type": "string"},
        "options": {
            "type": "object",
            "properties": {b: {"type": "string"} for b in ("UP", "DOWN", "LEFT", "RIGHT")},
            "required": ["UP", "DOWN", "LEFT", "RIGHT"],
        },
    },
    "required": ["question", "options"],
}
BUTTONS = ("UP", "DOWN", "LEFT", "RIGHT")
MOVES = {"UP": (0, -1), "DOWN": (0, 1), "LEFT": (-1, 0), "RIGHT": (1, 0)}
# (x, y, target_x, target_y): copied from docs/measurements/laya_styles.py without its "blocked" field.
CASES = [(5, 6, 9, 6), (9, 6, 5, 6), (5, 6, 5, 2), (5, 2, 5, 6), (3, 8, 3, 3),
         (12, 4, 7, 4), (2, 2, 8, 2), (6, 9, 6, 12), (10, 10, 4, 10), (7, 1, 7, 5),
         (3, 3, 7, 7), (8, 8, 4, 4), (2, 9, 6, 5), (9, 2, 5, 6), (4, 4, 9, 1), (11, 7, 6, 10),
         (3, 3, 7, 7), (8, 8, 4, 4), (2, 9, 6, 5), (9, 2, 5, 6)]
SAMPLE = {"x": 0, "y": 0, "target_x": 0, "target_y": 0}


def dist(x, y, tx, ty):
    return abs(x - tx) + abs(y - ty)


def valid_moves(x, y, tx, ty) -> set[str]:
    return {b for b, (dx, dy) in MOVES.items() if dist(x + dx, y + dy, tx, ty) < dist(x, y, tx, ty)}


def parse_fast_question(data: dict) -> FastQuestion:
    opts = data.get("options")
    if not isinstance(data.get("question"), str) or not isinstance(opts, dict) or set(opts) != set(BUTTONS):
        raise ValueError(f"need 'question' and options for exactly {BUTTONS}")
    if not all(isinstance(v, str) for v in opts.values()):
        raise ValueError("option templates must be strings")
    for t in opts.values():
        fill(t, SAMPLE)  # TemplateError on unknown slot / bad braces
    return FastQuestion(data["question"], {b: opts[b] for b in BUTTONS})


def case_values(c) -> dict[str, int]:
    return dict(zip(("x", "y", "target_x", "target_y"), c))


def score_with(choose, label: str) -> dict:
    """choose(case) -> (button, probs). A budget/template error aborts the question with score 0."""
    rows, ms = [], []
    try:
        for c in CASES:
            t0 = time.perf_counter()
            best, probs = choose(c)
            ms.append((time.perf_counter() - t0) * 1000)
            rows.append({"case": c, "choice": best, "valid": best in valid_moves(*c), "p": probs[best]})
    except (TemplateError, LayaBudgetError) as e:
        return {"label": label, "valid": 0, "error": f"{type(e).__name__}: {e}"[:200], "mean_p": None, "ms": None}
    return {"label": label, "valid": sum(r["valid"] for r in rows), "error": None,
            "mean_p": st.mean(r["p"] for r in rows), "ms": st.median(ms), "rows": rows}


# Baseline = hand-built "C batch" style from docs/measurements/laya_styles.py (no blocked cases here).
BASE_Q = "Does the move considered move toward the target?"


def baseline_choose(decider):
    def choose(c):
        x, y, tx, ty = c
        facts = " ".join(
            f"{m}: " + ("Moves toward the target." if m in valid_moves(*c) else "Moves away from the target.")
            for m in BUTTONS)
        line = f"x {x} y {y} · target x {tx} y {ty}. Tie: prefer horizontal. {facts}"
        probs = dict(zip(BUTTONS, decider.yes_no_batch([f"{line} Move considered: {m}." for m in BUTTONS], BASE_Q)))
        return max(probs, key=probs.get), probs
    return choose


def build_parser(s) -> argparse.ArgumentParser:
    ap = argparse.ArgumentParser(prog="pimlo.experiments.laya_authored")
    ap.add_argument("--questions", type=int, default=3)
    ap.add_argument("--model", action="append", help="repeatable; default settings.planner_model")
    ap.add_argument("--reasoning", choices=["on", "off"], default="off")
    return ap


def main(argv: list[str] | None = None) -> None:
    s = load_settings()
    a = build_parser(s).parse_args(argv)
    out: dict = {"questions": []}
    asked = []
    for model in a.model or [s.planner_model]:
        client = PlannerClient(s.planner_url, model, s.bonsai_server_api_key, 600.0)
        for n in range(a.questions):
            rec = {"model": model, "n": n}
            try:
                r = client.complete_json(SYSTEM, USER, None, SCHEMA, max_tokens=4096, reasoning=a.reasoning)
                rec |= {"raw": r.data, "bonsai_latency_s": r.latency_s}
                rec["fq"] = parse_fast_question(r.data)
            except (PlannerError, ValueError) as e:  # TemplateError is a ValueError
                rec["error"] = f"{type(e).__name__}: {e}"[:200]
            asked.append(rec)
            print(model, n, rec.get("error", "ok"), flush=True)
    decider = Decider(s.laya_bundle)
    decider.yes_no_batch(["warm up"] * 4, "warm up?")
    out["baseline"] = score_with(baseline_choose(decider), "baseline")
    for rec in asked:
        fq = rec.pop("fq", None)
        res = score_with(lambda c, fq=fq: decide(fq, case_values(c), decider), f"{rec['model']}#{rec['n']}") if fq else \
            {"valid": 0, "error": rec["error"], "mean_p": None, "ms": None}
        out["questions"].append(rec | {"score": res})
    d = s.data_dir / "experiments"
    d.mkdir(parents=True, exist_ok=True)
    (d / "laya_authored.json").write_text(json.dumps(out, indent=1))
    b = out["baseline"]
    print("baseline", b["valid"], b["mean_p"], b["ms"], b["error"])
    for q in out["questions"]:
        sc = q["score"]
        print(q["model"], q["n"], sc["valid"], sc["mean_p"], sc["ms"], sc["error"])


if __name__ == "__main__":
    main()
