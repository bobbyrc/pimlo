"""Per-run switches the owner flips on the admin page, kept in <run_dir>/settings.json and read on every turn (except emulator_service, read once at start).

Per run, so comparisons between runs stay clean. A missing or broken file means the defaults.
"""
import json, os, threading
from pathlib import Path

FILE = "settings.json"
DEFAULTS: dict[str, bool] = {"memory_diffs": True, "affordances": True, "goal_staleness": True,
                             "repeat_presses": True, "press_cap": False,
                             "movement_summary": False, "fixed_region": False, "press_outcomes": False, "press_locations": False,
                             "button_labels_note": False, "show_removed": False, "halve_keeps_start": False,
                             "facts_location": False, "facts_player_marker": False, "facts_entities": False,
                             "facts_counters": False, "facts_dwell": False, "facts_names": False, "thinking": False,
                             "thinking_escalated": False,
                             "before_after": False, "reflect": False, "screen_now": False,
                             "emulator_service": False}  # memory_diffs: the turn prompt lists the memory bytes that changed; affordances: the turn prompt shows what each set of presses did on this screen before; goal_staleness: after repeated stuck trips under one goal the turn prompt states how long the goal has held and how often the bot was stuck under it; repeat_presses: presses may carry "repeat" (documented in the brief); press_cap (off): a turn holds at most PRESS_CAP presses instead of 12, in the reply schema and the brief; off strips the brief paragraph and the bot runs each press once; movement_summary (off until a benchmark shows it helps play, docs/measurements/2026-11-dead-reckoning.md): the turn prompt says how far the view scrolled, in grid cells, over the last 10 turns and since the goal was set, measured from the frames; button_labels_note (off until measured): the brief says button names are only labels; show_removed (off until measured, docs/measurements/2026-11-notebook-wipe.md): under the notebook, the turn prompt lists the last 5 entries that left it, newest first; halve_keeps_start (off until measured, same doc): a stuck halving never lowers an entry below the 2 votes it started with; facts_<key> (owner ruling 2026-11-10, all off by default): the turn prompt's "Game facts" block shows the game plug-in's record with that key (location, player_marker, entities, counters) or the product's time-in-area line (dwell); facts_names shows the names the game supplies (areas, entities, stats, counters) in place of neutral ids such as "area 38"; press_outcomes (off until measured, docs/measurements/2026-11-ps2-bench.md): in the recent turns, each press is marked with whether the screen changed over it; press_locations (off, owner-approved 2026-11-12, docs/measurements/2026-11-input-effects.md): in the recent turns, each press is marked with the grid cells that changed over it; fixed_region (same approval): when the picture scrolled, a line names the grid cells that stayed in place; thinking_escalated (same approval): reasoning on only for escalated turns (stuck twice, or an operator message); with `thinking` on, every turn thinks; thinking (off until measured): the model reasons before it answers (reasoning on in the request); the reply limit rises from MAX_REPLY_TOKENS to THINKING_MAX_TOKENS because the server counts reasoning tokens against it; before_after (off until measured): each turn sends two images, the screen the model saw on its previous turn and the current screen, so it can see what its presses did; reflect (off until measured): every notebook.REFLECT_EVERY turns is a review turn by the escalation model: all recent turns are listed and the reply may hold only notebook operations, no presses; emulator_service (off until a 24-hour run passes, docs/measurements/2026-11-emulator-service.md): the emulator core runs in its own supervised process (pimlo.emulator_service); unlike the others it is read once at start, so a flip applies on the next restart
PRESS_CAP = 3  # presses a turn may hold while run setting press_cap is on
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
