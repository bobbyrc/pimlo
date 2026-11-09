"""Experiment 1b: can Bonsai discover which bytes are position by guessing, testing and checking?

Experiment tooling: the labelled map is used for scoring only, never in the prompt.
"""

import argparse
import gzip
import json
import re
import tempfile
import statistics
from pathlib import Path

from pimlo.buttons import Press
from pimlo.config import load_settings
from pimlo.discovery import Test, TestResult, confirmed, format_history, run_test
from pimlo.experiments.ram_naming import (
    AXIS_WORDS, CAP, make_masks, noise_filter, parse_address, press_steps, prompt_addresses, truth_from_data,
)
from pimlo.experiments.record import Recording
from pimlo.games.pokemon_red import INTEGRATION_DIR
from pimlo.memory import press_table
from pimlo.planner_client import PlannerClient, PlannerError

SYSTEM = (
    "You are learning to play an unknown video game by experimenting with its console's memory. "
    "You have not been told anything about the game. Reply in JSON."
)
INTRO = (
    "Below is a table of bytes that changed when buttons were pressed earlier (0 = unchanged; bytes that "
    "change on their own were removed). You can run one experiment per turn: choose a byte, a button to "
    "press, and the change you predict in that byte. After each experiment you will be told the actual "
    "change. Your goal is to discover what bytes mean. A belief counts as confirmed only after at least two "
    "of your predictions about the same byte held, using two different buttons."
)
OUTRO = "Choose your next experiment and list your current beliefs."
SCHEMA = {
    "type": "object",
    "properties": {
        "experiment": {"type": "object", "properties": {
            "address": {"type": "string"},
            "button": {"type": "string", "enum": ["UP", "DOWN", "LEFT", "RIGHT", "A", "B", "START", "SELECT"]},
            "predicted_change": {"type": "integer"}},
            "required": ["address", "button", "predicted_change"]},
        "beliefs": {"type": "array", "maxItems": 8, "items": {
            "type": "object",
            "properties": {"address": {"type": "string"}, "meaning": {"type": "string"}},
            "required": ["address", "meaning"]}},
    },
    "required": ["experiment", "beliefs"],
}


def build_user(table: str, history: str) -> str:
    return f"{INTRO}\n\nTable:\n{table}\n\nExperiments so far:\n{history or '(none)'}\n\n{OUTRO}"


def parse_answer(data: dict, masks: dict[str, int]) -> Test | None:
    """The model's experiment as a Test, or None if its address is unparseable or the press invalid."""
    try:
        e = data["experiment"]
        addr = parse_address(str(e["address"]), masks)
        if addr is None:
            return None
        return Test(addr, Press(frozenset({e["button"]}), 16, 16), int(e["predicted_change"]))
    except (KeyError, TypeError, ValueError):
        return None


def score_beliefs(beliefs: list[dict], truth: dict[str, int], masks: dict[str, int]) -> dict[str, bool]:
    """Per axis: the model's belief for the true address contains an axis word (confirmation checked separately)."""
    out = {axis: False for axis in truth}
    for b in beliefs:
        addr = parse_address(str(b.get("address", "")), masks)
        words = set(re.findall(r"\w+", str(b.get("meaning", "")).lower()))
        for axis, want in truth.items():
            if addr == want and words & AXIS_WORDS[axis]:
                out[axis] = True
    return out


def run_trial(emu, client, table, labels, masks, truth, rounds, reasoning="off", model_kw=None) -> dict:
    results: list[TestResult] = []
    log, beliefs, wasted, latencies = [], [], 0, []
    for n in range(rounds):
        user = build_user(table, format_history(results, labels))
        entry: dict = {"round": n + 1}
        try:
            r = client.complete_json(SYSTEM, user, None, SCHEMA, max_tokens=4096, reasoning=reasoning)
            latencies.append(r.latency_s)
            entry |= {"answer": r.data, "latency_s": r.latency_s}
            test = parse_answer(r.data, masks)
            beliefs = r.data.get("beliefs", beliefs)
        except PlannerError as e:
            entry["error"], test = str(e), None
        if test is None:
            wasted += 1
            entry["wasted"] = True
        else:
            try:
                res = run_test(emu, test)
            except ValueError as e:  # e.g. address outside mapped memory
                wasted += 1
                entry |= {"wasted": True, "error": str(e)}
            else:
                results.append(res)
                entry["result"] = {"actual": res.actual_delta, "held": res.held, "screen_changed": res.screen_changed}
        log.append(entry)
        if set(truth.values()) <= confirmed(results):
            break
    conf = confirmed(results)
    hits = {a: truth[a] in conf and v for a, v in score_beliefs(beliefs, truth, masks).items()}
    other = {f"0x{a:04X}": [b["meaning"] for b in beliefs if parse_address(str(b.get("address", "")), masks) == a]
             for a in conf - set(truth.values())}
    return {"rounds": log, "rounds_used": len(log), "wasted": wasted, "hits": hits, "results": results,
            "confirmed": sorted(f"0x{a:04X}" for a in conf), "other_confirmed": other,
            "final_beliefs": beliefs, "median_latency_s": statistics.median(latencies) if latencies else None}


def main(argv: list[str] | None = None) -> None:
    s = load_settings()
    ap = argparse.ArgumentParser(prog="pimlo.experiments.guess_test")
    ap.add_argument("--recording", type=Path, default=s.data_dir / "experiments" / "recording.json")
    ap.add_argument("--model", default=s.planner_model)
    ap.add_argument("--reasoning", choices=["on", "off"], default="off")
    ap.add_argument("--trials", type=int, default=3)
    ap.add_argument("--rounds", type=int, default=12)
    ap.add_argument("--masked", action="store_true")
    a = ap.parse_args(argv)
    from pimlo.emulator import RetroEmulator
    rec = Recording.load(a.recording)
    truth = truth_from_data()
    client = PlannerClient(s.planner_url, a.model, s.bonsai_server_api_key, 300.0)
    labels = make_masks(prompt_addresses(rec)) if a.masked else None
    masks = {v: k for k, v in labels.items()} if labels else {}
    table = press_table(press_steps(rec), noise_filter(rec), CAP, labels)
    variant = "masked" if a.masked else "raw"
    start = gzip.decompress((INTEGRATION_DIR / "start.state").read_bytes())  # experiment tooling only
    out_dir = s.data_dir / "experiments"
    with tempfile.TemporaryDirectory() as work:
        emu = RetroEmulator(s.game, INTEGRATION_DIR, s.rom_path, Path(work))
        try:
            for n in range(a.trials):
                emu.restore(start)
                out = run_trial(emu, client, table, labels, masks, truth, a.rounds, a.reasoning)
                out["results"] = [{"addr": f"0x{r.test.address:04X}", "buttons": sorted(r.test.press.buttons),
                                   "predicted": r.test.predicted_delta, "actual": r.actual_delta,
                                   "held": r.held, "screen_changed": r.screen_changed} for r in out["results"]]
                out |= {"model": a.model, "variant": variant, "trial": n, "reasoning": a.reasoning}
                (out_dir / f"guess_test-{a.model}-{variant}-{n}.json").write_text(json.dumps(out, indent=1))
                print(a.model, variant, n, out["hits"], "rounds", out["rounds_used"], "wasted", out["wasted"],
                      "confirmed", out["confirmed"], flush=True)
        finally:
            emu.close()


if __name__ == "__main__":
    main()
