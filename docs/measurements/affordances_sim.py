"""Simulate per-screen action memory on archived turns (see 2026-11-affordances.md).

For each pair of consecutive turns A and B in a run, it takes A's screen fingerprint, A's press
set (the whole sequence, hold lengths ignored, cut after 4 presses) and what B's screen showed
(new, other, changed or nothing). It then counts how often a memory keyed by screen and press set
would have offered a choice that was untried, repeated, or repeated with no effect.

    uv run python docs/measurements/affordances_sim.py RUN_DIR [RUN_DIR ...]

Each RUN_DIR holds that run's events.jsonl and the turns-*.jsonl archive segments. Every run
starts with its own empty state.
"""

import base64
import collections
import io
import sys
from pathlib import Path

import numpy as np
from PIL import Image

from pimlo.replay import build_turns, iter_events, iter_records, link
from pimlo.screens import FUZZY_BITS, fingerprint

MAX_KEY_PRESSES = 4  # a press set is cut after this many presses
LINE_OVERHEAD = 60  # rough characters for the prompt-line wording around the counts


def button_names(turns) -> set[str]:
    """Every button name in the run's turn `buttons` lists. Labels are split on "+" and wait
    labels are skipped. Only buttons seen in this run count, so the untried counts are a lower
    bound on the real button set."""
    names = set()
    for tu in turns:
        if tu.end is None or tu.end["kind"] != "turn":
            continue
        for label in tu.end.get("buttons") or []:
            if label.startswith("wait"):
                continue
            names.update(p for p in label.split("+") if p and not p.startswith("wait"))
    return names


def turn_rows(run_dir: Path):
    """One row per turn that has an archived frame: turn number, screen fingerprint, the
    turn's press labels and whether the screen changed since the previous turn."""
    turns = build_turns(iter_events(run_dir, [run_dir]))
    records = link(turns, iter_records([run_dir]))
    rows = []
    for tu in turns:
        rec = records.get(tu.n)
        if not rec or tu.end is None or tu.end["kind"] != "turn" or not rec["frame"].get("png"):
            continue
        png = base64.b64decode(rec["frame"]["png"])
        frame = np.asarray(Image.open(io.BytesIO(png)).convert("RGB"))
        rows.append(dict(
            n=tu.n,
            fp=fingerprint(frame),
            buttons=tu.end.get("buttons") or [],
            screen_changed=tu.start.get("screen_changed"),
        ))
    return turns, rows


class Screens:
    """Gives each screen fingerprint a screen id; fingerprints within FUZZY_BITS are one screen."""

    def __init__(self):
        self.reps: list[int] = []

    def match(self, fp: int) -> tuple[int, bool]:
        """The id of the screen fp belongs to, and whether it was just created."""
        best, best_dist = None, FUZZY_BITS + 1
        for i, rep in enumerate(self.reps):
            dist = (rep ^ fp).bit_count()
            if dist < best_dist:
                best, best_dist = i, dist
        if best is None:
            self.reps.append(fp)
            return len(self.reps) - 1, True
        return best, False


def simulate(run_dir: Path) -> None:
    """Run the simulation on one run and print its counters."""
    turns, rows = turn_rows(run_dir)
    buttons = button_names(turns)  # all buttons of this run, computed before the loop

    screens = Screens()
    seen = [(row,) + screens.match(row["fp"]) for row in rows]  # (row, screen id, is_new)

    # memory[screen id][press key] -> counter of outcomes
    memory = collections.defaultdict(lambda: collections.defaultdict(collections.Counter))
    counts = collections.Counter()
    line_lengths = []

    for (a, screen_a, _), (b, _screen_b, b_is_new) in zip(seen, seen[1:]):
        if b["n"] != a["n"] + 1 or not a["buttons"]:  # only consecutive turns with presses
            continue
        key = " then ".join(
            label if not label.startswith("wait") else "wait"
            for label in a["buttons"][:MAX_KEY_PRESSES]
        )
        if b_is_new:
            outcome = "new"  # the next screen was never seen in this run
        elif (a["fp"] ^ b["fp"]).bit_count() > FUZZY_BITS:
            outcome = "other"  # a different screen seen before
        else:
            outcome = "changed" if b["screen_changed"] else "nothing"  # same screen, exact pixels

        here = memory[screen_a]
        if here:  # this screen already has records in this run
            counts["seen_screen_with_records"] += 1
            tried = {t for k in here for t in k.replace("+", " then ").split(" then ")}
            untried = buttons - tried
            history = here.get(key)
            if history and set(history) == {"nothing"}:
                counts["repeat_only_nothing"] += 1  # this press set only ever did nothing here
                if untried:
                    counts["repeat_only_nothing_with_untried"] += 1
                if outcome != "nothing":
                    counts["repeat_only_nothing_then_did_something"] += 1
            if history and set(history) <= {"nothing", "changed"} and "changed" in history:
                counts["repeat_stay_on_screen_only"] += 1  # only ever kept it on this screen
            if not history:
                counts["chose_untried_key"] += 1  # this press set was never tried here
            line = "; ".join(
                f"{k} → " + ", ".join(f"{o} {n}×" for o, n in v.items())
                for k, v in list(here.items())[-8:]
            )
            line_lengths.append(len(line) + len(", ".join(sorted(untried))) + LINE_OVERHEAD)

        counts[outcome] += 1
        here[key][outcome] += 1

    pairs = sum(counts[o] for o in ("new", "other", "changed", "nothing"))
    print(run_dir.name, "pairs", pairs, "screens", len(screens.reps), dict(counts))
    if line_lengths:
        print(" line chars median", sorted(line_lengths)[len(line_lengths) // 2],
              "max", max(line_lengths))


def main(argv: list[str]) -> None:
    for arg in argv:
        simulate(Path(arg))


if __name__ == "__main__":
    main(sys.argv[1:])
