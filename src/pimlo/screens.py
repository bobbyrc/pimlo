"""Screen memory: which screens the bot has seen, kept as 64-bit fingerprints, never pictures.

A fingerprint is a "difference hash": the screen is shrunk to a 9x8 grey grid and each bit records
whether a pixel is brighter than its left neighbour. Two screens count as the same when their
fingerprints differ in at most FUZZY_BITS bits, so a small sprite change does not make a screen new.
Nothing here knows about any game; the prompt texts come from the prompt registry.
"""

import json
import os
import re
from collections.abc import Iterable
from dataclasses import dataclass
from pathlib import Path

import numpy as np
from PIL import Image

from pimlo import prompts

FUZZY_BITS = 4  # fingerprints differing in at most this many of 64 bits are the same screen
RECENT_TURNS = 50  # window for "new screens in your last N turns"
MAX_SCREENS = 10000  # past this, the least recently seen screens are forgotten
VERSION = 1
_HEX16 = re.compile(r"[0-9a-f]{16}")


def fingerprint(frame: np.ndarray) -> int:
    """64-bit difference hash of an RGB frame (H×W×3 uint8): shrink to 9×8 grey, one bit per
    horizontal neighbour pair (is the right one brighter?), row-major, first bit most significant."""
    grey = frame.astype(np.float32).mean(axis=2)
    small = np.asarray(Image.fromarray(grey.astype(np.uint8)).resize((9, 8), Image.Resampling.BOX), dtype=np.int16)
    bits = (small[:, 1:] > small[:, :-1]).flatten()
    return int("".join("1" if b else "0" for b in bits), 2)


def nearest(keys: Iterable[int], fp: int) -> int | None:
    """The stored key that fp matches, or None. Normally: the key with the smallest Hamming distance to fp
    ((a ^ b).bit_count()) if that distance <= FUZZY_BITS (ties: the first key in iteration order).
    A near-blank fingerprint (at most FUZZY_BITS bits set: flat or faded screens, or screens with no
    left-to-right brightness rise, which all hash close to 0) matches only an identical key, and a
    near-blank stored key matches only an identical fp: otherwise every such screen would merge into one."""
    if fp.bit_count() <= FUZZY_BITS:
        return fp if any(key == fp for key in keys) else None
    best = None
    best_d = FUZZY_BITS + 1
    for key in keys:
        if key.bit_count() <= FUZZY_BITS:
            continue
        d = (key ^ fp).bit_count()
        if d < best_d:
            best, best_d = key, d
    return best


@dataclass
class _Screen:
    key: int
    count: int
    first_turn: int
    last_turn: int


@dataclass(frozen=True)
class Visit:
    new: bool  # never seen before
    seen_before: int  # visits before this one (0 when new)
    turns_ago: int | None  # turns since the previous visit (None when new)
    new_recent: int  # screens first seen in the last RECENT_TURNS turns, this one included


class ScreenMemory:
    def __init__(self, path: Path | None = None, max_screens: int = MAX_SCREENS) -> None:
        """Loads `path` if it exists. A missing, unreadable or malformed file starts empty and never
        raises (the bot runs unattended); `self.load_error` then holds a short reason, else None.
        path=None keeps everything in memory only."""
        self.path = path
        self.max_screens = max_screens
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
            raise ValueError("not a version 1 screen file")
        turn = data.get("turn")
        if not _is_count(turn):
            raise ValueError("bad turn count")
        screens: dict[int, _Screen] = {}
        for row in data.get("screens", []):
            if not isinstance(row, list) or len(row) != 4:
                raise ValueError("bad screen row")
            key, count, first, last = row
            if not isinstance(key, str) or not _HEX16.fullmatch(key):
                raise ValueError("bad fingerprint key")
            if not all(_is_count(x) for x in (count, first, last)):
                raise ValueError("bad screen counts")
            screens[int(key, 16)] = _Screen(int(key, 16), count, first, last)
        self.turn = turn
        self._screens = screens

    def visit(self, fp: int) -> Visit:
        """Count one turn's screen. self.turn += 1 first. Match = nearest(stored keys, fp).
        New screen: store _Screen(fp, 1, turn, turn). Seen: count += 1, turns_ago =
        turn - last_turn, then last_turn = turn. new_recent = number of stored screens with
        first_turn > turn - RECENT_TURNS. If more than max_screens are stored, drop the ones with the
        smallest last_turn until max_screens remain (never the one just visited)."""
        self.turn += 1
        best = nearest(self._screens, fp)
        if best is None:
            self._screens[fp] = _Screen(fp, 1, self.turn, self.turn)
            visit = Visit(True, 0, None, self._new_recent())
        else:
            s = self._screens[best]
            turns_ago = self.turn - s.last_turn
            seen_before = s.count
            s.count += 1
            s.last_turn = self.turn
            visit = Visit(False, seen_before, turns_ago, self._new_recent())
        self._forget(keep=best if best is not None else fp)
        return visit

    def _new_recent(self) -> int:
        return sum(1 for s in self._screens.values() if s.first_turn > self.turn - RECENT_TURNS)

    def _forget(self, keep: int) -> None:
        excess = len(self._screens) - self.max_screens
        if excess <= 0:
            return
        victims = sorted((s for s in self._screens.values() if s.key != keep), key=lambda s: s.last_turn)
        for s in victims[:excess]:
            del self._screens[s.key]

    def save(self) -> None:
        """Atomic: write <path>.tmp then os.replace. No-op when path is None. OSError propagates
        (the caller decides)."""
        if self.path is None:
            return
        data = {
            "version": VERSION,
            "turn": self.turn,
            "screens": [[f"{s.key:016x}", s.count, s.first_turn, s.last_turn] for s in self._screens.values()],
        }
        tmp = self.path.with_name(self.path.name + ".tmp")
        tmp.write_text(json.dumps(data), encoding="utf-8")
        os.replace(tmp, self.path)

    def __len__(self) -> int:
        return len(self._screens)


def _is_count(x: object) -> bool:
    return isinstance(x, int) and not isinstance(x, bool) and x >= 0


def prompt_line(v: Visit, texts: dict[str, str]) -> str:
    """The one prompt line for this turn's screen, from the registry texts."""
    if v.new:
        return prompts.fill(texts["turn_screen_new"], {"new": str(v.new_recent), "turns": str(RECENT_TURNS)})
    return prompts.fill(texts["turn_screen_seen"], {"seen": str(v.seen_before), "ago": str(v.turns_ago),
                                                    "new": str(v.new_recent), "turns": str(RECENT_TURNS)})
