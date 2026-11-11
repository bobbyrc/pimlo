"""Measure how RAM changes between bot turns while a game is driven by a fixed press cycle.

Each turn holds one button for 8 frames, steps 60 idle frames, then snapshots RAM. Changed bytes
(after the NoiseFilter) are grouped into runs of consecutive addresses. Per turn: N changed bytes,
run count, run-length histogram, bytes in runs >= 8 and >= 16. Every 20th turn also records the
archive PNG size (history.frame_png, current) and a lossless PNG of the full frame (same palette
logic, no thumbnail). Turn 0 is the baseline snapshot; turns 1..N-1 are diffed.

Rerun (Genesis):
  uv run python docs/measurements/memdiff_runs.py --game PhantasyStarII-Genesis-v0 \
    --integration src/pimlo/games/phantasy_star_ii/integration/PhantasyStarII-Genesis-v0 \
    --rom "<extracted Phantasy Star II .md path>" --out <DIR> --turns 400
Rerun (Game Boy):
  uv run python docs/measurements/memdiff_runs.py --game PokemonRed-GameBoy \
    --integration src/pimlo/games/pokemon_red/integration/PokemonRed-GameBoy \
    --rom "$(uv run python -c 'from pimlo.config import load_settings; print(load_settings().rom_path)')" \
    --out <DIR> --turns 400

Writes only under --out: turns.jsonl, big_<turn>.npz / .png for the 3 largest-N turns, and work/
(the emulator's scratch integration folder). Never writes to the repo or the ROM directory.
"""

import argparse
import io
import json
from collections import deque
from pathlib import Path

import numpy as np
from PIL import Image

from pimlo.emulator import RetroEmulator
from pimlo.history import frame_png
from pimlo.memory import NoiseFilter, diff_memory, snapshot_memory

CYCLE = ["START", "START", "A", "DOWN", "A", "UP", "START", "C", "B", "RIGHT", "LEFT", "A", "DOWN", "DOWN", "A"]
BUCKETS = [("1", 1, 1), ("2", 2, 2), ("3-4", 3, 4), ("5-7", 5, 7), ("8-15", 8, 15),
           ("16-63", 16, 63), ("64-255", 64, 255), ("256+", 256, 10**12)]
BIG = 3          # how many largest-N turns to save
SAMPLE_EVERY = 20  # archive PNG sampling
SMALL_MAX = 80   # N threshold between "small" and "large" turns
HIST_KEYS = [b[0] for b in BUCKETS]


def bucket_of(length: int) -> str:
    return next(name for name, lo, hi in BUCKETS if lo <= length <= hi)


def runs_of(addrs: list[int]) -> list[tuple[int, int]]:
    """(start address, length) of maximal runs of consecutive integers; addrs must be sorted."""
    out, i = [], 0
    while i < len(addrs):
        j = i
        while j + 1 < len(addrs) and addrs[j + 1] == addrs[j] + 1:
            j += 1
        out.append((addrs[i], j - i + 1))
        i = j + 1
    return out


def full_png_size(frame: np.ndarray) -> int:
    """Same encoding as history.frame_png, but on the full frame (no thumbnail)."""
    h, w = frame.shape[:2]
    rgb = np.ascontiguousarray(frame[:, :, :3], dtype=np.uint8)
    colours, index = np.unique(rgb.reshape(-1, 3), axis=0, return_inverse=True)
    if len(colours) <= 256:
        im = Image.frombytes("P", (w, h), index.reshape(h, w).astype(np.uint8).tobytes())
        im.putpalette(colours.astype(np.uint8).tobytes())
    else:
        im = Image.frombytes("RGB", (w, h), rgb.tobytes())
    buf = io.BytesIO()
    im.save(buf, format="PNG", optimize=True)
    return len(buf.getvalue())


def turn_record(turn: int, button: str, addrs: list[int]) -> dict:
    runs = runs_of(addrs)
    hist_runs = dict.fromkeys(HIST_KEYS, 0)
    hist_bytes = dict.fromkeys(HIST_KEYS, 0)
    for _, length in runs:
        hist_runs[bucket_of(length)] += 1
        hist_bytes[bucket_of(length)] += length
    bytes_ge8 = sum(length for _, length in runs if length >= 8)
    bytes_ge16 = sum(length for _, length in runs if length >= 16)
    return {
        "turn": turn, "button": button, "N": len(addrs), "runs": len(runs),
        "runs_hist": hist_runs, "bytes_hist": hist_bytes,
        "bytes_ge8": bytes_ge8, "bytes_ge16": bytes_ge16,
        "runs_len1": hist_runs["1"], "runs_len2": hist_runs["2"],
        "runs_len3_4": hist_runs["3-4"], "runs_len5_7": hist_runs["5-7"],
        "bytes_lt8": len(addrs) - bytes_ge8,
    }


def med_max(values: list[float]) -> str:
    if not values:
        return "n/a"
    return f"median {np.median(values):g}, max {max(values):g}"


def main() -> None:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--game", required=True)
    ap.add_argument("--integration", required=True, type=Path)
    ap.add_argument("--rom", required=True, type=Path)
    ap.add_argument("--out", required=True, type=Path)
    ap.add_argument("--turns", type=int, default=400)
    args = ap.parse_args()
    out = args.out
    out.mkdir(parents=True, exist_ok=True)

    emu = RetroEmulator(args.game, args.integration, args.rom, out / "work")
    try:
        run(emu, args, out)
    finally:
        emu.close()


def run(emu: RetroEmulator, args: argparse.Namespace, out: Path) -> None:
    presses = [b for b in CYCLE if b in emu.buttons]
    if not presses:
        raise SystemExit(f"none of the cycle buttons exist in {emu.buttons}")
    regions = emu.platform.regions
    frame0 = emu.frame()
    H, W = frame0.shape[:2]

    recent: deque = deque(maxlen=20)  # snapshots of earlier turns, as the bot keeps them
    prev: dict | None = None
    top: list[tuple[int, int, dict]] = []  # (N, turn, payload) for the BIG largest-N turns
    records: list[dict] = []

    with (out / "turns.jsonl").open("w") as f:
        for turn in range(args.turns):
            button = presses[turn % len(presses)]
            for _ in range(8):
                emu.step(frozenset({button}))
            for _ in range(60):
                emu.step()
            cur = dict(snapshot_memory(emu.read_memory, regions))
            frame = np.array(emu.frame())  # copy: the core may reuse its buffer

            if prev is None:
                rec = {"turn": turn, "button": button, "N": None}
            else:
                noise = NoiseFilter()
                noise.observe(list(recent))
                changes = [c for c in diff_memory(prev, cur) if not noise.is_noise(c.address)]
                addrs = [c.address for c in changes]
                rec = turn_record(turn, button, addrs)
                if len(top) < BIG or len(addrs) > top[-1][0]:
                    keys = list(prev.keys())
                    payload = {
                        "addresses": np.array(keys, dtype=np.int64),
                        "before": np.array(list(prev.values()), dtype=np.uint8),
                        "after": np.array([cur[k] for k in keys], dtype=np.uint8),
                        "changed": np.array(addrs, dtype=np.int64),
                        "frame": frame,
                    }
                    top.append((len(addrs), turn, payload))
                    top.sort(key=lambda t: (-t[0], t[1]))
                    del top[BIG:]
                recent.append(prev)
            if turn % SAMPLE_EVERY == 0:
                rec["png_current"] = len(frame_png(frame))
                rec["png_full"] = full_png_size(frame)
            records.append(rec)
            f.write(json.dumps(rec) + "\n")
            prev = cur

    for n, turn, payload in top:
        np.savez_compressed(out / f"big_{turn}.npz", **payload)
        Image.fromarray(payload["frame"]).save(out / f"big_{turn}.png")

    summarise(records, H, W, args.turns)


def summarise(records: list[dict], H: int, W: int, turns: int) -> None:
    diffed = [r for r in records if r["N"] is not None]
    small = [r for r in diffed if r["N"] <= SMALL_MAX]
    large = [r for r in diffed if r["N"] > SMALL_MAX]
    small_nz = [r for r in small if r["N"] > 0]
    print(f"frame: {W} x {H} (width x height)")
    print(f"turns: {turns} (turn 0 is baseline; {len(diffed)} diffed turns)")
    print(f"N <= {SMALL_MAX}: {len(small)} turns; N > {SMALL_MAX}: {len(large)} turns; "
          f"max N: {max(r['N'] for r in diffed)}")
    print(f"\nTurns with N > {SMALL_MAX}:")
    print("turn  N  runs  bytes>=8  bytes>=16  runs_len1  runs_len2  runs_len3-4  runs_len5-7  bytes<8")
    for r in sorted(large, key=lambda r: r["turn"]):
        print(f"{r['turn']} {r['N']} {r['runs']} {r['bytes_ge8']} {r['bytes_ge16']} "
              f"{r['runs_len1']} {r['runs_len2']} {r['runs_len3_4']} {r['runs_len5_7']} {r['bytes_lt8']}")
    print(f"\nTurns with 0 < N <= {SMALL_MAX} ({len(small_nz)} turns), median / max:")
    for key in ["N", "runs", "bytes_ge8", "bytes_ge16", "runs_len1", "runs_len2",
                "runs_len3_4", "runs_len5_7", "bytes_lt8"]:
        print(f"  {key}: {med_max([r[key] for r in small_nz])}")
    print(f"  (turns with N == 0: {len(small) - len(small_nz)})")
    sampled = [r for r in records if "png_current" in r]
    print(f"\nArchive PNG bytes, {len(sampled)} sampled turns (every {SAMPLE_EVERY}th):")
    print(f"  current frame_png: {med_max([r['png_current'] for r in sampled])}")
    print(f"  full-frame PNG:    {med_max([r['png_full'] for r in sampled])}")


if __name__ == "__main__":
    main()
