"""Measurement tool: emulator speed, memory, Laya latency, planner latency. Prints one JSON object."""

import argparse
import io
import json
import resource
import statistics
import time

from PIL import Image

from pimlo.config import load_settings
from pimlo.emulator import RetroEmulator
from pimlo.games.pokemon_red import INTEGRATION_DIR
from pimlo.games.pokemon_red.facts import read_facts

PLAN_SCHEMA = {"type": "object", "properties": {"text": {"type": "string"}}, "required": ["text"]}


def _png(frame, scale: int = 3) -> bytes:
    img = Image.fromarray(frame).resize((frame.shape[1] * scale, frame.shape[0] * scale), Image.NEAREST)
    buf = io.BytesIO()
    img.save(buf, "PNG")
    return buf.getvalue()


def _laya(s, calls: int) -> tuple[float, float]:
    from pimlo.laya_client import Decider

    d = Decider(s.laya_bundle)
    args = ("Charmander Lv6 vs Pidgey Lv3", "Which move?", {"Scratch": "damage", "Growl": "no damage"})
    d.choose(*args)  # warm-up
    ms = sorted(d.choose(*args).latency_ms for _ in range(calls))
    return statistics.median(ms), ms[min(len(ms) - 1, int(0.95 * len(ms)))]


def main(argv: list[str] | None = None) -> None:
    ap = argparse.ArgumentParser(prog="pimlo.probe")
    ap.add_argument("--frames", type=int, default=600)
    ap.add_argument("--laya-calls", type=int, default=50)
    ap.add_argument("--no-laya", action="store_true")
    ap.add_argument("--no-planner", action="store_true")
    ap.add_argument("--save-screenshot")
    a = ap.parse_args(argv)

    s = load_settings()
    emu = RetroEmulator(s.game, INTEGRATION_DIR, s.rom_path, s.data_dir / "work")
    try:
        t0 = time.perf_counter()
        for _ in range(a.frames):
            emu.step()
        fps = a.frames / (time.perf_counter() - t0)
        png = _png(emu.frame())
        facts = repr(read_facts(emu.ram))
    finally:
        emu.close()
    if a.save_screenshot:
        with open(a.save_screenshot, "wb") as f:
            f.write(png)

    out = dict(emulator_fps=fps, rss_mb=0.0, facts=facts, laya_p50_ms=None, laya_p95_ms=None,
               planner_latency_s=None, planner_tokens_per_s=None, planner_prompt_tokens=None,
               planner_response=None, screenshot_bytes=len(png))
    if not a.no_laya:
        out["laya_p50_ms"], out["laya_p95_ms"] = _laya(s, a.laya_calls)
    if not a.no_planner:
        from pimlo.planner_client import PlannerClient

        r = PlannerClient(s.planner_url, s.planner_model, s.bonsai_server_api_key, s.planner_timeout_s).complete_json(
            "You look at a game screen. Reply in JSON.", "What text is on screen?", png, PLAN_SCHEMA)
        out["planner_latency_s"] = r.latency_s
        # LM Studio sends no timings, so derive speed from the whole call (includes prompt processing).
        out["planner_tokens_per_s"] = r.tokens_per_s or (
            r.completion_tokens / r.latency_s if r.completion_tokens else None)
        out["planner_prompt_tokens"] = r.prompt_tokens
        out["planner_response"] = r.data
    out["rss_mb"] = resource.getrusage(resource.RUSAGE_SELF).ru_maxrss / 2**20  # bytes on macOS
    print(json.dumps(out))


if __name__ == "__main__":
    main()
