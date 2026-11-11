"""Replay a recorded bot run's button presses in the emulator and save the game's RAM per turn.

Reads the turn history (turns-*.jsonl and turns-*.jsonl.gz, merged and sorted by turn start time),
boots the game from power-on and replays each turn's presses at the run's real timing. Saves the
readable RAM at each turn start (S), 30 frames before it (I30) and 15 frames before it (I15), with
the idle-frame run length at each turn start, for offline tests of memory-noise filters.

Timing (frames at the core's fps): the interval from one turn start to the next is the gap, capped
at 10 s (4 s when the gap is longer or not positive). The model's latency comes first as idle frames.
A press holds its buttons for hold frames (default 8) then idles for wait frames (default 0); repeat
K runs it up to K times, each followed by settle idle frames (16 minus wait), and stops early when a
repetition leaves the screen unchanged. Then idle frames fill the gap, keeping the last 30 frames
for the I30, I15 and S snapshots. Routine presses cannot be replayed and are skipped, as are presses
with unknown buttons.

Limits: the replay starts from power-on with the run's presses at the run's timing; the game can
diverge from the live run, so this is bot-like data, not the live RAM.

Rerun:
  uv run python docs/measurements/memory_noise_sim.py --game PhantasyStarII-Genesis-v0 --integration src/pimlo/games/phantasy_star_ii/integration/PhantasyStarII-Genesis-v0 --rom /private/tmp/claude-501/-Users-you-orca-workspaces-pimlo-memory-noise/e0907e1f-3f77-4cdd-972e-fbaf05fb3c85/scratchpad/data/roms/phantasy_star_ii.md --history /private/tmp/claude-501/-Users-you-orca-workspaces-pimlo-memory-noise/e0907e1f-3f77-4cdd-972e-fbaf05fb3c85/scratchpad/data/ps2-ornith-qwen-2h-bench-20261111-010348/history --out /private/tmp/claude-501/-Users-you-orca-workspaces-pimlo-memory-noise/e0907e1f-3f77-4cdd-972e-fbaf05fb3c85/scratchpad/sim/ps2
  uv run python docs/measurements/memory_noise_sim.py --game PokemonRed-GameBoy --integration src/pimlo/games/pokemon_red/integration/PokemonRed-GameBoy --rom /Users/you/.local/share/pimlo/roms/pokemon_red.gb --history /private/tmp/claude-501/-Users-you-orca-workspaces-pimlo-memory-noise/e0907e1f-3f77-4cdd-972e-fbaf05fb3c85/scratchpad/data/pure-ornith-2h-bench-20261110-201030/history --out /private/tmp/claude-501/-Users-you-orca-workspaces-pimlo-memory-noise/e0907e1f-3f77-4cdd-972e-fbaf05fb3c85/scratchpad/sim/gb
"""

from __future__ import annotations

import argparse
import gzip
import json
import time
from pathlib import Path

import numpy as np

from pimlo.emulator import RetroEmulator

SETTLE = 30
REPEAT_SETTLE = 16
GAP_CAP_S = 10.0
GAP_DEFAULT_S = 4.0
DEFAULT_HOLD = 8
IDLE: frozenset[str] = frozenset()


def load_records(history: Path) -> tuple[list[dict], int]:
    """All turn records sorted by start time, and the count of lines that failed to parse."""
    records: list[dict] = []
    bad = 0
    files = sorted([*history.glob("turns-*.jsonl"), *history.glob("turns-*.jsonl.gz")])
    for path in files:
        opener = gzip.open if path.suffix == ".gz" else open
        with opener(path, "rt", encoding="utf-8") as f:
            for line in f:
                if not line.strip():
                    continue
                try:
                    rec = json.loads(line)
                    rec["t"] = float(rec["t"])
                except (ValueError, KeyError, TypeError):
                    bad += 1
                    continue
                records.append(rec)
    records.sort(key=lambda r: r["t"])
    return records, bad


def parse_presses(rec: dict, buttons: frozenset[str], counts: dict[str, int]) -> list[tuple]:
    """The replayable presses of one turn: ("idle", n) or ("press", names, hold, wait, repeat)."""
    answer = rec.get("answer")
    if not isinstance(answer, dict):
        return []
    ops: list[tuple] = []
    for item in answer.get("presses") or []:
        if not isinstance(item, dict):
            counts["unknown"] += 1
            continue
        if "routine" in item:
            counts["routine"] += 1
            continue
        if "buttons" not in item and "wait" in item:
            ops.append(("idle", int(item["wait"])))
            continue
        names = list(item.get("buttons") or [])
        if any(b not in buttons for b in names):
            counts["unknown"] += 1
            continue
        hold = int(item.get("hold", DEFAULT_HOLD))
        wait = int(item.get("wait", 0))
        repeat = max(1, int(item.get("repeat", 1)))
        ops.append(("press", names, hold, wait, repeat))
    return ops


def main() -> None:
    ap = argparse.ArgumentParser(description="Replay a bench run's presses and save RAM per turn.")
    ap.add_argument("--game", required=True)
    ap.add_argument("--integration", required=True, type=Path)
    ap.add_argument("--rom", required=True, type=Path)
    ap.add_argument("--history", required=True, type=Path, help="directory of turns-*.jsonl[.gz]")
    ap.add_argument("--out", required=True, type=Path)
    ap.add_argument("--max-turns", type=int, default=0, help="0 = all turns")
    args = ap.parse_args()

    records, bad_lines = load_records(args.history)
    if args.max_turns > 0:
        records = records[: args.max_turns]
    T = len(records)
    if T == 0:
        raise SystemExit(f"no turn records under {args.history}")
    args.out.mkdir(parents=True, exist_ok=True)

    emu = RetroEmulator(args.game, args.integration, args.rom, args.out / "work")
    try:
        fps = float(emu.fps)
        buttons = frozenset(emu.buttons)
        regions = emu.platform.regions
        addrs = np.concatenate([np.arange(s, s + n, dtype=np.int64) for s, n in regions])
        N = len(addrs)

        def ram() -> np.ndarray:
            return np.frombuffer(
                b"".join(emu.read_memory(s, n) for s, n in regions), dtype=np.uint8
            ).copy()

        S = np.empty((T, N), np.uint8)
        I30 = np.empty((T, N), np.uint8)
        I15 = np.empty((T, N), np.uint8)
        P = np.empty((T, N), np.uint8)
        think: list[int | None] = [None] * T
        idle_before = [0] * T
        pressed = [False] * T
        labels: list[list[str]] = [[] for _ in range(T)]
        frames = [0] * T
        counts = {"routine": 0, "unknown": 0}
        idle_run = 0
        total = 0
        held_seen = False

        def step(held: frozenset[str]) -> None:
            nonlocal idle_run, total, held_seen
            emu.step(held)
            total += 1
            if held:
                idle_run = 0
                held_seen = True
            else:
                idle_run += 1

        t0 = time.perf_counter()
        for i in range(T):
            S[i] = ram()  # turn-start memory
            idle_before[i] = idle_run
            if i == 0:
                I30[0] = S[0]
                I15[0] = S[0]
            if i % 200 == 0:
                print(f"turn {i}/{T} elapsed {time.perf_counter() - t0:.1f}s", flush=True)
            if i == T - 1:
                P[i] = S[i]
                break

            gap = records[i + 1]["t"] - records[i]["t"]
            if gap > GAP_CAP_S or gap <= 0:
                gap = GAP_DEFAULT_S
            F = round(gap * fps)
            start = total
            held_seen = False

            latency = float(records[i].get("latency_s") or 0)
            L = round(min(latency, gap) * fps)
            for _ in range(L):
                step(IDLE)
            P[i] = ram()  # after the think frames, before this turn's first press
            think[i] = L

            ran_labels: list[str] = []
            for op in parse_presses(records[i], buttons, counts):
                if op[0] == "idle":
                    for _ in range(op[1]):
                        step(IDLE)
                    ran_labels.append(f"wait {op[1]}")
                    continue
                _, names, hold, wait, repeat = op
                held = frozenset(names)
                ran = 1
                if repeat == 1:
                    for _ in range(hold):
                        step(held)
                    for _ in range(wait):
                        step(IDLE)
                else:
                    for k in range(1, repeat + 1):
                        ref = np.array(emu.frame())
                        for _ in range(hold):
                            step(held)
                        for _ in range(wait):
                            step(IDLE)
                        for _ in range(max(0, REPEAT_SETTLE - wait)):
                            step(IDLE)
                        ran = k
                        if k < repeat and np.array_equal(np.array(emu.frame()), ref):
                            break
                label = "+".join(names) if names else f"wait {hold + wait}"
                if repeat > 1:
                    label += f" x{ran}"
                ran_labels.append(label)

            R = max(F - (total - start), SETTLE)
            for _ in range(R - SETTLE):
                step(IDLE)
            I30[i + 1] = ram()
            for _ in range(15):
                step(IDLE)
            I15[i + 1] = ram()
            for _ in range(15):
                step(IDLE)

            frames[i + 1] = total - start
            pressed[i + 1] = held_seen
            labels[i + 1] = ran_labels
        wall = time.perf_counter() - t0

        np.savez_compressed(args.out / "ram.npz", addrs=addrs, S=S, I30=I30, I15=I15, P=P)
        with (args.out / "turns.jsonl").open("w") as f:
            for i in range(T):
                row = {
                    "i": i,
                    "t": records[i]["t"],
                    "pressed": pressed[i],
                    "labels": labels[i],
                    "idle_before": idle_before[i],
                    "frames": frames[i],
                    "think_frames_after": think[i],
                }
                f.write(json.dumps(row) + "\n")
        summary = {
            "turns": T,
            "fps": fps,
            "N": N,
            "skipped_routines": counts["routine"],
            "skipped_unknown": counts["unknown"],
            "bad_lines": bad_lines,
            "total_frames": total,
            "wall_s": round(wall, 1),
        }
        (args.out / "summary.json").write_text(json.dumps(summary, indent=2) + "\n")
        print(json.dumps(summary, indent=2))
    finally:
        emu.close()


if __name__ == "__main__":
    main()
