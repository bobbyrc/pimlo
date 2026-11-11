"""A/B of PR A (one message, no streaming) against PR B (split messages, streaming) on captured live prompts.
Usage: uv run python docs/measurements/turn_speed_ab.py <capture_dir> <out_dir> [--per-arm N] [--gap-s S] [--base-url URL]
<capture_dir> holds numbered subdirs 0,1,2,... each with last_prompt.json and turn.png, captured from consecutive live turns.

Arm B runs first (all prompts), then arm A (same prompts, same order), so consecutive calls share
their stable prefix as in real turns. Before every call the live bot's turn latency on apple is
checked; if it has doubled over its baseline the run stops (exit 3) rather than add load blind.
"""

import argparse
import json
import statistics
import subprocess
import sys
import time
from collections import Counter
from pathlib import Path

from pimlo.config import load_settings
from pimlo.notebook import Notebook
from pimlo.planner_client import PlannerClient, PlannerError
from pimlo.brief import player_brief
from pimlo.slow_brain import _PressWatcher, parse, schema

from pimlo.platform import Platform
# The replayed runs played a Game Boy game: its core's buttons (old prompt order), frame rate, screen and readable memory.
GB = Platform(("A", "B", "SELECT", "START", "UP", "DOWN", "LEFT", "RIGHT"), 59.7275, 160, 144, ((0xC000, 0x2000), (0xFF80, 0x7F)))

APPLE_EVENTS = ".local/share/pimlo/runs/$(cat .local/share/pimlo/runs/current)/events.jsonl"
GUARD_FACTOR = 2.0


class Stop(Exception):
    """A guard tripped: stop calling, keep what was collected, exit 3."""


def split_sections(text: str) -> list[str]:
    nb = text.find("\n\nYour notebook:")
    rest = text.find("\n\nYour recent turns")
    if rest == -1:
        return [text]
    if nb == -1:  # no notebook section: the rest of the prompt is the first part
        return [text[:rest], text[rest + 2:]]
    return [text[:nb], text[nb + 2:rest], text[rest + 2:]]


def load_prompts(capture: Path, n: int) -> list[tuple[int, str, bytes]]:
    dirs = sorted((p for p in capture.iterdir() if p.is_dir() and p.name.isdigit()),
                  key=lambda p: int(p.name))
    out = []
    for d in dirs[:n]:
        text = json.loads((d / "last_prompt.json").read_text())["user"]
        out.append((int(d.name), text, (d / "turn.png").read_bytes()))
    return out


def live_latencies(events: str) -> tuple[float | None, list[tuple[float, float]]]:
    """Returns (newest event t, [(t, latency_s)] for turn events) from apple's events file."""
    out = subprocess.run(["ssh", "apple", f"tail -c 3000000 {events}"],
                         capture_output=True, text=True, timeout=30)
    if out.returncode != 0:
        raise RuntimeError(f"ssh exited {out.returncode}: {out.stderr.strip()[:200]}")
    newest, turns = None, []
    for line in out.stdout.splitlines():
        try:
            ev = json.loads(line)
        except ValueError:  # the first line of a byte-cut tail is usually partial
            continue
        t = ev.get("t")
        if not isinstance(t, (int, float)) or isinstance(t, bool):
            continue
        newest = t if newest is None else max(newest, t)
        lat = ev.get("latency_s")
        if ev.get("kind") == "turn" and isinstance(lat, (int, float)) and not isinstance(lat, bool):
            turns.append((t, lat))
    return newest, turns


def baseline_latency(events: str) -> float:
    try:
        newest, turns = live_latencies(events)
    except (RuntimeError, OSError, subprocess.SubprocessError) as e:
        print(f"WARNING: could not read apple's events: {e}")
        raise Stop("STOP: no live latency baseline; not calling blind") from e
    window = [lat for t, lat in turns if newest is not None and t >= newest - 3600]
    if not window:
        raise Stop("STOP: no turn latencies in the last 3600 s on apple; not calling blind")
    baseline = statistics.median(window)
    print(f"live baseline: median turn latency {baseline:.1f}s over {len(window)} turns (last 3600 s)")
    return baseline


def check_latency(events: str, baseline: float) -> None:
    try:
        _, turns = live_latencies(events)
    except (RuntimeError, OSError, subprocess.SubprocessError) as e:
        print(f"WARNING: could not read apple's events: {e}")
        raise Stop("STOP: live latency unreadable; not calling blind") from e
    newest_turns = sorted(turns)[-5:]
    if not newest_turns:
        raise Stop("STOP: no recent turn latencies on apple; not calling blind")
    recent = statistics.median(lat for _, lat in newest_turns)
    if recent > GUARD_FACTOR * baseline:
        raise Stop(f"STOP: live turn latency {recent:.1f}s > 2x baseline {baseline:.1f}s")


def call_once(client: PlannerClient, arm: str, i: int, text: str, png: bytes) -> dict:
    rec = {"arm": arm, "i": i, "t": time.time(), "ok": False, "error": None, "presses": None,
           "problems": None, "latency_s": None, "presses_at_s": None, "prompt_tokens": None,
           "completion_tokens": None, "out_chars": None, "data": None}
    t0 = time.monotonic()
    handed: list[float] = []  # filled once, when arm B's press array completes
    watcher = None
    if arm == "B":
        watcher = _PressWatcher(Notebook(platform=GB), GB, lambda _presses: handed.append(time.monotonic() - t0))
    try:
        if arm == "B":
            res = client.complete_json(player_brief(GB), split_sections(text), png, schema(GB.buttons),
                                       reasoning="off", on_partial=watcher.feed)
        else:
            res = client.complete_json(player_brief(GB), text, png, schema(GB.buttons), reasoning="off")
    except PlannerError as e:
        rec["error"] = str(e)
        return rec
    d = parse(res.data, Notebook(platform=GB), GB)
    rec |= {"ok": True, "presses": len(d.presses), "problems": d.problems,
            "latency_s": res.latency_s, "presses_at_s": handed[0] if handed else None,
            "prompt_tokens": res.prompt_tokens, "completion_tokens": res.completion_tokens,
            "out_chars": len(json.dumps(res.data)), "data": res.data}
    return rec


def _fmt(x, spec=".1f"):
    return "-" if x is None else format(x, spec)


def _median(xs):
    return statistics.median(xs) if xs else None


def print_summary(records: list[dict]) -> None:
    for arm in ("A", "B"):
        rs = [r for r in records if r["arm"] == arm]
        if not rs:
            print(f"arm {arm}: no calls")
            continue
        ok = [r for r in rs if r["ok"]]
        failures = [r for r in rs if not r["ok"] or r["problems"]]
        presses = [r["presses"] for r in ok]
        mean = statistics.mean(presses) if presses else None
        zero = sum(1 for p in presses if p == 0)
        hist = dict(sorted(Counter(presses).items()))
        print(f"arm {arm}: n={len(rs)} ok={len(ok)} parse_failures={len(failures)} "
              f"mean_presses={_fmt(mean, '.2f')} zero_press_replies={zero}/{len(ok)} "
              f"presses_hist={hist} "
              f"median_latency_s={_fmt(_median([r['latency_s'] for r in ok]))} "
              f"median_presses_at_s={_fmt(_median([r['presses_at_s'] for r in rs if r['presses_at_s'] is not None]))} "
              f"median_completion_tokens={_fmt(_median([r['completion_tokens'] for r in ok if r['completion_tokens'] is not None]), '.0f')}")


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description="A/B of one-message vs split-streaming planner calls.")
    ap.add_argument("capture_dir", type=Path)
    ap.add_argument("out_dir", type=Path)
    ap.add_argument("--per-arm", type=int, default=10)
    ap.add_argument("--gap-s", type=float, default=40.0)
    ap.add_argument("--base-url", default="http://100.64.0.1:1234")
    ap.add_argument("--apple-run-events", default=APPLE_EVENTS)
    ap.add_argument("--model", default="ternary-bonsai-2-9b")
    args = ap.parse_args(argv)

    key = load_settings().bonsai_server_api_key  # env first, then ~/.config/pimlo/secrets.env
    if not key:
        print("no BONSAI_SERVER_API_KEY in the environment or secrets.env", file=sys.stderr)
        return 2
    prompts = load_prompts(args.capture_dir, args.per_arm)
    for _, text, _ in prompts:
        assert "\n\n".join(split_sections(text)) == text, "split_sections lost or moved text"
    print(f"prompts: {len(prompts)}, arm B sections per prompt: "
          f"{[len(split_sections(t)) for _, t, _ in prompts]}")

    args.out_dir.mkdir(parents=True, exist_ok=True)
    results_path = args.out_dir / "ab_results.jsonl"
    client = PlannerClient(args.base_url, args.model, key, timeout_s=180.0)
    schedule = [("B", p) for p in prompts] + [("A", p) for p in prompts]
    records: list[dict] = []
    calls = 0
    code = 0
    try:
        baseline = baseline_latency(args.apple_run_events)
        with results_path.open("a") as out:
            for k, (arm, (i, text, png)) in enumerate(schedule):
                if k:
                    time.sleep(args.gap_s)
                check_latency(args.apple_run_events, baseline)
                rec = call_once(client, arm, i, text, png)
                calls += 1
                records.append(rec)
                out.write(json.dumps(rec) + "\n")
                out.flush()
                print(f"[{arm} {i}] ok={rec['ok']} presses={rec['presses']} "
                      f"latency={_fmt(rec['latency_s'])}s presses_at={_fmt(rec['presses_at_s'])}s "
                      f"problems={len(rec['problems'] or [])} error={rec['error']}")
    except Stop as e:
        print(e)
        code = 3
    print_summary(records)
    print(f"aspen calls made: {calls}")
    return code


if __name__ == "__main__":
    raise SystemExit(main())
