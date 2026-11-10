"""Slow brain: one observation plus the bot's own notebook -> one Bonsai call -> a parsed decision.

Generic method text only; knows nothing about any game. A bad answer item is dropped and reported
back in `problems` (fed into the next prompt); a failed call yields an empty decision, never raises.
"""

import copy
import json
import os
import re
import time
from collections.abc import Callable
from dataclasses import dataclass, field
from pathlib import Path

from pimlo import game_facts, prompts, run_settings
from pimlo.screens import Visit, prompt_line
from pimlo.motion import MotionSummary, prompt_line as motion_line
from pimlo.affordances import ActionStats, contradicted, prompt_line as affordance_line, prompt_line_untried_first as affordance_line_untried_first
from pimlo.brief import (RULES_FALLBACK, player_brief, rules_section, without_affordances, without_button_labels_note,
                         without_contradiction_marks, without_forced_explore, without_game_facts, without_memory_diffs,
                         without_movement_summary, without_repeat, without_show_removed)
from pimlo.buttons import Press
from pimlo.game_facts import DwellSummary
from pimlo.memory import NoiseFilter, diff_memory, format_changes
from pimlo.notebook import BUTTONS, MAX_PRESSES, READABLE, Notebook, _press, named_buttons, parse_address
from pimlo.planner_client import PlannerClient, PlannerError, ReplyCutOff
from pimlo.runtime import FPS
from pimlo.screen import grid_png

MAX_READ_BYTES = 2048
MAX_REPLY_TOKENS = 1024  # longest valid reply in 6,558 bench replies: 720 tokens; a runaway now stops at ~17 s, not the 180 s timeout
CUT_OFF_TAIL_CHARS = 1000  # end of a cut-off reply's streamed text kept in the archived answer, to show what a runaway repeats
MAX_RECENT_TURNS = 6
PRESS_HISTORY_TURNS = 50  # recent turns kept for the press counts line
GOAL_STALE_TRIPS = 3  # stuck trips under one goal topic before the turn prompt asks for a new goal (docs: fires at turn 35-126 in every live fixation stretch, later in productive goals)
MAX_OPERATOR_HISTORY = 8
MAX_HISTORY_CHARS = 300
SYSTEM = player_brief(BUTTONS, FPS)
KEYS = ("thought", "presses", "expect", "notebook", "read", "reply")
# misspellings the model actually sent (benchmark: 49 of 55 escalation replies); each maps to a KEYS name
_KEY_ALIASES = {"notebook_op": "notebook", "notebook_ops": "notebook", "notes": "notebook", "expectates": "expect",
                "expect_screen_changed": "expect", "expected": "expect", "expectation": "expect", "press": "presses",
                "thoughts": "thought", "reads": "read", "replies": "reply"}
_PRESS_ITEM = {"anyOf": [
    {"type": "object", "properties": {
        "buttons": {"type": "array", "items": {"type": "string", "enum": ["UP", "DOWN", "LEFT", "RIGHT", "A", "B", "START", "SELECT"]}},
        "hold": {"type": "integer"},
        "wait": {"type": "integer"},
        "repeat": {"type": "integer"},
    }, "required": ["buttons"], "additionalProperties": False},
    {"type": "object", "properties": {"wait": {"type": "integer"}}, "required": ["wait"], "additionalProperties": False},
    {"type": "object", "properties": {"routine": {"type": "string"}}, "required": ["routine"], "additionalProperties": False},
]}
_S, _I = {"type": "string"}, {"type": "integer"}


def _op(op: str, required: tuple[str, ...], **props) -> dict:
    """One notebook op's schema: only its own fields, in the order a model should write them."""
    return {"type": "object", "properties": {"op": {"enum": [op]}, **props},
            "required": ["op", *required], "additionalProperties": False}


# One closed schema per op: a single flat object fixed the key order for every op (op, kind, text, evidence,
# id, ...), so a constrained edit that had written "id" could no longer write "text" (85 of 98 edits refused).
_NOTEBOOK_OP = {"anyOf": [
    _op("add", ("kind", "text"), kind=_S, text=_S, evidence=_S),
    _op("vote", ("id", "delta"), id=_S, delta=_I),
    _op("edit", ("id", "text"), id=_S, text=_S, evidence=_S),
    _op("merge", ("ids", "text"), ids={"type": "array", "items": _S}, text=_S, evidence=_S),
    _op("forget", ("id",), id=_S),
    _op("goal", ("text",), text=_S),
    _op("routine", ("name", "presses"), name=_S, presses={"type": "array", "items": _PRESS_ITEM}),
    _op("name", ("name", "address"), name=_S, address=_S),
    _op("fast", ("question", "options"), question=_S,
        options={"type": "object", "additionalProperties": _S}),  # button -> text
    _op("clear_fast", ()),
]}

SCHEMA = {
    "type": "object",
    "properties": {
        "thought": {"type": "string"},
        "expect": {"type": "string"},
        "presses": {
            "type": "array",
            "maxItems": 12,
            # each press needs buttons, a wait or a routine, so {} can't be sent; empty buttons stay allowed
            # (minItems 1 made the model invent a button when it meant to wait)
            "items": _PRESS_ITEM,
        },
        "notebook": {"type": "array", "items": _NOTEBOOK_OP},
        "read": {
            "type": "array",
            "maxItems": 4,
            "items": {
                "type": "object",
                "properties": {"start": {"type": "string"}, "length": {"type": "integer"}},
                "required": ["start", "length"],
                "additionalProperties": False,
            },
        },
        "reply": {"type": "string"},
    },
    "required": ["thought", "presses"],
    "additionalProperties": False,
}


@dataclass(frozen=True)
class Turn:
    thought: str
    buttons: list[str]  # e.g. ["A", "B+UP"]
    expect: str
    screen_changed: bool | None  # did the screen change before the next turn? None = not known yet
    notebook: list[str]  # describe_op strings of the ops sent that turn
    goal: str = ""  # the notebook goal after this turn's ops
    repeats: tuple[str, ...] = ()  # repeat outcomes of this turn's presses (buttons.repeat_note), filled in at the next turn
    explore: str = ""  # the button the harness tapped after this turn's presses (run setting forced_explore); "" = none


@dataclass
class TurnInput:
    obs: object  # anything with .frame and .memory (pimlo.runtime.Observation)
    previous_memory: dict[int, int] | None
    recent_memory: list[dict[int, int]]
    notebook: Notebook
    actions: list[str]
    screen_changed: bool
    stuck: bool
    read_results: str
    feedback: list[str]
    recent_turns: list[Turn] = field(default_factory=list)
    operator_new: list[str] = field(default_factory=list)  # operator messages not yet answered, oldest first
    operator_history: list[tuple[str, str]] = field(default_factory=list)  # (who, text), oldest first
    operator_latest: str = ""  # the newest operator message, shown on turns with no new message
    run_dir: Path | None = None  # where last_prompt.json is written; None = don't write it
    on_presses: Callable[[list[Press]], None] | None = None  # called once, as soon as the reply's presses are complete
    screen_visit: Visit | None = None  # this turn's screen in the run's screen memory; None = no line
    affordances: list[ActionStats] | None = None  # press sets recorded on this turn's screen (affordances.Affordances.lookup); None or [] = no line
    goal_age: int = 0  # turns under the current goal topic (StuckFlag.goal_age)
    goal_trips: int = 0  # stuck trips under the current goal topic (StuckFlag.goal_trips)
    motion: MotionSummary | None = None  # the view's movement over recent turns (motion.Odometer.summary); None = no line
    game_facts: list[dict] = field(default_factory=list)  # the game's facts [{"key", "label", "value"}] (probe "facts"); each shown while run setting facts_<key> is on
    dwell: DwellSummary | None = None  # time and positions in the current area (game_facts.Dwell.summary); shown while facts_dwell is on


@dataclass
class SlowDecision:
    thought: str
    presses: list[Press]
    ops: list[dict]
    reads: list[tuple[int, int]]
    problems: list[str]
    model: str
    latency_s: float
    prompt_tokens: int | None
    completion_tokens: int | None
    expect: str = ""
    reply: str = ""  # answer to the operator, shown on stream and in the chat
    prompt: dict | None = None  # {"t": time the prompt was built, "system": str, "user": str}
    answer: object = None  # the model's raw JSON answer (res.data); on a cut-off reply the partial plus "cut_off_tail" (end of the streamed text); on failure {"cut_off_tail": ...} if anything streamed, else None


def _turn_line(t: Turn, texts: dict[str, str]) -> str:
    def clip(s: str, n: int) -> str:
        return " ".join(s.split())[:n]  # one line per turn, whatever the model wrote

    changed = {True: "yes", False: "no", None: "not yet"}[t.screen_changed]
    pressed = ", ".join(t.buttons) or "-"
    if t.repeats:
        pressed += " (" + "; ".join(t.repeats) + ")"
    if t.explore:
        pressed += " " + prompts.fill(texts["turn_explore"], {"button": t.explore})
    # old thought left out: the model copied it instead of reading the screen (docs/measurements/2026-11-thought-lag.md)
    return prompts.fill(texts["turn_line"], {
        "pressed": pressed,
        "expected": clip(t.expect, 120) or "-",
        "changed": changed,
        "notebook": "; ".join(t.notebook) or "-",
    })


def _is_no_reply(text: str) -> bool:
    return text.strip().strip("\"'").strip().rstrip(".!").lower() in {"", "none", "null", "{}", "[]"}


def _press_counts(turns: list[Turn]) -> str:
    singles = dict.fromkeys(BUTTONS, 0)
    combos: dict[str, int] = {}
    for t in turns:
        for b in t.buttons:
            b = b.split(" x")[0]  # "LEFT x8" counts as one LEFT press
            if "+" in b:
                combos[b] = combos.get(b, 0) + 1
            elif b in singles:
                singles[b] += 1
    line = ", ".join(f"{b} {singles[b]}" for b in sorted(BUTTONS, key=lambda b: -singles[b]))
    if combos:
        line += "; together: " + ", ".join(
            f"{b} {n}" for b, n in sorted(combos.items(), key=lambda kv: (-kv[1], kv[0])))
    return line


def _contradiction_marks(inp: TurnInput, texts: dict[str, str]) -> dict[str, str] | None:
    """{entry id: mark} for notebook entries whose text names a button that did nothing on this screen (affordances.contradicted);
    one mark per entry, for its named button with the most "nothing changed" presses (first in BUTTONS order on a tie). None if none."""
    bad = contradicted(inp.affordances or [], BUTTONS)
    if not bad:
        return None
    marks = {}
    for e in inp.notebook.entries.values():
        hit = [b for b in named_buttons(e.text, BUTTONS) if b in bad]
        if hit:
            b = max(hit, key=lambda x: bad[x])
            marks[e.id] = prompts.fill(texts["turn_contradiction_mark"], {"button": b, "count": str(bad[b])})
    return marks or None


def build_sections(inp: TurnInput, texts: dict[str, str] | None = None, memory_diffs: bool = True,
                   affordances: bool = True, rules_reminder: bool = True, goal_staleness: bool = True,
                   contradiction_marks: bool = False, untried_first: bool = False,
                   movement_summary: bool = False, facts_on: frozenset[str] = frozenset(),
                   show_removed: bool = False) -> list[str]:
    """The turn prompt as up to three groups (operator, notebook, the rest), each joined by a blank line.
    memory_diffs=False leaves out the memory bytes that changed (an admin-page switch).
    affordances=False leaves out the "on this screen before" line (an admin-page switch).
    rules_reminder=False leaves out the RULES quote on new screens (an admin-page switch).
    goal_staleness=False leaves out the "goal has not changed" line (an admin-page switch).
    contradiction_marks=True notes, on notebook entries naming a button that did nothing here 5+ times, that it did (needs affordances).
    untried_first=True words the affordance line with untried buttons first and failed press sets counted, not named.
    movement_summary=True adds the view movement line (an admin-page switch).
    show_removed=True lists the last 5 entries that left the notebook, under it (an admin-page switch).
    facts_on: the fact keys whose run setting facts_<key> is on; their game facts (and the time-here line for "dwell") are shown as one block."""
    texts = prompts.defaults() if texts is None else texts
    parts = []
    latest = bool(inp.operator_latest) and not inp.operator_new  # shown above; its history entry is dropped
    if latest:
        parts.append(prompts.fill(texts["turn_operator_latest"], {"message": inp.operator_latest}))
    if inp.operator_new:
        lines = "\n".join(" ".join(m.split()) for m in inp.operator_new)
        parts.append(prompts.fill(texts["turn_operator_new"], {"messages": lines}))
    # a "pimlo" reply is kept only if it answers an operator message and is not junk
    history = [e for i, e in enumerate(inp.operator_history)
               if e[0] != "pimlo" or (i > 0 and inp.operator_history[i - 1][0] == "operator"
                                      and not _is_no_reply(e[1]))]
    if latest:
        same = [i for i, h in enumerate(history) if h == ("operator", inp.operator_latest)]
        if same:
            del history[same[-1]]
    if history:
        who = {"operator": "operator", "pimlo": "you"}
        hist = "\n".join(f"- {who.get(w, w)}: {' '.join(t.split())[:MAX_HISTORY_CHARS]}"
                         for w, t in history[-MAX_OPERATOR_HISTORY:])
        parts.append(prompts.fill(texts["turn_operator_history"], {"history": hist}))
    op_end = len(parts)
    marks = _contradiction_marks(inp, texts) if affordances and contradiction_marks else None
    if rendered := inp.notebook.render(marks):
        parts.append(prompts.fill(texts["turn_notebook"], {"notebook": rendered}))
    if show_removed and (removed := inp.notebook.removed_lines()):
        parts.append(prompts.fill(texts["turn_removed"], {"removed": removed}))
    nb_end = len(parts)
    if inp.recent_turns:
        recent = inp.recent_turns[-MAX_RECENT_TURNS:]
        parts.append(prompts.fill(texts["turn_recent"], {"turns": "\n".join(_turn_line(t, texts) for t in recent)}))
        goal, goal_turns = inp.notebook.goal or "", 0
        for t in reversed(inp.recent_turns):
            if t.goal != goal:
                break
            goal_turns += 1
        parts.append(prompts.fill(texts["turn_presses"], {
            "turns": str(len(inp.recent_turns)), "counts": _press_counts(inp.recent_turns),
            "goal_turns": str(goal_turns)}))
    if inp.actions:
        parts.append(prompts.fill(texts["turn_actions"], {"actions": "\n".join(inp.actions[-10:])}))
    parts.append(prompts.fill(texts["turn_screen_changed"], {"changed": "yes" if inp.screen_changed else "no"}))
    if inp.screen_visit is not None:
        parts.append(prompt_line(inp.screen_visit, texts))
    if facts_on and (facts := game_facts.prompt_block(inp.game_facts, inp.dwell, facts_on, texts)):
        parts.append(facts)
    if movement_summary and inp.motion is not None:
        parts.append(motion_line(inp.motion, texts))
    if rules_reminder and inp.screen_visit is not None and inp.screen_visit.new:
        brief = prompts.fill(texts["player_brief"], {"buttons": ", ".join(BUTTONS), "fps": str(round(FPS)), "memory": READABLE})
        rules = rules_section(brief) or RULES_FALLBACK
        parts.append(prompts.fill(texts["turn_rules_reminder"], {"rules": rules}))
    if affordances and inp.affordances:
        if untried_first:
            line = affordance_line_untried_first(inp.affordances, BUTTONS, texts["turn_affordances_untried_first"])
        else:
            line = affordance_line(inp.affordances, BUTTONS, texts["turn_affordances"])
        if line is not None:
            parts.append(line)
    if inp.stuck:
        parts.append(prompts.fill(texts["turn_stuck"], {}))
    stale_goal = " ".join((inp.notebook.goal or "").split())
    if goal_staleness and stale_goal and inp.goal_trips >= GOAL_STALE_TRIPS:
        parts.append(prompts.fill(texts["turn_goal_stale"], {
            "goal": stale_goal[:120], "turns": str(inp.goal_age), "trips": str(inp.goal_trips)}))
    if memory_diffs and inp.previous_memory is not None:
        noise = NoiseFilter()
        noise.observe(inp.recent_memory)
        changes = [c for c in diff_memory(inp.previous_memory, inp.obs.memory) if not noise.is_noise(c.address)]
        if changes:
            parts.append(prompts.fill(texts["turn_memory"], {"changes": format_changes(changes, cap=80)}))
    if inp.read_results:
        parts.append(prompts.fill(texts["turn_reads"], {"reads": inp.read_results}))
    if inp.feedback:
        parts.append(prompts.fill(texts["turn_problems"], {"problems": "\n".join(inp.feedback)}))
    parts.append(prompts.fill(texts["turn_closing"], {}))
    groups = [parts[:op_end], parts[op_end:nb_end], parts[nb_end:]]
    return ["\n\n".join(g) for g in groups if g]


def build_prompt(inp: TurnInput, texts: dict[str, str] | None = None) -> tuple[str, bytes]:
    return "\n\n".join(build_sections(inp, texts)), grid_png(inp.obs.frame)


def _items(data: dict, key: str, problems: list[str]) -> list:
    value = data.get(key)
    if value is None:
        return []
    if isinstance(value, list):
        return value
    problems.append(f"{key} must be a list")
    return []


def parse_presses(items: list, notebook: Notebook, valid_buttons, problems: list[str]) -> list[Press]:
    presses: list[Press] = []
    for item in items:
        try:
            if isinstance(item, dict) and "routine" in item:
                if item["routine"] not in notebook.routines:
                    raise ValueError(f"unknown routine {item['routine']!r}")
                presses += notebook.routines[item["routine"]]
            else:
                p = _press(item)
                p.validate(tuple(valid_buttons))
                presses.append(p)
        except (ValueError, TypeError) as e:
            problems.append(str(e))
    if len(presses) > MAX_PRESSES:
        problems.append(f"too many presses; only the first {MAX_PRESSES} were used")
        presses = presses[:MAX_PRESSES]
    return presses


_DEC = json.JSONDecoder()


def _ws(text: str, i: int) -> int:
    while i < len(text) and text[i] in " \t\r\n":
        i += 1
    return i


def _top_level_fields(text: str) -> dict:
    """The complete top-level fields of a JSON object prefix, in order; stops at the first incomplete one."""
    out: dict = {}
    i = _ws(text, 0)
    if i >= len(text) or text[i] != "{":
        return out
    i += 1
    first = True
    while True:
        i = _ws(text, i)
        if not first:
            if i >= len(text) or text[i] != ",":
                return out  # members must be separated by commas; anything else is not (yet) valid JSON
            i = _ws(text, i + 1)
        first = False
        if i >= len(text) or text[i] != '"':
            return out
        try:
            key, i = _DEC.raw_decode(text, i)
        except ValueError:
            return out
        i = _ws(text, i)
        if i >= len(text) or text[i] != ":":
            return out
        i = _ws(text, i + 1)
        try:
            value, j = _DEC.raw_decode(text, i)
        except ValueError:
            return out
        if j >= len(text) and not isinstance(value, (str, list, dict)):
            return out  # a number or literal at the very end may still be growing
        out[key] = value
        i = j


class _PressWatcher:
    """Watches a streamed reply and hands its presses over once, as soon as the "presses" array is complete."""

    def __init__(self, notebook: Notebook, on_presses) -> None:
        self.notebook, self.on_presses = notebook, on_presses
        self.items: list | None = None  # the complete "presses" array, once seen
        self.presses: list[Press] = []
        self.thought = ""
        self.text = ""  # everything streamed so far

    def feed(self, text: str) -> None:
        self.text = text
        if self.items is not None:
            return
        fields = normalise_keys(_top_level_fields(text), [])  # parse() reports the problems
        if "presses" not in fields:
            return
        thought = fields.get("thought")
        self.thought = thought if isinstance(thought, str) else ""
        items = fields["presses"]
        self.items = items if isinstance(items, list) else []
        self.presses = parse_presses(self.items, self.notebook, BUTTONS, [])
        if self.presses and self.on_presses is not None:
            self.on_presses(list(self.presses))


def _key_name(k) -> str | None:
    if not isinstance(k, str):
        return None
    n = re.sub(r"[\s\-]+", "_", k.strip().lower())
    return _KEY_ALIASES.get(n, n)


def normalise_keys(data: dict, problems: list[str]) -> dict:
    """Maps misspelled top-level keys ("notebook-op", "Expect ") to KEYS; an exact key always wins, and unknown keys are reported."""
    out = {k: v for k, v in data.items() if k in KEYS}
    for k, v in data.items():
        if k in KEYS:
            continue
        n = _key_name(k)
        if n in KEYS and n not in out:
            out[n] = v
        else:
            problems.append(f"unknown field {k!r} ignored; use: {', '.join(KEYS)}")
    return out


def parse(data: dict, notebook: Notebook, valid_buttons) -> SlowDecision:
    problems: list[str] = []
    if not isinstance(data, dict):
        problems.append("reply was not a JSON object")
        data = {}
    data = normalise_keys(data, problems)
    presses = parse_presses(_items(data, "presses", problems), notebook, valid_buttons, problems)
    reads: list[tuple[int, int]] = []
    total = 0
    for item in _items(data, "read", problems):
        try:
            start, length = parse_address(item["start"]), item["length"]
            if not isinstance(length, int) or isinstance(length, bool) or length < 1:
                raise ValueError(f"bad read length {length!r}")
            if total + length > MAX_READ_BYTES:
                raise ValueError(f"read of {length} bytes dropped: at most {MAX_READ_BYTES} bytes per turn")
            reads.append((start, length))
            total += length
        except (ValueError, TypeError, KeyError) as e:
            problems.append(f"bad read {item!r}: {e}")
    ops = [o for o in _items(data, "notebook", problems) if isinstance(o, dict)]
    expect, reply = data.get("expect"), data.get("reply")
    return SlowDecision(str(data.get("thought", "")), presses, ops, reads, problems, "", 0.0, None, None,
                        expect=expect if isinstance(expect, str) else "",
                        reply=reply if isinstance(reply, str) else "")


def serve_reads(memory: dict[int, int], reads: list[tuple[int, int]]) -> str:
    return "\n".join(
        f"{start:04X}: " + " ".join(f"{memory[a]:02X}" if a in memory else "unmapped" for a in range(start, start + n))
        for start, n in reads
    )


def _write_last_prompt(path: Path, record: dict) -> None:
    tmp = path.with_name(path.name + ".tmp")
    tmp.write_text(json.dumps(record, ensure_ascii=False), encoding="utf-8")
    os.replace(tmp, path)


class SlowBrain:
    def __init__(self, client: PlannerClient, settings, system: str | None = None) -> None:
        self.client, self.settings, self.system = client, settings, system  # None: registry text each turn

    def take_turn(self, inp: TurnInput, escalate: bool) -> SlowDecision:
        model = self.settings.escalation_model if escalate else self.settings.slow_model
        client = copy.copy(self.client)  # per-call model without mutating the shared client
        client.model = model
        texts, prompt_problems = prompts.effective_texts(getattr(self.settings, "data_dir", None))
        system = self.system if self.system is not None else prompts.fill(
            texts["player_brief"], {"buttons": ", ".join(BUTTONS), "fps": str(round(FPS)), "memory": READABLE})
        settings = run_settings.load(inp.run_dir)  # read every turn: the admin switches apply next turn
        memory_diffs, affordances = settings["memory_diffs"], settings["affordances"]
        rules_reminder, goal_staleness = settings["rules_reminder"], settings["goal_staleness"]
        contradiction_marks, untried_first = settings["contradiction_marks"], settings["affordance_untried_first"]
        movement_summary = settings["movement_summary"]
        show_removed = settings["show_removed"]
        facts_on = game_facts.enabled(settings)
        if not memory_diffs:
            system = without_memory_diffs(system)
        if not affordances:
            system = without_affordances(system)
        if not settings["repeat_presses"]:
            system = without_repeat(system)
        if not (affordances and contradiction_marks):
            system = without_contradiction_marks(system)
        if not movement_summary:
            system = without_movement_summary(system)
        if not settings["forced_explore"]:
            system = without_forced_explore(system)
        if not settings["button_labels_note"]:
            system = without_button_labels_note(system)
        if not facts_on:
            system = without_game_facts(system)
        if not show_removed:
            system = without_show_removed(system)
        sections = build_sections(inp, texts, memory_diffs, affordances, rules_reminder, goal_staleness,
                                  contradiction_marks=contradiction_marks, untried_first=untried_first,
                                  movement_summary=movement_summary, facts_on=facts_on, show_removed=show_removed)
        text = "\n\n".join(sections)
        prompt = {"t": time.time(), "system": system, "user": text}
        png = grid_png(inp.obs.frame)
        if inp.run_dir is not None:  # the exact prompt of the latest turn, for the admin page
            record = {"t": prompt["t"], "model": model, "system": system, "user": text}
            try:
                _write_last_prompt(inp.run_dir / "last_prompt.json", record)
            except (OSError, ValueError) as e:  # ValueError: a lone surrogate in operator text
                prompt_problems.append(f"could not write last_prompt.json: {e}")
        schema = SCHEMA
        if inp.operator_new:  # an operator message must get a "reply"; copied so SCHEMA stays unchanged
            schema = {**SCHEMA, "required": [*SCHEMA["required"], "reply"]}
        watcher = _PressWatcher(inp.notebook, inp.on_presses)
        try:
            res = client.complete_json(system, sections, png, schema, reasoning="off", on_partial=watcher.feed,
                                       max_tokens=MAX_REPLY_TOKENS)
        except PlannerError as e:
            # a cut-off reply still reports how long the call ran and what the server counted
            lat, pt, ct = (e.latency_s, e.prompt_tokens, e.completion_tokens) if isinstance(e, ReplyCutOff) \
                else (0.0, None, None)
            if watcher.presses:  # already handed to the bot: report the cut-off as feedback, keep the presses
                partial = {"thought": watcher.thought, "presses": watcher.items}
                d = parse(partial, inp.notebook, BUTTONS)
                d.model = model
                d.latency_s, d.prompt_tokens, d.completion_tokens = lat, pt, ct
                d.problems = [*prompt_problems, *d.problems,
                              f"your reply was cut off after its presses ({e}); the rest of it was lost"]
                d.prompt, d.answer = prompt, {**partial, "cut_off_tail": watcher.text[-CUT_OFF_TAIL_CHARS:]}
                return d
            return SlowDecision("", [], [], [], [*prompt_problems, f"planner call failed: {e}"], model, lat, pt, ct,
                                prompt=prompt,
                                answer={"cut_off_tail": watcher.text[-CUT_OFF_TAIL_CHARS:]} if watcher.text else None)
        d = parse(res.data, inp.notebook, BUTTONS)
        d.prompt, d.answer = prompt, res.data
        # a reply only answers a new operator message; junk replies crowded out the operator's directions
        if not inp.operator_new or _is_no_reply(d.reply):
            d.reply = ""
        d.model, d.latency_s, d.prompt_tokens = model, res.latency_s, res.prompt_tokens
        d.completion_tokens = res.completion_tokens
        d.problems = [*prompt_problems, *d.problems]
        return d
