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

from pimlo.brief import fast_brief, fast_user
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


def run_trial(emu, client: PlannerClient | None, steps: int, scale: int, seed: int, prompt: str = "v2") -> dict:
    """One press per decision (hold 16, wait 0). client=None is the seeded random baseline."""
    rng = random.Random(seed)
    out = {"steps": [], "visited": [label(emu)], "first_map_change": None}
    history: list[tuple[str, bool | None]] = []
    for i in range(steps):
        rec: dict = {}
        t0 = time.monotonic()
        if client is None:
            button = rng.choice(BUTTONS[:6])
        else:
            try:
                system, user = prompts(prompt, history)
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
    a = ap.parse_args(argv)
    client = PlannerClient(s.planner_url, a.model, s.bonsai_server_api_key, 30.0)
    out_dir = s.data_dir / "experiments"
    out_dir.mkdir(parents=True, exist_ok=True)
    state = gzip.decompress((INTEGRATION_DIR / "start.state").read_bytes())  # experiment tooling only
    with tempfile.TemporaryDirectory() as work:
        emu = RetroEmulator(s.game, INTEGRATION_DIR, s.rom_path, Path(work))
        try:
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
