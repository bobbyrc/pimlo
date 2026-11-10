"""Move-and-see repeat experiment: does "repeat a press until the screen stops changing" detect walls?

Run from the repo root (offline: no model server, no network, no realtime pacing):
    uv run python docs/measurements/move_and_see_repeat.py --out RESULTS.jsonl

For each saved state, direction and press shape, the emulator is restored and the same press is
repeated 10 times. After each repeat we record whether the player's (map, x, y) changed and whether
the screen is byte-identical to the previous repeat's screen. A second ("settled") pass waits 16
extra idle frames before each capture, to see whether the screen settles to an exact match.

Writes one JSONL row per repeat (variant "raw" or "settled") and prints tables A-D and the settled
confusion tables. Never writes under ~/.local/share/pimlo (the ROM is only read).
"""

import argparse
import gzip
import json
import statistics
import tempfile
from collections import Counter
from pathlib import Path

import numpy as np

from pimlo.emulator import RetroEmulator
from pimlo.games.pokemon_red import INTEGRATION_DIR
from pimlo.screens import fingerprint

ROM = Path.home() / ".local/share/pimlo/roms/pokemon_red.gb"
STATES = {
    "room": "/private/tmp/claude-501/-Users-you-orca-workspaces-pimlo-admin-redesign/9c51899d-a659-4cf4-b769-d35938f48336/scratchpad/data/work/PokemonRed-GameBoy/start.state",
    "room2": "/private/tmp/claude-501/-Users-you-orca-workspaces-pimlo-night-bench/f7e6e9d6-3211-49ce-9d18-d17c52b345ec/scratchpad/bench-control-data/runs/first-run-20261110-003012/snapshot-1794295552.state",
    "town": "/private/tmp/claude-501/-Users-you-orca-workspaces-pimlo-memory-tools/cf976956-f41e-4943-a603-b6ee274c3929/scratchpad/ev/snapshot-1794267835.state",
    "town2": "/private/tmp/claude-501/-Users-you-orca-workspaces-pimlo-av-sync/a207efeb-aa9f-45db-8163-7d12737a1d98/scratchpad/apple/snapshot-1794261174.state",
}
INDOOR = ("room", "room2")
OUTDOOR = ("town", "town2")
DIRS = ("LEFT", "RIGHT", "UP", "DOWN")
SHAPES = ((8, 0), (8, 8), (16, 0), (16, 8), (8, 16))  # (hold frames, wait frames)
REPEATS = 10
IDLE_FRAMES = 60
SETTLE_FRAMES = 16


def load_blob(path: str) -> bytes:
    raw = Path(path).read_bytes()
    try:
        return gzip.decompress(raw)
    except OSError:  # not gzip: a raw snapshot
        return raw


def pos_of(emu: RetroEmulator) -> tuple[int, int, int]:
    return (emu.ram("current_map"), emu.ram("player_x"), emu.ram("player_y"))


def run_combo(emu, blob, state, direction, hold, wait, variant):
    """One state x direction x shape: restore, idle, then REPEATS press/wait cycles."""
    emu.restore(blob)
    for _ in range(IDLE_FRAMES):
        emu.step()
    prev_frame = np.array(emu.frame(), copy=True)
    prev_pos = pos_of(emu)
    start_pos = prev_pos
    rows = []
    for k in range(1, REPEATS + 1):
        for _ in range(hold):
            emu.step(frozenset({direction}))
        for _ in range(wait):
            emu.step()
        if variant == "settled":
            for _ in range(SETTLE_FRAMES):
                emu.step()
        frame = np.array(emu.frame(), copy=True)
        pos = pos_of(emu)
        rows.append({
            "variant": variant, "state": state, "dir": direction, "hold": hold, "wait": wait, "k": k,
            "pos": list(pos), "prev_pos": list(prev_pos), "tiles": abs(pos[1] - prev_pos[1]) + abs(pos[2] - prev_pos[2]),
            "moved": pos != prev_pos,
            "exact_same": bool((frame == prev_frame).all()),
            "fp_bits": (fingerprint(frame) ^ fingerprint(prev_frame)).bit_count(),
        })
        prev_frame, prev_pos = frame, pos
    return rows, start_pos


def confusion(rows) -> Counter:
    c = Counter()
    for r in rows:
        c[(r["moved"], r["exact_same"])] += 1
    return c


def confusion_line(label: str, rows) -> str:
    c = confusion(rows)
    return (f"  {label:<26} n={len(rows):<5} moved&same(false stop)={c[(True, True)]:<5} "
            f"moved&!same={c[(True, False)]:<5} !moved&same(correct stop)={c[(False, True)]:<5} "
            f"!moved&!same(missed stop)={c[(False, False)]:<5}")


def shape_label(hold: int, wait: int) -> str:
    return f"hold{hold}/wait{wait}"


def print_confusion_tables(title: str, rows) -> None:
    print(f"\n{title}")
    print(confusion_line("ALL", rows))
    for hold, wait in SHAPES:
        sub = [r for r in rows if (r["hold"], r["wait"]) == (hold, wait)]
        print(confusion_line(shape_label(hold, wait), sub))
    print(confusion_line("indoor (room, room2)", [r for r in rows if r["state"] in INDOOR]))
    print(confusion_line("outdoor (town, town2)", [r for r in rows if r["state"] in OUTDOOR]))


def describe(values) -> str:
    if not values:
        return "n=0"
    return f"n={len(values):<5} min={min(values)} median={statistics.median(values)} max={max(values)}"


def print_table_a(raw) -> None:
    print("\nA. Average tiles moved per repeat, over repeats where the player moved (sum |dx|+|dy| / count moved)")
    print("   cell = average (number of moved repeats)")
    header = "state  " + "".join(f"{shape_label(h, w):>18}" for h, w in SHAPES)
    print("  " + header)
    for state in STATES:
        cells = []
        for hold, wait in SHAPES:
            moved = [r["tiles"] for r in raw if r["state"] == state and (r["hold"], r["wait"]) == (hold, wait) and r["moved"]]
            cell = f"{sum(moved) / len(moved):.2f} ({len(moved)})" if moved else "- (0)"
            cells.append(f"{cell:>18}")
        print(f"  {state:<6}" + "".join(cells))


def print_table_c(raw) -> None:
    print("\nC. fingerprint bit difference (64-bit difference hash, previous repeat vs this repeat)")
    not_moved = [r for r in raw if not r["moved"]]
    moved = [r for r in raw if r["moved"]]
    groups = [
        ("!moved (all)", not_moved),
        ("!moved & exact_same", [r for r in not_moved if r["exact_same"]]),
        ("!moved & !exact_same", [r for r in not_moved if not r["exact_same"]]),
        ("moved (all)", moved),
        ("moved & exact_same", [r for r in moved if r["exact_same"]]),
        ("moved & !exact_same", [r for r in moved if not r["exact_same"]]),
    ]
    for label, rows in groups:
        print(f"  {label:<22} {describe([r['fp_bits'] for r in rows])}")


def print_table_d(raw) -> None:
    print("\nD. First repeat turned without moving (k==1, !moved, !exact_same)")
    first = [r for r in raw if r["k"] == 1]
    turn_only = [r for r in first if not r["moved"] and not r["exact_same"]]
    print(f"  k==1 rows total: {len(first)}; !moved: {sum(not r['moved'] for r in first)}; "
          f"!moved & !exact_same: {len(turn_only)}")
    by_shape = Counter(shape_label(r["hold"], r["wait"]) for r in turn_only)
    print("  by shape: " + (", ".join(f"{k}={v}" for k, v in sorted(by_shape.items())) or "none"))
    by_state_dir = Counter(f"{r['state']}/{r['dir']}" for r in turn_only)
    print("  by state/dir: " + (", ".join(f"{k}={v}" for k, v in sorted(by_state_dir.items())) or "none"))


def print_settled_check(raw, settled) -> None:
    key = lambda r: (r["state"], r["dir"], r["hold"], r["wait"], r["k"])
    settled_by_key = {key(r): r for r in settled}
    missed = [r for r in raw if not r["moved"] and not r["exact_same"]]
    matched = [(r, settled_by_key[key(r)]) for r in missed if key(r) in settled_by_key]
    became_same = sum(s["exact_same"] for _, s in matched)
    became_moved = sum(s["moved"] and not s["exact_same"] for _, s in matched)
    still_missed = sum(not s["moved"] and not s["exact_same"] for _, s in matched)
    print("\nSettled check: raw !moved & !exact_same rows, looked up by (state, dir, shape, k) in the settled pass")
    print(f"  raw missed-stop rows: {len(missed)}; matched in settled: {len(matched)}")
    print(f"  settled exact_same=True: {became_same}; settled moved & !exact_same: {became_moved}; "
          f"settled !moved & !exact_same (still missed): {still_missed}")


def main() -> None:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--out", type=Path, required=True, help="JSONL file for every repeat row")
    args = ap.parse_args()

    blobs = {}
    for label, path in STATES.items():
        blobs[label] = load_blob(path)  # a missing state fails here, before any emulation

    rows, starts = [], {}
    with tempfile.TemporaryDirectory(prefix="move_and_see_repeat_") as tmp:
        emu = RetroEmulator("PokemonRed-GameBoy", INTEGRATION_DIR, ROM, Path(tmp))
        try:
            missing = {"current_map", "player_x", "player_y"} - set(emu.ram_names())
            assert not missing, f"RAM names missing: {sorted(missing)}"
            assert set(DIRS) <= set(emu.buttons), f"buttons: {emu.buttons}"
            for variant in ("raw", "settled"):
                for state, blob in blobs.items():
                    for direction in DIRS:
                        for hold, wait in SHAPES:
                            combo_rows, start = run_combo(emu, blob, state, direction, hold, wait, variant)
                            rows.extend(combo_rows)
                            starts.setdefault(state, start)
        finally:
            emu.close()

    args.out.parent.mkdir(parents=True, exist_ok=True)
    with args.out.open("w") as f:
        for r in rows:
            f.write(json.dumps(r) + "\n")
    print(f"wrote {len(rows)} rows to {args.out}")
    print("start positions (map, x, y) after 60 idle frames: "
          + ", ".join(f"{s}={starts[s]}" for s in STATES))

    raw = [r for r in rows if r["variant"] == "raw"]
    settled = [r for r in rows if r["variant"] == "settled"]
    print_table_a(raw)
    print_confusion_tables("B. Confusion, raw pass", raw)
    print_table_c(raw)
    print_table_d(raw)
    print_confusion_tables("B (settled). Confusion, settled pass (16 extra idle frames before each capture)", settled)
    print_settled_check(raw, settled)

    odd = [r for r in rows if r["moved"] and r["tiles"] == 0]
    map_changes = [r for r in rows if r["pos"][0] != r["prev_pos"][0]]
    print(f"\nodd: moved with 0 tiles change (map change or same x,y): {len(odd)}; "
          f"rows where the map id changed: {len(map_changes)}")


if __name__ == "__main__":
    main()
