"""Game facts for the turn prompt: the game's own {key, label, value} lines, plus a generic time-in-area line.

Owner ruling 2026-11-10: plain facts about the current state (never advice, milestones or what to do next) may
reach the model, each behind its own run setting facts_<key>. Knows nothing about any game: the game's probe
supplies the fact text; this module filters it by the switches and adds the dwell line, computed per turn from
the probe's area id and x/y.
"""

from collections import Counter, deque
from collections.abc import Mapping
from dataclasses import dataclass

from pimlo.prompts import fill

PREFIX = "facts_"  # run setting facts_<key> switches the fact with that key
DWELL = "dwell"  # the product's own fact key; a game fact with this key is dropped
WINDOW = 200  # turns of positions the dwell line counts
MAX_LABEL, MAX_VALUE = 40, 160


def enabled(settings: Mapping[str, object]) -> frozenset[str]:
    """The fact keys whose run setting facts_<key> is on."""
    return frozenset(k[len(PREFIX):] for k, v in settings.items() if k.startswith(PREFIX) and v is True)


def clean(facts: object) -> list[tuple[str, str, str]]:
    """(key, label, value) for each well-formed game fact, whitespace collapsed and clipped. Never raises."""
    out: list[tuple[str, str, str]] = []
    if not isinstance(facts, (list, tuple)):
        return out
    for f in facts:
        if not isinstance(f, dict):
            continue
        key, label, value = f.get("key"), f.get("label"), f.get("value")
        if not (isinstance(key, str) and isinstance(label, str) and isinstance(value, str)) or key == DWELL:
            continue
        label, value = " ".join(label.split())[:MAX_LABEL], " ".join(value.split())[:MAX_VALUE]
        if key and label and value:
            out.append((key, label, value))
    return out


@dataclass(frozen=True)
class DwellSummary:
    seconds: float  # game time since the area last changed
    turns: int  # turns in this area so far
    window: int  # turns the position counts cover (at most WINDOW)
    positions: int  # distinct (x, y) over those turns
    x: int  # the most frequent position (first seen wins a tie)
    y: int
    count: int  # turns spent on it


class Dwell:
    """Per-turn positions in the current area. Kept in memory only: a restart starts it again."""

    def __init__(self, window: int = WINDOW) -> None:
        self._area: str | None = None
        self._since = self._last = 0.0
        self._turns = 0
        self._spots: deque[tuple[int, int]] = deque(maxlen=window)

    def add(self, t_s: float, area: str, x: int, y: int) -> None:
        if area != self._area:
            self._area, self._since, self._turns = area, t_s, 0
            self._spots.clear()
        self._last = t_s
        self._turns += 1
        self._spots.append((x, y))

    def summary(self) -> DwellSummary | None:
        if not self._spots:
            return None
        (x, y), count = Counter(self._spots).most_common(1)[0]
        return DwellSummary(max(0.0, self._last - self._since), self._turns, len(self._spots),
                            len(set(self._spots)), x, y, count)


def duration(seconds: float) -> str:
    m = int(seconds // 60)
    if m < 1:
        return "under a minute"
    if m < 60:
        return f"{m} min"
    return f"{m // 60} h {m % 60:02d} min"


def dwell_line(s: DwellSummary, template: str) -> str:
    return fill(template, {"time": duration(s.seconds), "turns": str(s.turns), "window": str(s.window),
                           "positions": str(s.positions), "x": str(s.x), "y": str(s.y), "count": str(s.count)})


def prompt_block(facts: object, dwell: DwellSummary | None, on: frozenset[str], texts: dict[str, str]) -> str | None:
    """The "Game facts" block: the game's facts whose key is switched on, in the game's order, then the dwell
    line when facts_dwell is on. None when there is nothing to show."""
    lines = [f"- {label}: {value}" for key, label, value in clean(facts) if key in on]
    if DWELL in on and dwell is not None:
        lines.append(dwell_line(dwell, texts["turn_fact_dwell"]))
    return fill(texts["turn_game_facts"], {"facts": "\n".join(lines)}) if lines else None
