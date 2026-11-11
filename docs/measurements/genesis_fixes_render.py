"""Render the 2026-11-11 Genesis fixes against saved scene-change data, printing to stdout only.

For each saved scene change (ps2/ and gb/ under --data, from memdiff_runs.py) it compares the old
memory-diff list (first 80 changed bytes by address) with the new summary (memory.format_changes,
cap 80), prints the archive PNG sizes, prints the full turn_memory section before and after for one
Genesis scene change, and prints the image-size table for scale_for.

Rerun:
  uv run python docs/measurements/genesis_fixes_render.py --data <SCRATCH>/memdiff

Writes nothing. Reads only the npz, turns.jsonl is not needed.
"""

import argparse
from pathlib import Path

import numpy as np

from pimlo import prompts
from pimlo.history import frame_png
from pimlo.memory import ByteChange, format_changes
from pimlo.screen import scale_for

CAP = 80
FILES = {"ps2": 6, "gb": 4}  # subfolder -> hex digits in the address
SIZES = [(160, 144), (320, 224), (256, 224), (256, 240), (240, 160)]


def old_format(changes, cap, digits):
    """The formatter before the 2026-11-11 fix, copied here as the baseline."""
    ordered = sorted(changes, key=lambda c: c.address)
    lines = [f"0x{c.address:0{digits}X}: {c.old} → {c.new}" for c in ordered[:cap]]
    if len(ordered) > cap:
        lines.append(f"… and {len(ordered) - cap} more")
    return "\n".join(lines)


def load_changes(path: Path) -> tuple[list[ByteChange], np.ndarray]:
    z = np.load(path)
    addresses = z["addresses"].tolist()
    index = {a: i for i, a in enumerate(addresses)}
    before, after = z["before"], z["after"]
    changes = []
    for a in z["changed"].tolist():
        i = index[a]
        changes.append(ByteChange(a, int(before[i]), int(after[i])))
    return changes, z["frame"]


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--data", required=True, type=Path, help="memdiff dir containing ps2/ and gb/")
    args = ap.parse_args()

    ps2_six_first: tuple[list[ByteChange], np.ndarray] | None = None
    for sub, digits in FILES.items():
        for path in sorted((args.data / sub).glob("big_*.npz")):
            changes, frame = load_changes(path)
            old = old_format(changes, CAP, digits)
            new = format_changes(changes, cap=CAP, digits=digits)
            print(f"{sub}/{path.name}  N={len(changes)}")
            print(f"  old: {len(old.splitlines())} lines, {len(old)} chars")
            print(f"  new: {len(new.splitlines())} lines, {len(new)} chars")
            print(f"  archive PNG, full frame {frame.shape[1]}x{frame.shape[0]}: {len(frame_png(frame))} bytes")
            half = frame[::2, ::2].copy()
            print(f"  archive PNG, every 2nd pixel {half.shape[1]}x{half.shape[0]}: {len(frame_png(half))} bytes")
            if sub == "ps2" and path.name == "big_6.npz":
                ps2_six_first = (changes, frame)

    print()
    print("== full turn_memory section, ps2/big_6.npz, before ==")
    t = prompts.defaults()["turn_memory"]
    old6 = old_format(ps2_six_first[0], CAP, 6)
    print(prompts.fill(t, {"changes": old6}))
    print()
    print("== full turn_memory section, ps2/big_6.npz, after ==")
    new6 = format_changes(ps2_six_first[0], cap=CAP, digits=6)
    print(prompts.fill(t, {"changes": new6}))

    print()
    print("== image size per screen (old = x3; new = scale_for). Tokens = round(w*h/1024), estimated ==")
    print(f"{'screen':>10} {'old scale':>9} {'old image':>10} {'old tok':>8} {'new scale':>9} {'new image':>10} {'new tok':>8}")
    for w, h in SIZES:
        s = scale_for(w, h)
        ow, oh = 3 * w, 3 * h
        nw, nh = w * s, h * s
        print(
            f"{f'{w}x{h}':>10} {'x3':>9} {f'{ow}x{oh}':>10} {round(ow * oh / 1024):>8} "
            f"{f'x{s}':>9} {f'{nw}x{nh}':>10} {round(nw * nh / 1024):>8}"
        )


if __name__ == "__main__":
    main()
