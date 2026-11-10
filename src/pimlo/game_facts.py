"""Game facts for the turn prompt, written by the product from typed values a game plug-in supplies.

Owner ruling 2026-11-10: plain facts about the current state (never advice, milestones or what to do next), each
behind its own run setting facts_<key>, all off by default. The plug-in (the game's probe, result key "facts")
returns records of values, never sentences; this module writes every model-visible word, so the text stays the
same for every game. Names the game supplies (area, entity, stat and counter names) are shown only while
facts_names is on; otherwise neutral ids ("area 38", "entity 4", "stat 1", "counter 1").

Record shapes, at most one per key; anything malformed is dropped, never raised:
  {"key": "location", "area": int, "name": str?, "x": int, "y": int}
  {"key": "player_marker", "col": int, "row": int, "facing": "up" | "down" | "left" | "right"?}
  {"key": "entities", "entities": [{"id": int, "name": str?, "stats": [{"name": str?, "value": int, "max": int?}, ...]}, ...]}
  {"key": "counters", "counters": [{"name": str, "value": int}, ...]}
A game with no plug-in supplies no records: no block and no error. The dwell line (facts_dwell) is the product's
own: it counts turns since the plug-in's area id last changed (probe keys "area" and "xy"); with no plug-in there
is no area id and the line is left out.
"""

from collections import Counter, deque
from collections.abc import Mapping
from dataclasses import dataclass

from pimlo.prompts import fill

PREFIX = "facts_"  # run setting facts_<key> switches the fact with that key
DWELL = "dwell"  # the product's own fact line (facts_dwell)
NAMES = "names"  # run setting facts_names: show the names the game supplies instead of neutral ids
KEYS = ("location", "player_marker", "entities", "counters")  # the plug-in's record keys, in prompt order
WINDOW = 200  # turns of positions the dwell line counts
MAX_NAME, MAX_ENTITIES, MAX_STATS, MAX_COUNTERS = 40, 6, 8, 8
FACINGS = frozenset({"up", "down", "left", "right"})


def enabled(settings: Mapping[str, object]) -> frozenset[str]:
    """The fact keys whose run setting facts_<key> is on (not the names switch)."""
    return frozenset(k[len(PREFIX):] for k, v in settings.items()
                     if k.startswith(PREFIX) and k != PREFIX + NAMES and v is True)


def names_on(settings: Mapping[str, object]) -> bool:
    return settings.get(PREFIX + NAMES) is True


def _int(v: object) -> bool:
    return type(v) is int


def _name(v: object) -> str | None:
    if not isinstance(v, str):
        return None
    s = " ".join(v.split())[:MAX_NAME]
    return s or None


def _location(f: dict) -> dict | None:
    if not all(_int(f.get(k)) for k in ("area", "x", "y")):
        return None
    return {"area": f["area"], "x": f["x"], "y": f["y"], "name": _name(f.get("name"))}


def _player_marker(f: dict) -> dict | None:
    if not (_int(f.get("col")) and _int(f.get("row"))):
        return None
    facing = f.get("facing")
    return {"col": f["col"], "row": f["row"],
            "facing": facing if isinstance(facing, str) and facing in FACINGS else None}


def _stat(st: object) -> dict | None:
    if not (isinstance(st, dict) and _int(st.get("value"))):
        return None
    mx = st.get("max")
    return {"name": _name(st.get("name")), "value": st["value"], "max": mx if _int(mx) else None}


def _entities(f: dict) -> dict | None:
    if not isinstance(f.get("entities"), list):
        return None
    entities: list[dict] = []
    for e in f["entities"]:
        if not (isinstance(e, dict) and _int(e.get("id")) and isinstance(e.get("stats", []), list)):
            continue
        stats = [x for x in (_stat(st) for st in e.get("stats", [])) if x is not None][:MAX_STATS]
        entities.append({"id": e["id"], "name": _name(e.get("name")), "stats": stats})
        if len(entities) == MAX_ENTITIES:
            break
    return {"entities": entities}


def _counters(f: dict) -> dict | None:
    if not isinstance(f.get("counters"), list):
        return None
    counters: list[dict] = []
    for c in f["counters"]:
        if isinstance(c, dict) and _name(c.get("name")) and _int(c.get("value")):
            counters.append({"name": _name(c["name"]), "value": c["value"]})
            if len(counters) == MAX_COUNTERS:
                break
    return {"counters": counters}


_READERS = {"location": _location, "player_marker": _player_marker, "entities": _entities, "counters": _counters}


def clean(facts: object) -> dict[str, dict]:
    """The first well-formed record of each known key, normalised. Never raises."""
    out: dict[str, dict] = {}
    if not isinstance(facts, list):
        return out
    for f in facts:
        if not isinstance(f, dict) or f.get("key") not in _READERS or f["key"] in out:
            continue
        rec = _READERS[f["key"]](f)
        if rec is not None:
            out[f["key"]] = rec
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


def _entity_text(e: dict, names: bool) -> str:
    """ "entity 176 (stat 1: 5, stat 2: 20/20)"; with names, the game's own names, e.g. "Hero (speed: 5, energy:
    20/20)". A missing name falls back to its neutral id."""
    who = e["name"] if names and e["name"] else f"entity {e['id']}"
    stats = [f"{st['name'] if names and st['name'] else f'stat {n}'}: {st['value']}"
             + (f"/{st['max']}" if st["max"] is not None else "") for n, st in enumerate(e["stats"], 1)]
    return f"{who} ({', '.join(stats)})" if stats else who


def prompt_block(facts: object, dwell: DwellSummary | None, on: frozenset[str], names: bool,
                 texts: dict[str, str]) -> str | None:
    """The "Game facts" block: each game fact whose key is switched on, in KEYS order, then the dwell line when
    facts_dwell is on. None when there is nothing to show."""
    rec = clean(facts)
    lines: list[str] = []
    if "location" in on and "location" in rec:
        r = rec["location"]
        area = f"{r['name']} (area {r['area']})" if names and r["name"] else f"area {r['area']}"
        lines.append(fill(texts["turn_fact_location"], {"area": area, "x": str(r["x"]), "y": str(r["y"])}))
    if "player_marker" in on and "player_marker" in rec:
        r = rec["player_marker"]
        facing = f", facing {r['facing']}" if r["facing"] else ""
        lines.append(fill(texts["turn_fact_player_marker"],
                          {"col": str(r["col"]), "row": str(r["row"]), "facing": facing}))
    if "entities" in on and "entities" in rec:
        lines.append(fill(texts["turn_fact_entities"],
                          {"entities": "; ".join(_entity_text(e, names) for e in rec["entities"]["entities"]) or "none"}))
    if "counters" in on and "counters" in rec:
        for n, c in enumerate(rec["counters"]["counters"], 1):
            who = c["name"] if names else f"counter {n}"
            lines.append(fill(texts["turn_fact_counter"], {"name": who, "value": str(c["value"])}))
    if DWELL in on and dwell is not None:
        lines.append(dwell_line(dwell, texts["turn_fact_dwell"]))
    return fill(texts["turn_game_facts"], {"facts": "\n".join(lines)}) if lines else None
