"""Eye test: can a vision model say what happened between two screenshots of a game?

The truth comes from the game's memory (map id, player x and y) read before and after one button press.

Run from the repo root:
    uv run python docs/measurements/eye_test.py make SET_DIR [--steps 400] [--seed 0]
    uv run python docs/measurements/eye_test.py run SET_DIR --model MODEL_ID --out RESULTS.jsonl [--reasoning off|on] [--max-calls N]
    uv run python docs/measurements/eye_test.py score RESULTS.jsonl [RESULTS.jsonl ...]
    uv run python docs/measurements/eye_test.py self-check

make writes SET_DIR/NNN_before.png, NNN_after.png and items.json. run is resumable: items that already
have a non-error row in --out are skipped, and --max-calls caps the calls made in this invocation.
score prints accuracy, latency and token counts per results file.
"""

import argparse
import gzip
import json
import random
import statistics
import tempfile
from datetime import datetime
from pathlib import Path

import numpy as np
from PIL import Image

from pimlo.buttons import Press, apply_press
from pimlo.config import load_settings
from pimlo.emulator import RetroEmulator
from pimlo.games.pokemon_red import INTEGRATION_DIR
from pimlo.planner_client import PlannerClient
from pimlo.screen import grid_png

BUTTON_WEIGHTS = {"UP": 20, "DOWN": 20, "LEFT": 20, "RIGHT": 20, "A": 10, "B": 10}
CLASSES = ["up", "down", "left", "right", "none", "place"]
PER_CLASS = 15
GRID = 16
DIRECTIONS = ["up", "down", "left", "right", "none"]
SYSTEM = "You are looking at two screenshots of a video game running on an emulator. Answer in JSON."
USER = ('The first image is the game screen just before one button press; the second image is the same game '
        'about two seconds after it. Answer two questions. moved: which way did the character the player controls '
        'move between the two images: "up", "down", "left" or "right", or "none" if it stayed where it was. '
        'different_place: true if the second image shows a different room or area from the first, false if it is '
        'the same room or area.')
SCHEMA = {
    "type": "object",
    "properties": {
        "moved": {"type": "string", "enum": DIRECTIONS},
        "different_place": {"type": "boolean"},
    },
    "required": ["moved", "different_place"],
    "additionalProperties": False,
}


def truth(before_label, after_label) -> dict:
    """Labels are (map id, x, y). x grows to the right, y grows downward."""
    b_map, bx, by = before_label
    a_map, ax, ay = after_label
    if a_map != b_map:
        return {"moved": None, "different_place": True}
    dx, dy = ax - bx, ay - by
    if dx == 0 and dy == 0:
        moved = "none"
    elif dx != 0 and (dy == 0 or abs(dx) >= abs(dy)):  # dx wins a tie
        moved = "left" if dx < 0 else "right"
    else:
        moved = "up" if dy < 0 else "down"
    return {"moved": moved, "different_place": False}


def step_class(t: dict) -> str:
    return "place" if t["different_place"] else t["moved"]


def label(emu) -> tuple[int, int, int]:
    return emu.ram("current_map"), emu.ram("player_x"), emu.ram("player_y")


def make(args) -> None:
    s = load_settings()
    rng = random.Random(args.seed)
    buttons = list(BUTTON_WEIGHTS)
    weights = list(BUTTON_WEIGHTS.values())
    state = gzip.decompress((INTEGRATION_DIR / "start.state").read_bytes())  # experiment tooling only
    steps = []  # (index, press, before frame, after frame, before label, after label)
    with tempfile.TemporaryDirectory() as work:
        emu = RetroEmulator(s.game, INTEGRATION_DIR, s.rom_path, Path(work))
        try:
            emu.restore(state)
            for i in range(args.steps):
                button = rng.choices(buttons, weights=weights)[0]
                before = emu.frame().copy()
                lb = label(emu)
                apply_press(emu, Press(frozenset({button}), hold=emu.platform.tap, wait=90))
                after = emu.frame().copy()
                la = label(emu)
                steps.append((i, button, before, after, lb, la))
        finally:
            emu.close()

    by_class: dict[str, list] = {c: [] for c in CLASSES}
    for st in steps:
        i, button, before, after, lb, la = st
        t = truth(lb, la)
        cls = step_class(t)
        if cls != "none" and np.array_equal(before, after):
            continue  # identical frames tell the model nothing; keep only "none" steps that are identical
        by_class[cls].append(st)
    chosen = []
    for cls in CLASSES:
        pool = list(by_class[cls])
        rng.shuffle(pool)
        chosen += pool[:PER_CLASS]
    chosen.sort(key=lambda st: st[0])

    out = Path(args.set_dir)
    out.mkdir(parents=True, exist_ok=True)
    items = []
    for n, (_, button, before, after, lb, la) in enumerate(chosen, start=1):
        item_id = f"{n:03d}"
        Image.fromarray(before).save(out / f"{item_id}_before.png")
        Image.fromarray(after).save(out / f"{item_id}_after.png")
        t = truth(lb, la)
        items.append({"id": item_id, "press": button, "before": list(lb), "after": list(la), "truth": t,
                      "class": step_class(t)})
    (out / "items.json").write_text(json.dumps(items, indent=1))

    counts = {c: sum(1 for it in items if it["class"] == c) for c in CLASSES}
    print(f"wrote {len(items)} items to {out}")
    for c in CLASSES:
        print(f"  {c:<6} {counts[c]}")
    if counts["place"] == 0:
        print("warning: no area change in this walk: rerun with more --steps or another --seed")


def run(args) -> None:
    set_dir = Path(args.set_dir)
    items = sorted(json.loads((set_dir / "items.json").read_text()), key=lambda it: it["id"])
    out = Path(args.out)
    done = {r["id"] for r in read_rows(out) if r.get("error") is None}
    todo = [it for it in items if it["id"] not in done][:args.max_calls]
    if not todo:
        print(f"nothing to run ({len(done)} done in {out})")
        return

    s = load_settings()
    client = PlannerClient(s.planner_url, args.model, s.bonsai_server_api_key, 300.0)
    out.parent.mkdir(parents=True, exist_ok=True)
    with out.open("a") as fh:
        for it in todo:
            before = np.array(Image.open(set_dir / f"{it['id']}_before.png").convert("RGB"))
            after = np.array(Image.open(set_dir / f"{it['id']}_after.png").convert("RGB"))
            images = [grid_png(before, every=GRID), grid_png(after, every=GRID)]
            row = {"id": it["id"], "class": it["class"], "truth": it["truth"], "model": args.model,
                   "reasoning": args.reasoning, "t_start": datetime.now().isoformat(timespec="seconds"),
                   "latency_s": None, "prompt_tokens": None, "completion_tokens": None,
                   "reasoning_chars": None, "parsed": None, "error": None}
            try:
                res = client.complete_json(SYSTEM, USER, images, SCHEMA, max_tokens=4096 if args.reasoning == "on" else 200,
                                           reasoning=args.reasoning)
                row.update(latency_s=round(res.latency_s, 3), prompt_tokens=res.prompt_tokens,
                           completion_tokens=res.completion_tokens, reasoning_chars=len(res.reasoning or ""),
                           parsed=res.data)
            except Exception as e:  # one bad call must not stop the run
                row["error"] = f"{type(e).__name__}: {e}"
            fh.write(json.dumps(row) + "\n")
            fh.flush()
            print(f"{it['id']} {it['class']:<6} truth={it['truth']} latency={row['latency_s']} "
                  f"parsed={row['parsed']} error={row['error']}")


def read_rows(path: Path) -> list[dict]:
    if not path.exists():
        return []
    return [json.loads(line) for line in path.read_text().splitlines() if line.strip()]


def _mean(xs):
    return statistics.mean(xs) if xs else None


def summarise(rows: list[dict]) -> dict:
    """Counts for one results file. A row with an error or no parsed answer counts as wrong."""

    def answer(r, key):
        return None if r["parsed"] is None else r["parsed"].get(key)

    moved_rows = [r for r in rows if r["truth"]["moved"] is not None]
    per_class = {}
    for c in DIRECTIONS:
        group = [r for r in moved_rows if r["truth"]["moved"] == c]
        per_class[c] = [sum(answer(r, "moved") == c for r in group), len(group)]
    place_true = [r for r in rows if r["truth"]["different_place"] is True]
    place_false = [r for r in rows if r["truth"]["different_place"] is False]
    lat = [r["latency_s"] for r in rows if r["latency_s"] is not None]
    toks = [r["completion_tokens"] for r in rows if r["completion_tokens"] is not None]
    rchars = [r["reasoning_chars"] for r in rows if r["reasoning_chars"] is not None]
    return {
        "models": sorted({r["model"] for r in rows}),
        "reasonings": sorted({r["reasoning"] for r in rows}),
        "n": len(rows),
        "errors": sum(r["error"] is not None for r in rows),
        "moved": {
            "correct": sum(answer(r, "moved") == r["truth"]["moved"] for r in moved_rows),
            "total": len(moved_rows),
            "per_class": per_class,
            "always_none": sum(r["truth"]["moved"] == "none" for r in moved_rows),
        },
        "place_true": [sum(answer(r, "different_place") is True for r in place_true), len(place_true)],
        "place_false": [sum(answer(r, "different_place") is False for r in place_false), len(place_false)],
        "median_latency_s": statistics.median(lat) if lat else None,
        "mean_completion_tokens": _mean(toks),
        "mean_reasoning_chars": _mean(rchars),
    }


def score(paths: list[str]) -> None:
    for p in paths:
        rows = read_rows(Path(p))
        s = summarise(rows)
        m = s["moved"]
        print(f"== {p}")
        print(f"model {', '.join(s['models'])}  reasoning {', '.join(s['reasonings'])}  "
              f"rows {s['n']}  errors {s['errors']}")
        print(f"moved: {m['correct']}/{m['total']}")
        for c in DIRECTIONS:
            k, t = m["per_class"][c]
            print(f"  truth {c:<5} {k}/{t}")
        print(f"  always none would score {m['always_none']}/{m['total']}")
        print(f"different_place: truth True {s['place_true'][0]}/{s['place_true'][1]}, "
              f"truth False {s['place_false'][0]}/{s['place_false'][1]}")
        med = s["median_latency_s"]
        print(f"median latency_s {med:.2f}" if med is not None else "median latency_s n/a")
        for label_, v in (("mean completion_tokens", s["mean_completion_tokens"]),
                          ("mean reasoning_chars", s["mean_reasoning_chars"])):
            print(f"{label_} {v:.1f}" if v is not None else f"{label_} n/a")


def _row(moved, dp, parsed, latency=1.0, tokens=10, rchars=0, error=None, model="m", reasoning="off"):
    return {"id": "x", "class": "c", "truth": {"moved": moved, "different_place": dp}, "model": model,
            "reasoning": reasoning, "latency_s": latency, "completion_tokens": tokens,
            "reasoning_chars": rchars, "parsed": parsed, "error": error}


def self_check() -> None:
    assert truth((1, 5, 5), (1, 4, 5)) == {"moved": "left", "different_place": False}
    assert truth((1, 5, 5), (1, 6, 5)) == {"moved": "right", "different_place": False}
    assert truth((1, 5, 5), (1, 5, 4)) == {"moved": "up", "different_place": False}
    assert truth((1, 5, 5), (1, 5, 6)) == {"moved": "down", "different_place": False}
    assert truth((1, 5, 5), (1, 5, 5)) == {"moved": "none", "different_place": False}
    assert truth((1, 5, 5), (2, 5, 5)) == {"moved": None, "different_place": True}
    assert truth((1, 5, 5), (1, 6, 7))["moved"] == "down"  # diagonal: larger |delta| (dy) wins
    assert truth((1, 5, 5), (1, 6, 6))["moved"] == "right"  # tie: dx wins

    rows = [
        _row("left", False, {"moved": "left", "different_place": False}),
        _row(None, True, {"moved": "left", "different_place": True}),  # map changed: moved not scored
        _row("none", False, {"moved": "none", "different_place": True}),
        _row("up", False, None, latency=None, tokens=None, rchars=None, error="RuntimeError: boom"),
    ]
    s = summarise(rows)
    assert s["n"] == 4 and s["errors"] == 1
    assert s["moved"] == {"correct": 2, "total": 3,
                          "per_class": {"up": [0, 1], "down": [0, 0], "left": [1, 1], "right": [0, 0], "none": [1, 1]},
                          "always_none": 1}
    assert s["place_true"] == [1, 1]
    assert s["place_false"] == [1, 3]
    assert s["median_latency_s"] == 1.0
    assert s["mean_completion_tokens"] == 10
    print("ok")


def main() -> None:
    p = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = p.add_subparsers(dest="cmd", required=True)

    mk = sub.add_parser("make", help="build a set of screenshot pairs from a random walk")
    mk.add_argument("set_dir")
    mk.add_argument("--steps", type=int, default=400)
    mk.add_argument("--seed", type=int, default=0)
    mk.set_defaults(func=make)

    rn = sub.add_parser("run", help="ask a model about each pair (resumable)")
    rn.add_argument("set_dir")
    rn.add_argument("--model", required=True)
    rn.add_argument("--out", required=True)
    rn.add_argument("--reasoning", choices=["off", "on"], default="off")
    rn.add_argument("--max-calls", type=int, default=200)
    rn.set_defaults(func=run)

    sc = sub.add_parser("score", help="print accuracy for results files")
    sc.add_argument("results", nargs="+")
    sc.set_defaults(func=lambda a: score(a.results))

    sub.add_parser("self-check", help="assert-based checks, no emulator or network").set_defaults(
        func=lambda a: self_check())

    args = p.parse_args()
    args.func(args)


if __name__ == "__main__":
    main()
