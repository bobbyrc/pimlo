"""Experiment 4: can a small local vision model pick the next button from a screenshot fast enough
(p50 <= 0.5 s) and better than random presses? Labels are read for scoring only."""

import argparse
import gzip
import io
import json
import random
import statistics
import tempfile
import time
from collections import Counter
from pathlib import Path

import numpy as np
from PIL import Image

from types import SimpleNamespace

from pimlo.brief import fast_brief, fast_user, player_brief
from pimlo.memory import snapshot_memory
from pimlo.notebook import Notebook
from pimlo.slow_brain import TurnInput, SlowBrain
from pimlo.buttons import Press, apply_press
from pimlo.config import load_settings
from pimlo.experiments.screen_nav import BUTTONS, label, score
from pimlo.games.pokemon_red import INTEGRATION_DIR
from pimlo.planner_client import PlannerClient, PlannerError
from pimlo.screen import changed

SYSTEM = "You play an unknown video game. Reply with the single next button in JSON."
SCHEMA = {"type": "object", "properties": {"button": {"type": "string", "enum": [*BUTTONS, "NONE"]}},
          "required": ["button"]}


def build_user(last: str | None, moved: bool | None) -> str:
    seen = "unknown" if moved is None else "yes" if moved else "no"
    return f"Last button: {last or 'none'}. Screen changed after it: {seen}. Which button now?"


def prompts(version: str, history: list[tuple[str, bool | None]]) -> tuple[str, str]:
    """(system, user) for prompt v1 (thin, last press only) or v2 (pimlo.brief)."""
    if version == "v1":
        last, moved = history[-1] if history else (None, None)
        return SYSTEM, build_user(last, moved)
    return fast_brief(tuple(BUTTONS)), fast_user(history)


def settle(emu, frames: int = 120) -> None:
    """Idle frames so the first screenshot isn't the blank start frame."""
    for _ in range(frames):
        emu.step(frozenset())


def scale_png(frame: np.ndarray, scale: int) -> bytes:
    big = np.repeat(np.repeat(frame, scale, axis=0), scale, axis=1)
    buf = io.BytesIO()
    Image.fromarray(big).save(buf, "PNG")
    return buf.getvalue()


def _pct(xs: list[float], p: float) -> float:
    xs = sorted(xs)
    return xs[min(len(xs) - 1, round(p * (len(xs) - 1)))]


def steer_system(platform) -> str:
    return (player_brief(platform) + "\n\nA fast helper reads your goal and presses buttons toward it "
            "between your turns, so always set your goal with a goal op: one short, concrete instruction "
            "about where to go or what to do next on this screen.")
FAST_STEER_SUFFIX = " Follow your planner's goal when one is given."


def run_trial(emu, client: PlannerClient | None, steps: int, scale: int, seed: int, prompt: str = "v2",
              steer: int = 0, brain: SlowBrain | None = None) -> dict:
    """One press per decision (hold 16, wait 0). client=None is the seeded random baseline.

    steer=K>0: every K decisions the slow brain takes a turn; only its notebook ops are applied (its presses are discarded)."""
    rng = random.Random(seed)
    out = {"steps": [], "visited": [label(emu)], "first_map_change": None, "turns": []}
    history: list[tuple[str, bool | None]] = []
    nb, prev_mem, last_frame, feedback = Notebook(platform=emu.platform), None, None, []
    for i in range(steps):
        rec: dict = {}
        t0 = time.monotonic()
        if steer and i % steer == 0:
            frame, mem = emu.frame(), snapshot_memory(emu.read_memory, emu.platform.regions)
            inp = TurnInput(SimpleNamespace(frame=frame, memory=mem), prev_mem, [], nb, [b for b, _ in history[-10:]],
                            True if last_frame is None else changed(last_frame, frame), False, "", feedback,
                            emu.platform)
            d = brain.take_turn(inp, escalate=False)
            feedback = d.problems + nb.apply(d.ops, time.time())
            prev_mem, last_frame = mem, frame
            out["turns"].append({"latency_s": d.latency_s, "goal_set": any(o.get("op") == "goal" for o in d.ops)
                                 and bool(nb.goal), "goal": nb.goal, "problems": d.problems})
        if client is None:
            button = rng.choice(BUTTONS[:6])
        else:
            try:
                system, user = prompts(prompt, history)
                if steer:
                    system += FAST_STEER_SUFFIX
                    user += f" Your planner's goal: {nb.goal}" if nb.goal else ""
                r = client.complete_json(system, user, scale_png(emu.frame(), scale),
                                         SCHEMA, max_tokens=16, reasoning="off")
                button = r.data.get("button")
                rec |= {"call_s": r.latency_s, "prompt_tokens": r.prompt_tokens}
            except PlannerError as e:
                button, rec["error"] = None, str(e)
            if button not in BUTTONS:
                button = None
        if button:
            before = emu.frame()
            apply_press(emu, Press(frozenset({button}), 16, 0))
            moved = changed(before, emu.frame())
            out["visited"].append(label(emu))
        else:
            moved = False
        history.append((button or "NONE", moved))
        if out["first_map_change"] is None and out["visited"][-1][0] != out["visited"][0][0]:
            out["first_map_change"] = i + 1
        out["steps"].append(rec | {"button": button, "changed": moved, "step_s": time.monotonic() - t0})
    return out


def latency(emu, client: PlannerClient, scale: int, n: int = 60, prompt: str = "v2") -> dict:
    """n calls on varied frames: a random walk from the start state, one call per 5 presses."""
    rng = random.Random(1234)
    calls, ok, toks, sizes = [], 0, [], []
    for _ in range(n):
        for _ in range(5):
            apply_press(emu, Press(frozenset({rng.choice(BUTTONS[:6])}), 16, 0))
        png = scale_png(emu.frame(), scale)
        sizes.append(len(png))
        try:
            system, user = prompts(prompt, [(b, True) for b in "AB"] if prompt == "v2" else [])
            r = client.complete_json(system, user, png, SCHEMA, max_tokens=16, reasoning="off")
            calls.append(r.latency_s)
            toks.append(r.prompt_tokens or 0)
            ok += r.data.get("button") in [*BUTTONS, "NONE"]
        except PlannerError:
            pass
    return {"n": n, "ok": ok, "p50": statistics.median(calls) if calls else None,
            "p95": _pct(calls, 0.95) if calls else None, "prompt_tokens": statistics.median(toks) if toks else None,
            "image_bytes": int(statistics.median(sizes))}


def _dist(trial: dict) -> dict:
    return dict(Counter(x["button"] for x in trial["steps"]).most_common())


def main(argv: list[str] | None = None) -> None:
    from pimlo.emulator import RetroEmulator
    s = load_settings()
    ap = argparse.ArgumentParser(prog="pimlo.experiments.fast_vision")
    ap.add_argument("--model", default="ternary-bonsai-2-9b")
    ap.add_argument("--scale", type=int, default=2)
    ap.add_argument("--steps", type=int, default=300)
    ap.add_argument("--calls", type=int, default=60)
    ap.add_argument("--random", type=int, default=0, help="run N seeded random baseline trials instead")
    ap.add_argument("--gate", action="store_true", help="skip navigation unless p50 <= 0.5 s and p95 <= 0.8 s")
    ap.add_argument("--prompt", choices=["v1", "v2"], default="v2")
    ap.add_argument("--settle", type=int, default=120, help="idle frames before each trial's first decision")
    ap.add_argument("--steer", type=int, default=0, help="K>0: slow brain sets a goal every K decisions (Experiment 5)")
    ap.add_argument("--trials", type=int, default=0, help="Experiment 5: N navigation-only trials (steer 0 = unsteered)")
    a = ap.parse_args(argv)
    client = PlannerClient(s.planner_url, a.model, s.bonsai_server_api_key, 30.0)
    out_dir = s.data_dir / "experiments"
    out_dir.mkdir(parents=True, exist_ok=True)
    state = gzip.decompress((INTEGRATION_DIR / "start.state").read_bytes())  # experiment tooling only
    with tempfile.TemporaryDirectory() as work:
        emu = RetroEmulator(s.game, INTEGRATION_DIR, s.rom_path, Path(work))
        try:
            if a.trials:
                brain = SlowBrain(PlannerClient(s.planner_url, s.slow_model, s.bonsai_server_api_key, 60.0), s,
                                  system=steer_system(emu.platform))
                for n in range(a.trials):
                    emu.restore(state)
                    settle(emu, a.settle)
                    t = run_trial(emu, client, a.steps, a.scale, seed=n, steer=a.steer, brain=brain)
                    calls = [x["call_s"] for x in t["steps"] if "call_s" in x]
                    turns = t["turns"]
                    t["summary"] = score(t) | {
                        "buttons": _dist(t), "fast_p50": statistics.median(calls) if calls else None,
                        "fast_errors": sum("error" in x for x in t["steps"]), "turns": len(turns),
                        "turn_p50": statistics.median(x["latency_s"] for x in turns) if turns else None,
                        "goals_set": sum(x["goal_set"] for x in turns),
                        "first_goals": [x["goal"] for x in turns[:5]]}
                    tag = f"{a.model.replace('/', '_')}-k{a.steer}-t{n}"
                    (out_dir / f"fast_vision-e5-{tag}.json").write_text(json.dumps(t))
                    print(tag, t["summary"], flush=True)
                return
            if a.random:
                for n in range(a.random):
                    emu.restore(state)
                    settle(emu, a.settle)
                    t = run_trial(emu, None, a.steps, 1, seed=n)
                    print("random", n, score(t), _dist(t), flush=True)
                    (out_dir / f"fast_vision-random-settled-{n}.json").write_text(json.dumps(t | {"score": score(t)}))
                return
            tag = f"{a.model.replace('/', '_')}-s{a.scale}" + ("-v2" if a.prompt == "v2" else "")
            emu.restore(state)
            settle(emu, a.settle)
            lat = latency(emu, client, a.scale, a.calls, a.prompt)
            print(tag, "latency", lat, flush=True)
            if a.gate and not (lat["p50"] is not None and lat["p50"] <= 0.5 and lat["p95"] <= 0.8):
                (out_dir / f"fast_vision-{tag}.json").write_text(json.dumps({"latency": lat, "gated_out": True}))
                print(tag, "nav skipped: latency gate failed", flush=True)
                return
            emu.restore(state)
            settle(emu, a.settle)
            t = run_trial(emu, client, a.steps, a.scale, seed=0, prompt=a.prompt)
            t |= {"latency": lat, "score": score(t), "json_fail": sum("error" in x for x in t["steps"])}
            (out_dir / f"fast_vision-{tag}.json").write_text(json.dumps(t))
            print(tag, "nav", t["score"], "json_fail", t["json_fail"], _dist(t), flush=True)
        finally:
            emu.close()


if __name__ == "__main__":
    main()
