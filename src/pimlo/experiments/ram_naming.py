"""Experiment 1: can Bonsai work out what unlabelled memory bytes mean from change diffs?

Experiment tooling: the labelled Pokemon map is used for scoring only, never in the prompt.
"""

import argparse
import json
import random
import re
from collections.abc import Iterable
from pathlib import Path

from pimlo.config import load_settings
from pimlo.experiments.record import Recording
from pimlo.games.pokemon_red import INTEGRATION_DIR
from pimlo.memory import NoiseFilter, press_rows, press_table
from pimlo.planner_client import PlannerClient, PlannerError

SYSTEM = (
    "You are learning to play an unknown video game by watching its console's memory. "
    "You have not been told anything about the game. Reply in JSON."
)
INTRO = (
    "Below is what changed in the console's memory. First, bytes that change on their own were removed "
    "(they changed while no button was pressed). "
    "Then a table: one line per byte that changed when buttons were pressed, showing its change "
    "under each press in order (0 = unchanged). Bytes that changed under every press were also removed."
)
OUTRO = "Which bytes do you think mean something, and what? Give at most 8 hypotheses, most confident first."
SCHEMA = {
    "type": "object",
    "properties": {"hypotheses": {"type": "array", "maxItems": 8, "items": {
        "type": "object",
        "properties": {
            "address": {"type": "string"}, "meaning": {"type": "string"},
            "confidence": {"type": "string", "enum": ["low", "medium", "high"]},
            "evidence": {"type": "string"},
        },
        "required": ["address", "meaning", "confidence", "evidence"],
    }}},
    "required": ["hypotheses"],
}
AXIS_WORDS = {
    "x": {"x", "horizontal", "left", "right", "column"},
    "y": {"y", "vertical", "up", "down", "row"},
}
CAP = 150


def press_steps(rec: Recording) -> list[tuple[str, dict[int, int], dict[int, int]]]:
    return [("+".join(sorted(s.press.buttons)), s.before, s.after) for s in rec.steps]


def noise_filter(rec: Recording) -> NoiseFilter:
    nf = NoiseFilter()
    nf.observe(rec.idle)
    return nf


def build_prompt(rec: Recording, labels: dict[int, str] | None) -> str:
    table = press_table(press_steps(rec), noise_filter(rec), CAP, labels)
    return "\n\n".join([INTRO, table, OUTRO])


def prompt_addresses(rec: Recording) -> set[int]:
    """Addresses that actually appear in the prompt's table (after the cap)."""
    return {a for a, _ in press_rows(press_steps(rec), noise_filter(rec))[:CAP]}


def make_masks(addresses: Iterable[int], seed: int = 7) -> dict[int, str]:
    addrs = sorted(set(addresses))
    return {a: f"m{n:04d}" for a, n in zip(addrs, random.Random(seed).sample(range(10000), len(addrs)))}


def parse_address(text: str, masks: dict[str, int]) -> int | None:
    t = text.strip().lower()
    if t in masks:
        return masks[t]
    if re.fullmatch(r"m\d{4}", t):
        return None
    if m := re.fullmatch(r"(?:0x|\$)([0-9a-f]{1,4})", t):
        return int(m[1], 16)
    if re.fullmatch(r"\d{5}", t):
        return int(t)
    if re.fullmatch(r"[0-9a-f]{4}", t):
        return int(t, 16)
    return None


def score(hypotheses: list[dict], truth: dict[str, int], masks: dict[str, int] | None = None) -> dict[str, bool]:
    out = {axis: False for axis in truth}
    for h in hypotheses:
        addr = parse_address(str(h.get("address", "")), masks or {})
        words = set(re.findall(r"\w+", str(h.get("meaning", "")).lower()))
        for axis, want in truth.items():
            if addr == want and words & AXIS_WORDS[axis]:
                out[axis] = True
    return out


def truth_from_data() -> dict[str, int]:
    d = json.loads((INTEGRATION_DIR / "data.json").read_text())["info"]
    return {"x": d["player_x"]["address"], "y": d["player_y"]["address"]}


def build_parser(s) -> argparse.ArgumentParser:
    ap = argparse.ArgumentParser(prog="pimlo.experiments.ram_naming")
    ap.add_argument("--recording", type=Path, default=s.data_dir / "experiments" / "recording.json")
    ap.add_argument("--trials", type=int, default=3)
    ap.add_argument("--model", default=s.planner_model)
    ap.add_argument("--reasoning", choices=["on", "off"], default="off")
    return ap


def main(argv: list[str] | None = None) -> None:
    s = load_settings()
    a = build_parser(s).parse_args(argv)
    rec = Recording.load(a.recording)
    truth = truth_from_data()
    client = PlannerClient(s.planner_url, a.model, s.bonsai_server_api_key, 600.0)
    n_rows = len(press_rows(press_steps(rec), noise_filter(rec)))
    print("table lines:", n_rows, "cut by cap:", max(0, n_rows - CAP))
    masks = make_masks(prompt_addresses(rec))
    out_dir = s.data_dir / "experiments"
    for variant, labels in (("raw", None), ("masked", masks)):
        prompt = build_prompt(rec, labels)
        token_map = {v: k for k, v in masks.items()} if labels else {}
        for n in range(a.trials):
            rec_out: dict = {"model": a.model, "reasoning": a.reasoning, "variant": variant, "trial": n}
            try:
                r = client.complete_json(SYSTEM, prompt, None, SCHEMA, max_tokens=32768, reasoning=a.reasoning)
                hyps = r.data.get("hypotheses", [])
                rec_out |= {"hypotheses": hyps, "hits": score(hyps, truth, token_map),
                            "latency_s": r.latency_s, "prompt_tokens": r.prompt_tokens,
                            "completion_tokens": r.completion_tokens}
            except PlannerError as e:
                rec_out |= {"error": str(e), "hits": {k: False for k in truth}}
            (out_dir / f"ram_naming-{a.model}-{variant}-{n}.json").write_text(json.dumps(rec_out, indent=1))
            print(a.model, variant, n, rec_out.get("hits"), rec_out.get("error", ""), rec_out.get("prompt_tokens"), rec_out.get("latency_s"))


if __name__ == "__main__":
    main()
