"""The bot's notebook: beliefs, lessons, places, a goal, routines, named memory values, a fast question.

An LLM edits it through structured ops; every op is validated and a bad one is rejected with a
short reason (fed back to the model), never raised. Knows nothing about any game.
"""

import collections
import json
import math
import os
import re
from collections.abc import Mapping, Sequence
from dataclasses import asdict, dataclass
from pathlib import Path

from pimlo.buttons import Press, describe
from pimlo.fast_brain import _SLOT, FastQuestion, TemplateError, fill
from pimlo.memory import REGIONS

BUTTONS = ("A", "B", "SELECT", "START", "UP", "DOWN", "LEFT", "RIGHT")
KINDS = {"belief": "b", "lesson": "l", "place": "p"}
MAX_PRESSES = 12
MAX_ROUTINES = 8  # a new name past this drops the oldest; enforce_cap cannot trim these
MAX_NAMED = 24
GOAL_MAX = 200
VOTE_CAP = 20  # a wrong belief must be voteable out, so votes never grow past this
START_VOTES = 2  # votes a new entry starts with
DEDUPE = 0.75  # word-set Jaccard at or above this, same kind, and no differing number or button
TOPIC = 0.45  # char-trigram cosine at or above this, same kind: one topic; edit the entry instead of adding a copy
_BUTTON_WORDS = frozenset(b.lower() for b in BUTTONS)
_NAME = re.compile(r"[a-z_][a-z0-9_]*")
_HEX = re.compile(r"[0-9a-fA-F]{1,4}")
MAX_ADDS = 2  # new entries per apply() call; duplicate adds do not count
PROTECTED = 5  # the newest entries enforce_cap keeps while any older one remains
TOMBSTONES = 32  # removed entries remembered, so a vote or edit on a gone id gets a useful answer
REMOVED_SHOWN = 5  # removed entries the show_removed switch lists under the notebook
HALVE_EVERY = 100  # halve_votes() acts at most once per this many apply() calls (turns)
REPEAT_TURNS = 100  # an add on the same topic as an entry voted out this recently gets a reminder
_ID_IN_TEXT = re.compile(r"\b[blp]\d+\b")  # an entry id cited inside text or evidence; used for feedback only, never to refuse
_ID = re.compile(r"([blp])(\d+)")
_ECHO = re.compile(r"^\s*[blp]\d+\s*\[\d+\]\s*[:\-–—]?\s*")  # the render prefix "p6 [2] " copied into text
_QUOTED = re.compile(r"(?<![A-Za-z])'[^']*'(?![A-Za-z])|\"[^\"]*\"")  # on-screen text in quotes may hold '?'
_THINKING = (  # (pattern, what to quote in feedback); matched case-insensitively outside quotes
    (re.compile(r"\?"), "?"),
    (re.compile(r"(?:^|[.!?;]\s+|[—–]\s*)[\"'(]*wait\s*(?:[—–!:-]|,(?!\s*then\b)|\.{2,}|…)", re.IGNORECASE), "wait"),
    (re.compile(r"\blet me\b", re.IGNORECASE), "let me"),
    (re.compile(r"\bmaybe i should\b", re.IGNORECASE), "maybe I should"),
)


def _tokens(text: str) -> set[str]:
    return set(re.findall(r"[a-z0-9]+", text.lower()))


def _similar(a: str, b: str) -> float:
    wa, wb = _tokens(a), _tokens(b)
    return len(wa & wb) / len(wa | wb) if wa | wb else 0.0


def _is_duplicate(a: str, b: str) -> bool:
    """Same fact up to filler words: 'Door 1' vs 'Door 2' or 'Press A' vs 'Press B' are new facts."""
    if _similar(a, b) < DEDUPE:
        return False
    return not any(t in _BUTTON_WORDS or any(c.isdigit() for c in t) for t in _tokens(a) ^ _tokens(b))


def _trigrams(text: str) -> collections.Counter:
    n = " ".join(re.findall(r"[a-z0-9]+", text.lower()))
    return collections.Counter(n[i:i + 3] for i in range(len(n) - 2))


def _topic_similarity(a: str, b: str) -> float:
    """Cosine of character-trigram counts: catches rewordings that share few whole words."""
    ta, tb = _trigrams(a), _trigrams(b)
    if not ta or not tb:
        return 0.0
    dot = sum(v * tb[k] for k, v in ta.items())
    return dot / math.sqrt(sum(v * v for v in ta.values()) * sum(v * v for v in tb.values()))


def _short(v, n: int = 60) -> str:
    s = " ".join(str(v).split())
    return s if len(s) <= n else s[: n - 1] + "…"


def _ago(n: int) -> str:
    return "this turn" if n == 0 else "1 turn ago" if n == 1 else f"{n} turns ago"


def describe_op(op) -> str:
    """One line for the event log: what an op does, never raises, at most 80 chars."""
    if not isinstance(op, dict):
        return "?"
    k = op.get("op")
    if k == "add":
        line = f"add {_short(op.get('kind'), 20)}: {_short(op.get('text'))}"
    elif k == "vote":
        d = op.get("delta")
        sign = f"{d:+d}" if isinstance(d, int) and not isinstance(d, bool) else _short(d, 20)
        line = f"vote {_short(op.get('id'), 20)} {sign}"
    elif k == "edit":
        line = f"edit {_short(op.get('id'), 20)}: {_short(op.get('text'))}"
    elif k == "merge":
        ids = [_short(i, 20) for i in op["ids"]] if isinstance(op.get("ids"), list) else []
        line = f"merge {','.join(ids)} → {ids[0] if ids else '?'}"
    elif k == "forget":
        line = f"forget {_short(op.get('id'), 20)}"
    elif k == "goal":
        line = f"goal: {_short(op.get('text'))}"
    elif k == "routine":
        line = f"routine {_short(op.get('name'), 20)}"
    elif k == "name":
        a = op.get("address")
        addr = f"{a:04X}" if isinstance(a, int) and not isinstance(a, bool) else _short(a, 20)
        line = f"name {_short(op.get('name'), 20)} = {addr}"
    elif k == "fast":
        line = f"fast: {_short(op.get('question'))}"
    elif k == "clear_fast":
        line = "clear fast"
    else:
        return "?"
    return _short(line, 80)


@dataclass
class Entry:
    id: str
    kind: str
    text: str
    evidence: str
    votes: int
    created: float
    confirmed: float


@dataclass
class Tombstone:
    id: str
    kind: str
    text: str        # the entry's full final text
    how: str         # "voted out" | "forgotten" | "merged" | "dropped"
    into: str | None # the id it was merged into (only for "merged")
    turn: int        # Notebook.turns when it was removed


def readable(regions: Sequence[tuple[int, int]]) -> str:
    """The address ranges of (start, length) regions as text, e.g. [(0xC000, 0x2000), (0xFF80, 0x7F)] -> 'C000-DFFF, FF80-FFFE'."""
    return ", ".join(f"{s:04X}-{s + n - 1:04X}" for s, n in regions)


READABLE = readable(REGIONS["GameBoy"])  # the ranges parse_address accepts, for the brief and refusals


def parse_address(value) -> int:
    """'1A2B', '0x1A2B' or an int -> address inside the console's mapped memory, else ValueError."""
    if isinstance(value, str):
        s = value.strip()
        s = s[2:] if s[:2].lower() == "0x" else s
        if not _HEX.fullmatch(s):
            raise ValueError(f"bad address {value!r}: use 4 hex digits, with or without 0x")
        addr = int(s, 16)
    elif isinstance(value, int) and not isinstance(value, bool):
        addr = value
    else:
        raise ValueError(f"bad address {value!r}: use 4 hex digits, with or without 0x")
    if not any(s <= addr < s + n for s, n in REGIONS["GameBoy"]):
        raise ValueError(f"address 0x{addr:04X} is not in mapped memory; readable: {READABLE}")
    return addr


def _str(op: dict, key: str) -> str:
    v = op.get(key)
    if not isinstance(v, str) or not v.strip():
        raise ValueError(f"{key} must be a non-empty string")
    return v


def _evidence(op: dict) -> str:
    v = op.get("evidence")
    if v is None:
        return ""
    if not isinstance(v, str):
        raise ValueError("evidence must be a string")
    return v


def named_buttons(text: str, buttons: Sequence[str] = BUTTONS) -> list[str]:
    """The buttons an entry's text names, in `buttons` order. A name of two or more letters counts as a whole
    uppercase word ("SELECT", not "selected"). A one-letter name ("A", "B") counts only next to a press word, so
    the article 'A' does not: right after press/pressed/pressing/presses/tap/tapping/hold/holding/then (whole words,
    case-insensitive, optional spaces) or '+', or right before the word 'button' or 'press', '+' or the word 'then'.
    Text in quotes is on-screen text and names nothing."""
    text = _QUOTED.sub(" ", text)
    found = []
    for b in buttons:
        if len(b) == 1:
            rx = (rf"(?:(?<![A-Za-z])(?i:press(?:ed|ing|es)?|tap(?:ping)?|hold(?:ing)?|then)|\+)\s*{b}(?![A-Za-z])"
                  rf"|(?<![A-Za-z]){b}\s*(?:(?i:button|press)(?![A-Za-z])|\+|(?i:then)\b)")
        else:
            rx = rf"(?<![A-Za-z]){b}(?![A-Za-z])"
        if re.search(rx, text):
            found.append(b)
    return found


def _clean_entry(text: str, evidence: str) -> tuple[str, str | None]:
    """An entry's text with a copied render prefix ("p6 [2] ") removed, and a note saying so (None if nothing was
    removed). Raises ValueError when the text is only that prefix, is a bare identifier (no whitespace, e.g.
    "p2_cabinet_left"), or when text or evidence thinks aloud (a '?', a sentence starting with 'wait',
    'let me', 'maybe I should'; text inside quotes is ignored, so on-screen text may hold a '?')."""
    note = None
    if m := _ECHO.match(text):
        removed = text[: m.end()].strip()
        text = text[m.end():]
        note = f"removed '{removed}' from the start of the text: the notebook shows ids and votes itself"
        if not text.strip():
            raise ValueError("text is only an id and votes; write the fact itself")
    if len(text.split()) == 1:
        raise ValueError(f"text '{_short(text, 60)}' is a single word or bare name; write the fact as a plain sentence about what "
                         "you saw, like 'DOWN moves the cursor down one line'")
    for field, value in (("text", text), ("evidence", evidence)):
        stripped = _QUOTED.sub("", value)
        for rx, word in _THINKING:
            if rx.search(stripped):
                raise ValueError(f"{field} reads as thinking aloud ('{word}'); the notebook keeps only facts you saw. "
                                 "Write what happened as a plain statement, and put questions and plans in your "
                                 "thought instead")
    return text, note


NO_PRESS = 'a press needs "buttons" or "wait"; to do nothing, send {"wait": 30}'


def _press(d) -> Press:
    if not isinstance(d, dict):
        raise ValueError(f"bad press {d!r}")
    buttons, hold, wait = d.get("buttons", []), d.get("hold", 8), d.get("wait", 0)
    repeat = d.get("repeat", 1)
    if not isinstance(buttons, list) or not all(isinstance(b, str) for b in buttons) or not all(
        isinstance(x, int) and not isinstance(x, bool) for x in (hold, wait, repeat)
    ):
        raise ValueError(f"bad press {d!r}")
    if not buttons:  # no buttons: the press only waits, so hold is ignored
        if wait == 0:
            raise ValueError(f"{NO_PRESS} (got {d!r})")
        hold = 0
    p = Press(frozenset(buttons), hold, wait, repeat)
    p.validate(BUTTONS)
    return p


def _press_dict(p: Press) -> dict:
    d = {"buttons": sorted(p.buttons), "hold": p.hold, "wait": p.wait}
    if p.repeat > 1:  # only written when it repeats, so older readers see the same shape
        d["repeat"] = p.repeat
    return d


class Notebook:
    def __init__(self, cap_chars: int = 6000) -> None:
        self.cap_chars = cap_chars
        self.entries: dict[str, Entry] = {}
        self.goal = ""
        self.routines: dict[str, list[Press]] = {}
        self.named: dict[str, int] = {}
        self.fast: FastQuestion | None = None
        self._next = {p: 1 for p in KINDS.values()}
        self._new = 0  # new entries added by the current apply() call
        self.turns = 0  # apply() calls so far
        self._last_halve: int | None = None  # self.turns at the last halving that acted
        self.tombstones: dict[str, Tombstone] = {}  # removed entries, oldest first, at most TOMBSTONES
        self.last_applied: list[bool] = []  # per op of the latest apply(): True iff it changed the notebook

    def apply(self, ops: list[dict], now: float) -> list[str]:
        errors = []
        self._new = 0
        self.turns += 1
        self.last_applied = []
        for op in ops:
            try:
                note = self._apply_one(op, now)
            except (ValueError, TemplateError, TypeError, KeyError, AttributeError) as e:
                self.last_applied.append(False)
                name = op.get("op") if isinstance(op, dict) else None
                errors.append(f"{name or 'op'}: {e}")
            else:
                self.last_applied.append(True)
                if note:
                    errors.append(f"{op['op']}: {note}")
        return errors

    def _bury(self, e: Entry, how: str, into: str | None = None) -> None:
        self.tombstones[e.id] = Tombstone(e.id, e.kind, e.text, how, into, self.turns)
        while len(self.tombstones) > TOMBSTONES:
            del self.tombstones[next(iter(self.tombstones))]

    def _entry(self, eid: str) -> Entry:
        if eid in self.entries:
            return self.entries[eid]
        ids = ", ".join(list(self.entries)[:40]) or "none"
        tail = f"; current ids: {ids}"
        t = self.tombstones.get(eid)
        if t is not None:
            if t.how == "merged" and t.into in self.entries:
                msg = f"{eid} was merged into {t.into}; use {t.into}"
            elif t.how == "merged":
                msg = f"{eid} was merged into {t.into}, which is gone too"
            elif t.how == "dropped":
                msg = (f"{eid} was dropped {_ago(self.turns - t.turn)} to keep the notebook short "
                       f"(it said: '{_short(t.text, 80)}'); re-add it only if this screen shows it holds")
            else:
                msg = (f"{eid} was {t.how} {_ago(self.turns - t.turn)} "
                       f"(it said: '{_short(t.text, 80)}'); re-add it only if this screen shows it holds")
        elif (m := _ID.fullmatch(eid)) and int(m.group(2)) >= self._next.get(m.group(1), 1):
            msg = (f"no entry '{eid}': that id was never given out; "
                   "an entry's id appears in your notebook after its add succeeds")
        else:
            msg = f"no entry '{eid}' (merged or dropped?)"
        raise ValueError(msg + tail)

    def _stale_ids_note(self, text: str, evidence: str) -> str | None:
        """Feedback for ids cited in text or evidence that are no longer live. Never refuses the op."""
        parts = []
        for i in dict.fromkeys(_ID_IN_TEXT.findall(text + " " + evidence)):
            if i in self.entries:
                continue
            t = self.tombstones.get(i)
            if t is not None and t.how == "merged":
                parts.append(f"{i} was merged into {t.into}")
            elif t is not None and t.how == "dropped":
                parts.append(f"{i} was dropped to keep the notebook short (it said: '{_short(t.text, 60)}')")
            elif t is not None:
                parts.append(f"{i} was {t.how} (it said: '{_short(t.text, 60)}')")
            elif (m := _ID.fullmatch(i)) and int(m.group(2)) >= self._next.get(m.group(1), 1):
                parts.append(f"{i} was never given out")
            else:
                parts.append(f"{i} is gone")
        if not parts:
            return None
        return "you cited gone ids: " + "; ".join(parts) + ". Describe the thing itself instead of its id"

    def _apply_one(self, op, now: float) -> str | None:
        if not isinstance(op, dict):
            raise ValueError(f"not an object: {op!r}")
        kind = op.get("op")
        if not isinstance(kind, str):
            raise ValueError(f"op must be a string, got {kind!r}")
        if kind == "add":
            k = op.get("kind")
            if not isinstance(k, str) or k not in KINDS:
                raise ValueError(f"kind must be one of {sorted(KINDS)}")
            text, evidence = _str(op, "text"), _evidence(op)
            text, echo = _clean_entry(text, evidence)
            dups = [e for e in self.entries.values() if e.kind == k and _is_duplicate(text, e.text)]
            best = max(dups, key=lambda e: _similar(text, e.text), default=None)
            if best is not None:  # re-adding is not a vote: the model must vote explicitly
                raise ValueError(f"already known as {best.id}; not added again. Vote it +1 only if it held this turn")
            same = [e for e in self.entries.values() if e.kind == k and _topic_similarity(text, e.text) >= TOPIC]
            closest = max(same, key=lambda e: _topic_similarity(text, e.text), default=None)
            if closest is not None:  # a reworded copy of an entry: the model must edit that entry
                raise ValueError(f"same topic as {closest.id}; not added. Edit {closest.id} to hold what you learned (one entry per topic), or vote it")
            if self._new >= MAX_ADDS:
                raise ValueError("at most 2 new entries per turn; vote, edit or merge existing ones instead")
            self._new += 1
            prefix = KINDS[k]
            eid = f"{prefix}{self._next[prefix]}"
            self._next[prefix] += 1
            self.entries[eid] = Entry(eid, k, text, evidence, START_VOTES, now, now)
            notes = [] if echo is None else [echo]
            repeats = [t for t in self.tombstones.values() if t.how == "voted out" and t.kind == k
                       and self.turns - t.turn <= REPEAT_TURNS and _topic_similarity(text, t.text) >= TOPIC]
            if repeats:  # a reminder only: the add stands
                t = max(repeats, key=lambda t: _topic_similarity(text, t.text))
                notes.append(f"added as {eid}; it repeats {t.id}, which you voted out {_ago(self.turns - t.turn)} "
                             f"(it said: '{_short(t.text, 80)}'). Keep it only if this screen shows it holds")
            stale = self._stale_ids_note(text, evidence)
            if stale:
                notes.append(stale)
            return "; ".join(notes) or None
        elif kind == "vote":
            e = self._entry(_str(op, "id"))
            delta = op.get("delta")
            if not isinstance(delta, int) or isinstance(delta, bool) or delta == 0:
                raise ValueError("delta must be a non-zero whole number")
            step = 1 if delta > 0 else -1
            e.votes = min(e.votes + step, VOTE_CAP)
            if step == 1:
                e.confirmed = now
            if e.votes <= 0:
                self._bury(e, "voted out")
                del self.entries[e.id]
        elif kind == "edit":
            e = self._entry(_str(op, "id"))
            text, evidence = _str(op, "text"), _evidence(op)
            text, echo = _clean_entry(text, evidence)
            e.text, e.evidence, e.confirmed = text, evidence, now
            return "; ".join(x for x in (echo, self._stale_ids_note(text, evidence)) if x) or None
        elif kind == "merge":
            ids = op.get("ids")
            if not isinstance(ids, list) or not all(isinstance(i, str) for i in ids):
                raise ValueError("ids must be a list of id strings")
            if len(set(ids)) < 2:
                raise ValueError("merge needs at least 2 ids")
            entries = [self._entry(i) for i in dict.fromkeys(ids)]
            if len({e.kind for e in entries}) > 1:
                raise ValueError("merge ids must all be one kind")
            text, evidence = _str(op, "text"), _evidence(op)
            text, echo = _clean_entry(text, evidence)
            keep, *rest = entries
            for e in rest:
                self._bury(e, "merged", keep.id)
                del self.entries[e.id]
            keep.text, keep.evidence, keep.confirmed = text, evidence, now
            keep.votes = min(sum(e.votes for e in entries), VOTE_CAP)
            return "; ".join(x for x in (echo, self._stale_ids_note(text, evidence)) if x) or None
        elif kind == "forget":
            e = self._entry(_str(op, "id"))
            self._bury(e, "forgotten")
            del self.entries[e.id]
        elif kind == "goal":
            self.goal = _str(op, "text")[:GOAL_MAX]
        elif kind == "routine":
            name, presses = _str(op, "name"), op.get("presses")
            if not isinstance(presses, list) or not 1 <= len(presses) <= MAX_PRESSES:
                raise ValueError(f"presses must be a list of 1-{MAX_PRESSES}")
            if name not in self.routines and len(self.routines) >= MAX_ROUTINES:
                del self.routines[next(iter(self.routines))]  # dict order: the oldest
            self.routines[name] = [_press(p) for p in presses]
        elif kind == "name":
            name = _str(op, "name")
            if not _NAME.fullmatch(name):
                raise ValueError(f"name {name!r} must be lowercase letters, digits, underscores")
            addr = parse_address(op.get("address"))
            if name not in self.named and len(self.named) >= MAX_NAMED:
                del self.named[next(iter(self.named))]
            self.named[name] = addr
        elif kind == "fast":
            q, options = _str(op, "question"), op.get("options")
            if not isinstance(options, dict) or not options:
                raise ValueError("options must be a non-empty object")
            if len(options) < 2:
                raise ValueError("a fast question needs at least 2 options to choose between")
            zeros = dict.fromkeys(self.named, 0)
            for b, t in options.items():
                if b not in BUTTONS or not isinstance(t, str):
                    raise ValueError(f"bad option {b!r}: {t!r}")
                if not t.strip():
                    raise ValueError("each option must describe the game state in which that button is right; "
                                     "empty options give the fast helper nothing to choose between")
                fill(t, zeros)
            fill(q, zeros)
            if not any(m.group(1) in self.named for t in (q, *options.values()) for m in _SLOT.finditer(t)):
                raise ValueError("a fast question must read at least one named byte, like {x}; "
                                 "name a byte first with a name op, then use {its_name} in the options")
            self.fast = FastQuestion(q, dict(options))
        elif kind == "clear_fast":
            self.fast = None
        else:
            raise ValueError(f"unknown op {kind!r}")

    def _full(self, with_entries: bool = True, marks: Mapping[str, str] | None = None) -> str:
        lines = [f"Goal: {self.goal or '(none)'}"]
        for k in KINDS:
            es = [e for e in self.entries.values() if with_entries and e.kind == k]
            if es:
                lines.append(f"{k.capitalize()}s:")
                lines += [f"{e.id} [{e.votes}] {e.text} ({e.evidence})"
                          + (f" {marks[e.id]}" if marks and e.id in marks else "") for e in es]
        if self.routines:
            lines.append("Routines:")
            for n, ps in self.routines.items():
                lines.append(f"{n}: " + ", ".join(describe(p) for p in ps))
        if self.named:
            lines.append("Named values: " + ", ".join(f"{n}=0x{a:04X}" for n, a in self.named.items()))
        if self.fast:
            lines.append(f"Fast question: {self.fast.question} " + json.dumps(self.fast.options))
        return "\n".join(lines)

    def render(self, marks: Mapping[str, str] | None = None) -> str:
        extra = sum(len(m) + 1 for i, m in marks.items() if i in self.entries) if marks else 0
        return self._full(marks=marks)[: self.cap_chars + extra]  # truncation is only a backstop; enforce_cap drops entries

    def removed_lines(self, n: int = REMOVED_SHOWN) -> str:
        """The newest n removed entries, newest first, one line each, for the show_removed switch; "" when none.
        Shown before the next apply(), so a removal on the latest turn reads "1 turn ago" as in op feedback."""
        out = []
        for t in list(self.tombstones.values())[::-1][:n]:
            how = (f"merged into {t.into}" if t.how == "merged" else
                   "dropped to keep the notebook short" if t.how == "dropped" else t.how)
            out.append(f"- {t.id} {how} {_ago(self.turns - t.turn + 1)}: {_short(t.text, 60)}")
        return "\n".join(out)

    def enforce_cap(self) -> list[str]:
        dropped = []
        if len(self._full(with_entries=False)) > self.cap_chars:
            return dropped  # only the bounded non-entry parts are over: deleting entries cannot help
        while self.entries and len(self._full()) > self.cap_chars:
            by_age = sorted(self.entries.values(), key=lambda e: e.created)
            evictable = by_age[:-PROTECTED]  # the newest PROTECTED entries survive while older ones remain
            worst = min(evictable, key=lambda e: (e.votes, e.confirmed)) if evictable else by_age[0]
            self._bury(worst, "dropped")
            del self.entries[worst.id]
            dropped.append(worst.id)
        return dropped

    def halve_votes(self, keep_start: bool = False) -> bool:
        """A stuck escalation wears down the entries that led there: every entry except the PROTECTED
        newest keeps half its votes, rounded down, and at least 1. Entries that still work are voted back up.
        It acts at most once per HALVE_EVERY turns, because stuck escalations come every few minutes and
        halving on each one kept every entry at 1 vote.
        keep_start=True (run setting halve_keeps_start) never lowers an entry below START_VOTES, so only votes an entry earned are worn down."""
        if self._last_halve is not None and self.turns - self._last_halve < HALVE_EVERY:
            return False
        by_age = sorted(self.entries.values(), key=lambda e: e.created)
        floor = START_VOTES if keep_start else 1
        for e in by_age[:-PROTECTED]:
            e.votes = max(min(e.votes, floor), e.votes // 2)  # never raises an entry already below the floor
        self._last_halve = self.turns
        return True

    def save(self, path: Path) -> None:
        data = {
            "cap_chars": self.cap_chars, "goal": self.goal, "next": self._next,
            "entries": [asdict(e) for e in self.entries.values()],
            "routines": {n: [_press_dict(p) for p in ps] for n, ps in self.routines.items()},
            "named": self.named, "fast": asdict(self.fast) if self.fast else None,
            "turns": self.turns, "last_halve": self._last_halve,
            "tombstones": [asdict(t) for t in self.tombstones.values()],
        }
        tmp = path.with_name(path.name + ".tmp")
        tmp.write_text(json.dumps(data))
        os.replace(tmp, path)

    @classmethod
    def load(cls, path: Path) -> "Notebook":
        d = json.loads(path.read_text())
        n = cls(d["cap_chars"])
        n.goal, n._next, n.named = d["goal"], d["next"], d["named"]
        n.entries = {e["id"]: Entry(**e) for e in d["entries"]}
        for e in n.entries.values():
            e.votes = min(e.votes, VOTE_CAP)
        # saved by save(); _press would reject routines saved under older press rules
        n.routines = {k: [Press(frozenset(p["buttons"]), p["hold"], p["wait"], p.get("repeat", 1)) for p in ps]
                      for k, ps in d["routines"].items()}
        n.fast = FastQuestion(**d["fast"]) if d["fast"] else None
        n.turns, n._last_halve = d.get("turns", 0), d.get("last_halve")
        n.tombstones = {t["id"]: Tombstone(**t) for t in d.get("tombstones", [])}
        return n
