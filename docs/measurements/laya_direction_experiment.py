"""Laya quality experiment (design risk 2): 10 live-slot direction questions with known answers.

Run: uv run python docs/measurements/laya_direction_experiment.py
"""

from pimlo.config import load_settings
from pimlo.laya_client import Decider, LayaBudgetError

MOVES = {"UP": (0, -1), "DOWN": (0, 1), "LEFT": (-1, 0), "RIGHT": (1, 0)}
# (x, y, target x, target y); each has exactly one best direction on the larger axis gap.
CASES = [(5, 6, 9, 6), (9, 6, 5, 6), (5, 6, 5, 2), (5, 2, 5, 6), (3, 8, 3, 3),
         (12, 4, 7, 4), (2, 2, 8, 2), (6, 9, 6, 12), (10, 10, 4, 10), (7, 1, 7, 5)]


def options(x, y, tx, ty):
    out = {}
    for name, (dx, dy) in MOVES.items():
        nx, ny = x + dx, y + dy
        toward = abs(nx - tx) + abs(ny - ty) < abs(x - tx) + abs(y - ty)
        axis = f"x {x}→{nx}" if dx else f"y {y}→{ny}"
        out[name] = f"{axis} {'toward' if toward else 'away'}"
    return out


QUESTION = "Step toward the target?"


def main():
    d = Decider(load_settings().laya_bundle)
    d.choose("x 0 y 0 · target x 1 y 0", "Which way?", options(0, 0, 1, 0))  # warm-up
    right = 0
    for x, y, tx, ty in CASES:
        opts = options(x, y, tx, ty)
        best = next(n for n, (dx, dy) in MOVES.items() if abs(x + dx - tx) + abs(y + dy - ty) < abs(x - tx) + abs(y - ty))
        try:
            r = d.choose(f"x {x} y {y} · target x {tx} y {ty}", QUESTION, opts)
        except LayaBudgetError as e:
            print(f"CUT ({x},{y})->({tx},{ty}): {e}")
            continue
        ok = r.choice == best
        right += ok
        print(f"{'OK ' if ok else 'BAD'} ({x},{y})->({tx},{ty}) want {best} got {r.choice} "
              f"p={r.probs.get(r.choice, 0):.2f} low_conf={r.low_confidence} {r.latency_ms:.1f}ms")
    print(f"score {right}/{len(CASES)}")


if __name__ == "__main__":
    main()
