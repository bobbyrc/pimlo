"""Action memory: for each screen the bot has seen (by 64-bit fingerprint, as in screens.py), what
each set of presses made on it led to, counted over the run. Nothing here knows about any game."""

import json
import os
import re
from collections.abc import Iterable, Sequence
from dataclasses import dataclass
from pathlib import Path

from pimlo import prompts
from pimlo.screens import FUZZY_BITS, nearest

VERSION = 1  # file rows are [fingerprint, last_turn, action rows, sorted pressed buttons]
MAX_SCREENS = 5000  # past this, the least recently used screens are forgotten
MAX_ACTIONS = 16  # per screen; past this, its least recently used press set is forgotten
MAX_KEY_PRESSES = 4  # a press set longer than this is cut to its first 4 presses
SHOW_ACTIONS = 8  # press sets shown in the prompt line, most recent first
MARK_MIN = 5  # a button that did nothing this many times on a screen, and nothing else ever, contradicts an entry naming it
OUTCOMES = ("new", "other", "changed", "nothing")
OUTCOME_WORDS = {
    "new": "a new screen",
    "other": "another screen seen before",
    "changed": "same screen, something changed",
    "nothing": "nothing changed",
}
_HEX16 = re.compile(r"[0-9a-f]{16}")


def action_key(labels: Sequence[str]) -> str | None:
    """The record key for one turn's presses. `labels` are buttons.label() strings in press order
    ("A", "A+B", "wait 30"). Empty -> None (nothing to record). Every label starting with "wait"
    becomes "wait". Joined with " then ". More than MAX_KEY_PRESSES labels -> the first
    MAX_KEY_PRESSES joined, plus " then …" (the single character U+2026)."""
    if not labels:
        return None
    parts = ["wait" if label.startswith("wait") else label for label in labels]
    if len(parts) > MAX_KEY_PRESSES:
        return " then ".join(parts[:MAX_KEY_PRESSES]) + " then …"
    return " then ".join(parts)


def pressed_buttons(labels: Sequence[str]) -> set[str]:
    """Every button in a turn's press labels ("A", "A+B"; labels starting with "wait" press nothing)."""
    return {b for label in labels if not label.startswith("wait") for b in label.split("+") if b}


def outcome(before_fp: int, after_fp: int, after_new: bool, exact_changed: bool) -> str:
    """What one turn's presses led to: "new" if after_new (the next screen was never seen before);
    else "other" if (before_fp ^ after_fp).bit_count() > FUZZY_BITS; else "changed" if
    exact_changed (the pixels differ at all); else "nothing"."""
    if after_new:
        return "new"
    if (before_fp ^ after_fp).bit_count() > FUZZY_BITS:
        return "other"
    return "changed" if exact_changed else "nothing"


@dataclass
class ActionStats:
    key: str
    counts: dict[str, int]  # always has all four OUTCOMES keys
    last_turn: int


@dataclass
class _Screen:
    key: int
    last_turn: int
    actions: dict[str, ActionStats]
    pressed: set[str]  # every button ever pressed on this screen; never evicted with its press sets


class Affordances:
    def __init__(self, path: Path | None = None, max_screens: int = MAX_SCREENS,
                 max_actions: int = MAX_ACTIONS) -> None:
        """Loads `path` if it exists. Missing file: start empty, load_error None. Unreadable or
        malformed file: start empty (turn 0, no screens) and set self.load_error to a short reason
        like screens.py does; never raise. path=None keeps everything in memory only."""
        self.path = path
        self.max_screens = max_screens
        self.max_actions = max_actions
        self.turn = 0
        self.load_error: str | None = None
        self._screens: dict[int, _Screen] = {}
        if path is None:
            return
        try:
            self._load(json.loads(path.read_text(encoding="utf-8")))
        except FileNotFoundError:
            pass  # first run: start empty
        except (OSError, ValueError, TypeError, KeyError) as e:
            self.turn = 0
            self._screens = {}
            self.load_error = f"could not load {path.name}: {e}" if str(e) else f"could not load {path.name}"

    def _load(self, data: object) -> None:
        if not isinstance(data, dict) or data.get("version") != VERSION:
            raise ValueError("not a version 1 affordance file")
        turn = data.get("turn")
        if not _is_count(turn):
            raise ValueError("bad turn count")
        rows = data.get("screens")
        if not isinstance(rows, list):
            raise ValueError("bad screens list")
        screens: dict[int, _Screen] = {}
        for row in rows:
            if not isinstance(row, list) or len(row) != 4:
                raise ValueError("bad screen row")
            key, last_turn, action_rows, pressed = row
            if not isinstance(key, str) or not _HEX16.fullmatch(key):
                raise ValueError("bad fingerprint key")
            if not _is_count(last_turn) or not isinstance(action_rows, list):
                raise ValueError("bad screen row")
            if not isinstance(pressed, list) or not all(isinstance(b, str) and b for b in pressed):
                raise ValueError("bad pressed list")
            actions: dict[str, ActionStats] = {}
            for arow in action_rows:
                if not isinstance(arow, list) or len(arow) != 6:
                    raise ValueError("bad action row")
                akey, *nums = arow
                if not isinstance(akey, str) or not akey or not all(_is_count(x) for x in nums):
                    raise ValueError("bad action row")
                actions[akey] = ActionStats(akey, dict(zip(OUTCOMES, nums[:4])), nums[4])
            screens[int(key, 16)] = _Screen(int(key, 16), last_turn, actions, set(pressed))
        self.turn = turn
        self._screens = screens

    def _nearest(self, fp: int) -> int | None:
        return nearest(self._screens, fp)

    def record(self, before_fp: int, key: str, result: str, pressed: Iterable[str] = ()) -> None:
        """Count that press set `key` made on screen `before_fp` led to `result`, and add `pressed`
        (the buttons of that press set, see pressed_buttons) to the screen's pressed set.
        Raises ValueError if result not in OUTCOMES (programmer error, not model output).
        Steps: self.turn += 1. Find the stored screen screens.nearest picks for before_fp. If none,
        store a new screen under before_fp. Set that screen's last_turn = self.turn. Add `pressed`
        to its pressed set. Get or create its ActionStats for key (new: all four counts 0);
        counts[result] += 1; last_turn = self.turn.
        If the screen now has more than max_actions keys, drop the ones with the smallest last_turn
        (never `key`) until max_actions remain. If more than max_screens screens are stored, drop
        the ones with the smallest last_turn (never this one) until max_screens remain."""
        if result not in OUTCOMES:
            raise ValueError(f"unknown outcome {result!r}")
        self.turn += 1
        screen_key = self._nearest(before_fp)
        if screen_key is None:
            screen_key = before_fp
            self._screens[screen_key] = _Screen(screen_key, 0, {}, set())
        screen = self._screens[screen_key]
        screen.last_turn = self.turn
        screen.pressed.update(pressed)
        stats = screen.actions.get(key) or ActionStats(key, dict.fromkeys(OUTCOMES, 0), 0)
        stats.counts[result] += 1
        stats.last_turn = self.turn
        screen.actions[key] = stats
        excess = len(screen.actions) - self.max_actions
        if excess > 0:
            victims = sorted((a for a in screen.actions.values() if a.key != key), key=lambda a: a.last_turn)
            for a in victims[:excess]:
                del screen.actions[a.key]
        excess = len(self._screens) - self.max_screens
        if excess > 0:
            victims = sorted((s for s in self._screens.values() if s.key != screen_key), key=lambda s: s.last_turn)
            for s in victims[:excess]:
                del self._screens[s.key]

    def lookup(self, fp: int) -> list[ActionStats]:
        """The press sets recorded on the stored screen nearest fp (same matching as record), most
        recent first (last_turn descending). [] when no stored screen is within FUZZY_BITS.
        Returns copies: mutating them must not change the store. Does not change self.turn."""
        screen_key = self._nearest(fp)
        if screen_key is None:
            return []
        acts = sorted(self._screens[screen_key].actions.values(), key=lambda a: a.last_turn, reverse=True)
        return [ActionStats(a.key, dict(a.counts), a.last_turn) for a in acts]

    def pressed(self, fp: int) -> set[str]:
        """A copy of the buttons ever pressed on the stored screen nearest fp (same matching as
        lookup); empty set when none. Unlike lookup, never shrinks when press sets are evicted."""
        screen_key = self._nearest(fp)
        return set() if screen_key is None else set(self._screens[screen_key].pressed)

    def save(self) -> None:
        """Atomic: write <path>.tmp then os.replace. No-op when path is None. OSError propagates."""
        if self.path is None:
            return
        data = {
            "version": VERSION,
            "turn": self.turn,
            "screens": [
                [f"{s.key:016x}", s.last_turn,
                 [[a.key, *(a.counts[o] for o in OUTCOMES), a.last_turn] for a in s.actions.values()],
                 sorted(s.pressed)]
                for s in self._screens.values()
            ],
        }
        tmp = self.path.with_name(self.path.name + ".tmp")
        tmp.write_text(json.dumps(data), encoding="utf-8")
        os.replace(tmp, self.path)

    def __len__(self) -> int:
        """Number of stored screens."""
        return len(self._screens)


def _is_count(x: object) -> bool:
    return isinstance(x, int) and not isinstance(x, bool) and x >= 0


def _action_text(s: ActionStats) -> str:
    return f"{s.key} → " + ", ".join(f"{OUTCOME_WORDS[o]} {s.counts[o]}×" for o in OUTCOMES if s.counts[o])


def _untried(stats: Sequence[ActionStats], buttons: Sequence[str]) -> str:
    """The buttons, in the given order, that no stat tried ALONE. A button counts as tried when some
    stat's key (not cut to MAX_KEY_PRESSES, i.e. not ending in " then …") holds that button and no other
    button, so "UP then SELECT" tries neither: a button that only rode along with a useful one looks
    useful (night-bench ARM3 menu: "UP then SELECT" changed the screen 28×, SELECT alone did nothing 70×).
    A key's buttons: split it on " then ", split each part on "+", ignore the parts "wait" and "".
    Text = ", ".join(those) or "none"."""
    tried = set()
    for s in stats:
        if s.key.endswith("…"):
            continue
        held = {b for part in s.key.split(" then ") for b in part.split("+") if b not in ("wait", "")}
        if len(held) == 1:
            tried |= held
    return ", ".join(b for b in buttons if b not in tried) or "none"


def prompt_line(stats: Sequence[ActionStats], buttons: Sequence[str], template: str) -> str | None:
    """The one prompt line for this turn's screen, or None when stats is empty.
    actions = "; ".join over the first SHOW_ACTIONS stats (in the given order) of _action_text(s).
    untried = _untried(stats, buttons)."""
    if not stats:
        return None
    actions = "; ".join(_action_text(s) for s in stats[:SHOW_ACTIONS])
    return prompts.fill(template, {"actions": actions, "untried": _untried(stats, buttons)})


def _worked(s: ActionStats) -> bool:
    return bool(s.counts["new"] or s.counts["other"] or s.counts["changed"])


def prompt_line_untried_first(stats: Sequence[ActionStats], buttons: Sequence[str], template: str) -> str | None:
    """The affordance line worded so the press sets that only ever did nothing are counted, not named
    (naming a button can prime a small model to press it again). None when stats is empty.
    untried = as in prompt_line (_untried). worked = the stats (given order) with any "new", "other" or
    "changed" count; actions = "; ".join over the first SHOW_ACTIONS of them, formatted exactly as in
    prompt_line (all non-zero outcomes, including "nothing changed"), or "none". nothing = str(number of
    stats, over ALL stats, whose only non-zero outcome is "nothing")."""
    if not stats:
        return None
    worked = [s for s in stats if _worked(s)]
    actions = "; ".join(_action_text(s) for s in worked[:SHOW_ACTIONS]) or "none"
    nothing = sum(1 for s in stats if s.counts["nothing"] and not _worked(s))
    return prompts.fill(template, {"untried": _untried(stats, buttons), "actions": actions,
                                   "nothing": str(nothing)})


def contradicted(stats: Sequence[ActionStats], buttons: Sequence[str], n: int = MARK_MIN) -> dict[str, int]:
    """Buttons whose single-button press set on this screen (a stat whose key is exactly the button name,
    e.g. "SELECT") led to "nothing" at least n times and never to "new", "other" or "changed":
    {button: its nothing count}, with keys in `buttons` order. Combination keys ("A+B", "A then B") never
    count."""
    by_key = {s.key: s for s in stats}
    out: dict[str, int] = {}
    for b in buttons:
        s = by_key.get(b)
        if s is not None and s.counts["nothing"] >= n and not _worked(s):
            out[b] = s.counts["nothing"]
    return out
