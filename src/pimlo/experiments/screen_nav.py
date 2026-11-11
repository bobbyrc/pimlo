"""Experiment 3: can the 9B move around purposefully from grid screenshots alone, vs random presses?

Labels (map, x, y) are read for scoring only and never shown to the model.
"""

import argparse
import gzip
import json
import random
import statistics
import time
from itertools import groupby

from pimlo.buttons import Press, apply_press
from pimlo.config import load_settings
from pimlo.games.pokemon_red import INTEGRATION_DIR
from pimlo.planner_client import PlannerClient, PlannerError
from pimlo.screen import changed, grid_png

BUTTONS = ["UP", "DOWN", "LEFT", "RIGHT", "A", "B", "START", "SELECT"]
SYSTEM = ("You are playing an unknown video game on an emulator. You have not been told anything "
          "about the game. Explore, find your way around, and make progress. Reply in JSON.")
SCHEMA = {"type": "object", "properties": {
    "thought": {"type": "string"},
    "presses": {"type": "array", "minItems": 1, "maxItems": 4, "items": {"type": "string", "enum": BUTTONS}}},
    "required": ["thought", "presses"]}


def build_user(history: list[str]) -> str:
    return ("This is the current screen (a faint grid is drawn every 16 pixels). Your last moves:\n"
            + ("\n".join(history) if history else "(none yet)")
            + "\n\nChoose your next 1 to 4 button presses. Buttons: UP, DOWN, LEFT, RIGHT, A, B, START, SELECT.")


def describe(presses: list[str], moved: bool) -> str:
    runs = [f"{b}×{n}" if (n := len(list(g))) > 1 else b for b, g in groupby(presses)]
    return f"pressed {', '.join(runs) or 'nothing'} → screen changed: {'yes' if moved else 'no'}"


def label(emu) -> tuple[int, int, int]:
    return emu.ram("current_map"), emu.ram("player_x"), emu.ram("player_y")


def run_trial(emu, client: PlannerClient | None, steps: int, seed: int) -> dict:
    """client=None runs the random baseline (rng seeded by `seed`)."""
    rng = random.Random(seed)
    history: list[str] = []
    out = {"steps": [], "visited": [label(emu)], "first_map_change": None}
    start_map = out["visited"][0][0]
    for i in range(steps):
        rec: dict = {}
        t0 = time.monotonic()
        if client is None:
            presses = [rng.choice(BUTTONS[:6]) for _ in range(4)]
        else:
            try:
                r = client.complete_json(SYSTEM, build_user(history[-5:]), grid_png(emu.frame(), every=emu.platform.grid_px), SCHEMA, reasoning="off")
                presses = [b for b in r.data.get("presses", []) if b in BUTTONS][:4]
                rec["thought"] = r.data.get("thought")
                rec["call_s"] = r.latency_s
            except PlannerError as e:
                presses, rec["error"] = [], str(e)
        moved = False
        for b in presses:
            before = emu.frame()
            apply_press(emu, Press(frozenset({b}), 16, 16))
            moved |= changed(before, emu.frame())
            out["visited"].append(label(emu))
        if presses:
            history.append(describe(presses, moved))
        elif "error" not in rec:
            history.append(describe([], False))
        if out["first_map_change"] is None and out["visited"][-1][0] != start_map:
            out["first_map_change"] = i + 1
        out["steps"].append(rec | {"presses": presses, "changed": moved, "step_s": time.monotonic() - t0})
    return out


def score(trial: dict) -> dict:
    v = {tuple(t) for t in trial["visited"]}
    return {"tiles": len(v), "maps": len({t[0] for t in v}), "first_map_change": trial["first_map_change"],
            "median_step_s": statistics.median(s["step_s"] for s in trial["steps"])}


def main(argv: list[str] | None = None) -> None:
    from pimlo.emulator import RetroEmulator
    s = load_settings()
    ap = argparse.ArgumentParser(prog="pimlo.experiments.screen_nav")
    ap.add_argument("--model", default="ternary-bonsai-2-9b")
    ap.add_argument("--trials", type=int, default=3)
    ap.add_argument("--steps", type=int, default=100)
    ap.add_argument("--random", action="store_true")
    a = ap.parse_args(argv)
    client = None if a.random else PlannerClient(s.planner_url, a.model, s.bonsai_server_api_key, 120.0)
    tag = "random" if a.random else a.model
    out_dir = s.data_dir / "experiments"
    out_dir.mkdir(parents=True, exist_ok=True)
    state = gzip.decompress((INTEGRATION_DIR / "start.state").read_bytes())  # experiment tooling only
    import tempfile
    from pathlib import Path
    with tempfile.TemporaryDirectory() as work:
        emu = RetroEmulator(s.game, INTEGRATION_DIR, s.rom_path, Path(work))
        try:
            for n in range(a.trials):
                emu.restore(state)
                trial = run_trial(emu, client, a.steps, seed=n)
                trial |= {"model": tag, "trial": n, "score": score(trial)}
                (out_dir / f"screen_nav-{tag}-{n}.json").write_text(json.dumps(trial, indent=1))
                print(tag, n, trial["score"], flush=True)
        finally:
            emu.close()


if __name__ == "__main__":
    main()
