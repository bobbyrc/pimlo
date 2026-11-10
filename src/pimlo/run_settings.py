"""Per-run switches the owner flips on the admin page, kept in <run_dir>/settings.json and read on every turn.

Per run, so comparisons between runs stay clean. A missing or broken file means the defaults.
"""
import json, os, threading
from pathlib import Path

FILE = "settings.json"
DEFAULTS: dict[str, bool] = {"memory_diffs": True, "affordances": True, "rules_reminder": False, "goal_staleness": True,
                             "repeat_presses": True, "contradiction_marks": False, "affordance_untried_first": False,
                             "movement_summary": False, "forced_explore": False, "button_labels_note": False, "show_removed": False, "halve_keeps_start": False,
                             "facts_location": True, "facts_party": True, "facts_player_marker": True,
                             "facts_dwell": True, "facts_money": False, "facts_badges": False, "facts_battle": False}  # memory_diffs: the turn prompt lists the memory bytes that changed; affordances: the turn prompt shows what each set of presses did on this screen before; rules_reminder (off: no effect in a 10-vs-10 replay, docs/measurements/2026-11-focus-shift.md): on new screens the turn prompt quotes the brief's RULES; goal_staleness: after repeated stuck trips under one goal the turn prompt asks for a different goal; repeat_presses: presses may carry "repeat" (documented in the brief); off strips the brief paragraph and the bot runs each press once; contradiction_marks (off until a replay shows a benefit, docs/measurements/2026-11-evidence-over-belief.md): a notebook entry that names a button which did nothing on this screen 5+ times, and nothing else, is shown with a note; affordance_untried_first (off, same doc): the affordance line leads with untried buttons and counts, without naming, the press sets that only did nothing; movement_summary (off until a benchmark shows it helps play, docs/measurements/2026-11-dead-reckoning.md): the turn prompt says how far the view scrolled, in grid cells, over the last 10 turns and since the goal was set, measured from the frames; forced_explore (off, owner review required: can make choices the bot did not intend, docs/measurements/2026-11-forced-exploration.md): after every 4th turn in a row on one screen the harness taps one button not pressed on its own there during that stay; button_labels_note (off until measured): the brief says button names are only labels; show_removed (off until measured, docs/measurements/2026-11-notebook-wipe.md): under the notebook, the turn prompt lists the last 5 entries that left it, newest first; halve_keeps_start (off until measured, same doc): a stuck halving never lowers an entry below the 2 votes it started with; facts_<key> (owner ruling 2026-11-10): the turn prompt's "Game facts" block shows the game-supplied fact with that key (location, party, player_marker, money, badges, battle) or the time-in-area line (dwell); location, party, player_marker and dwell on, the rest off
_lock = threading.Lock()  # the admin server handles each request on its own thread


def load(run_dir: Path | None) -> dict[str, bool]:
    """The settings in effect: DEFAULTS, overlaid with each known key in the file whose value is a bool. Never raises."""
    out = dict(DEFAULTS)
    if run_dir is None:
        return out
    try:
        data = json.loads((run_dir / FILE).read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return out
    if isinstance(data, dict):
        out.update({k: v for k, v in data.items() if k in DEFAULTS and type(v) is bool})
    return out


def save(run_dir: Path, name: str, value: bool) -> dict[str, bool]:
    """Set one setting and return all of them. ValueError for an unknown name or a value that is not a bool."""
    if name not in DEFAULTS:
        raise ValueError(f"unknown setting {name!r}")
    if type(value) is not bool:
        raise ValueError(f"{name} must be true or false")
    with _lock:
        cur = load(run_dir)
        cur[name] = value
        path = run_dir / FILE
        tmp = path.with_name(path.name + ".tmp")
        tmp.write_text(json.dumps(cur), encoding="utf-8")
        os.replace(tmp, path)
    return cur
