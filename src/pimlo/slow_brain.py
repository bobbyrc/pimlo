"""Slow brain: one observation plus the bot's own notebook -> one planner call -> a parsed decision.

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
from pimlo.motion import MotionSummary, cells_text, prompt_line as motion_line
from pimlo.affordances import ActionStats, prompt_line as affordance_line
from pimlo.brief import (player_brief, with_press_cap, without_affordances, without_before_after, without_button_labels_note,
                         without_fixed_region, without_game_facts, without_memory_diffs, without_movement_summary,
                         without_press_locations, without_press_outcomes, without_reflect, without_repeat, without_screen_now,
                         without_show_removed)
from pimlo.buttons import Press
from pimlo.game_facts import DwellSummary
from pimlo.memory import NoiseFilter, diff_memory, format_changes
from pimlo.model_profiles import compact_schema, strict_schema
from pimlo.notebook import MAX_PRESSES, Notebook, _press, parse_address
from pimlo.planner_client import PlannerClient, PlannerError, ReplyCutOff
from pimlo.run_settings import PRESS_CAP
from pimlo.screen import grid_png

MAX_READ_BYTES = 2048
TRAILING_TEXT_PROBLEM = "your reply had text after the JSON; it was ignored"
MAX_REPLY_TOKENS = 1024  # longest valid reply in 6,558 bench replies: 720 tokens; a runaway now stops at ~17 s, not the 180 s timeout
THINKING_MAX_TOKENS = 4096  # reply limit while run setting thinking is on: the server counts reasoning tokens against max_tokens
CUT_OFF_TAIL_CHARS = 1000  # end of a cut-off reply's streamed text kept in the archived answer, to show what a runaway repeats
MAX_RECENT_TURNS = 6
PRESS_HISTORY_TURNS = 50  # recent turns kept for the press counts line
GOAL_STALE_TRIPS = 3  # stuck trips under one goal topic before the turn prompt states how long the goal has held (docs: fires at turn 35-126 in every live fixation stretch, later in productive goals)
MAX_OPERATOR_HISTORY = 8
MAX_HISTORY_CHARS = 300
MEMORY_LIST_CAP = 80  # changed bytes listed one per line; past it memory.format_changes summarises
KEYS = ("thought", "presses", "expect", "notebook", "read", "reply")
def _press_item(buttons: tuple[str, ...]) -> dict:
    return {"anyOf": [
        {"type": "object", "properties": {
            "buttons": {"type": "array", "items": {"type": "string", "enum": list(buttons)}},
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
    return {"type": "object", "properties": {"op": {"type": "string", "enum": [op]}, **props},
            "required": ["op", *required], "additionalProperties": False}


# The compact op's key order: each op's own fields come in its writing order (add: kind, text, evidence; edit: id,
# text, evidence; routine: name, presses; ...), so a grammar that fixes key order never blocks a field.
_COMPACT_ORDER = ("id", "ids", "kind", "name", "address", "presses", "question", "options", "text", "evidence", "delta")


# One closed schema per op: a single flat object fixed the key order for every op (op, kind, text, evidence,
# id, ...), so a constrained edit that had written "id" could no longer write "text" (85 of 98 edits refused).
# The compact form avoids that by ordering keys so every op's fields come in its writing order.
def _notebook_op(buttons: tuple[str, ...], strict: bool = False, compact: bool = False) -> dict:
    branches = [
        _op("add", ("kind", "text"), kind=_S, text=_S, evidence=_S),
        _op("vote", ("id", "delta"), id=_S, delta=_I),
        _op("edit", ("id", "text"), id=_S, text=_S, evidence=_S),
        _op("merge", ("ids", "text"), ids={"type": "array", "items": _S}, text=_S, evidence=_S),
        _op("forget", ("id",), id=_S),
        _op("goal", ("text",), text=_S),
        _op("routine", ("name", "presses"), name=_S, presses={"type": "array", "items": _press_item(buttons)}),
        _op("name", ("name", "address"), name=_S, address=_S),
        _op("fast", ("question", "options"), question=_S,
            options=({"type": "object", "properties": {b: _S for b in buttons}, "additionalProperties": False}
                     if strict else {"type": "object", "additionalProperties": _S})),  # button -> text
        _op("clear_fast", ()),
    ]
    if not compact:
        return {"anyOf": branches}
    # compact: one object for every op, for grammar engines that limit anyOf alternatives (bt0 allows 8)
    props = {k: v for b in branches for k, v in b["properties"].items() if k != "op"}
    return {"type": "object",
            "properties": {"op": {"type": "string", "enum": [b["properties"]["op"]["enum"][0] for b in branches]},
                           **{k: props[k] for k in _COMPACT_ORDER}},
            "required": ["op"], "additionalProperties": False}


def _strict(s):
    """The strict-mode form of a schema: every object lists all its properties in "required" (the required ones
    first in their order, then the rest in order: the order a local grammar writes them) and the optional ones
    become nullable (an enum gains null). Null is read as absent (_drop_nulls)."""
    if isinstance(s, list):
        return [_strict(x) for x in s]
    if not isinstance(s, dict):
        return s
    out = {k: _strict(v) for k, v in s.items()}
    if isinstance(s.get("properties"), dict) and s.get("type") == "object":
        req = list(s.get("required", []))
        order = req + [k for k in s["properties"] if k not in req]
        props = {}
        for k in order:
            p = out["properties"][k]
            if k in req:
                props[k] = p
            else:  # nullable; an enum gains null too, or a strict endpoint still refuses null
                props[k] = {**p, "type": [p["type"], "null"]}
                if "enum" in p and None not in p["enum"]:
                    props[k]["enum"] = [*p["enum"], None]
        out["properties"] = props
        out["required"] = order
        out["additionalProperties"] = False
    return out


def reflect_schema(buttons: tuple[str, ...], strict: bool = False, compact: bool = False) -> dict:
    """The reply schema of a review turn (run setting reflect): a thought and notebook operations, no presses.
    strict is the form remote endpoints need (_strict). compact sends one notebook-op object instead of an anyOf (_notebook_op)."""
    s = {
        "type": "object",
        "properties": {
            "thought": {"type": "string"},
            "notebook": {"type": "array", "items": _notebook_op(buttons, strict, compact)},
        },
        "required": ["thought", "notebook"],
        "additionalProperties": False,
    }
    return _strict(s) if strict else s


def schema(buttons: tuple[str, ...], strict: bool = False, reply: bool = False, compact: bool = False,
           max_presses: int = MAX_PRESSES, now: bool = False) -> dict:
    """The reply schema; the button enum is the running console's buttons. reply makes "reply" required (an
    operator turn). strict is the form remote endpoints need (_strict). compact sends one notebook-op object instead of an anyOf (_notebook_op). max_presses is the presses array's limit (run setting press_cap). now adds the required "now" field (run setting screen_now)."""
    s = {
        "type": "object",
        "properties": {
            "thought": {"type": "string"},
            "expect": {"type": "string"},
            **({"now": {"type": "string"}} if now else {}),
            "presses": {
                "type": "array",
                "maxItems": max_presses,
                # each press needs buttons, a wait or a routine, so {} can't be sent; empty buttons stay allowed
                # (minItems 1 made the model invent a button when it meant to wait)
                "items": _press_item(buttons),
            },
            "notebook": {"type": "array", "items": _notebook_op(buttons, strict, compact)},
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
        "required": ["thought", "expect", "presses"],
        "additionalProperties": False,
    }
    if reply:
        s["required"] = ["thought", "expect", "presses", "reply"]
    if now:
        s["required"].insert(s["required"].index("expect") + 1, "now")  # strict forms keep this order
    return _strict(s) if strict else s


@dataclass(frozen=True)
class Turn:
    thought: str
    buttons: list[str]  # e.g. ["A", "B+UP"]
    expect: str
    screen_changed: bool | None  # did the screen change before the next turn? None = not known yet
    notebook: list[str]  # describe_op strings of the ops sent that turn
    goal: str = ""  # the notebook goal after this turn's ops
    repeats: tuple[str, ...] = ()  # repeat outcomes of this turn's presses (buttons.repeat_note), filled in at the next turn
    press_outcomes: tuple[bool, ...] | None = None  # per press, in buttons order: did the screen change over it (GameLoop.outcome_log)? None = not known; filled in at the next turn
    press_regions: tuple[tuple[bool, tuple[tuple[int, int, int, int], ...], bool], ...] | None = None  # per press, in buttons order: (changed, grid boxes that changed, changed most of the screen) (GameLoop.outcome_log); None = not known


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
    platform: object  # the running emulator's Platform (pimlo.platform): buttons, grid, memory width
    recent_turns: list[Turn] = field(default_factory=list)
    operator_new: list[str] = field(default_factory=list)  # operator messages not yet answered, oldest first
    operator_history: list[tuple[str, str]] = field(default_factory=list)  # (who, text), oldest first
    operator_latest: str = ""  # the newest operator message, shown on turns with no new message
    operator_latest_turns: int = 0  # turns after this one that operator_latest will still be shown
    run_dir: Path | None = None  # where last_prompt.json is written; None = don't write it
    on_presses: Callable[[list[Press], str], None] | None = None  # called once, as soon as the reply's presses are complete, with the presses and the thought parsed so far
    screen_visit: Visit | None = None  # this turn's screen in the run's screen memory; None = no line
    idle_memory: list[tuple[dict[int, int], dict[int, int]]] = field(default_factory=list)  # (before, after) memory of recent turns' idle windows (turn start to just before its first press, nothing pressed), only the bytes that changed (memory.NoiseFilter.observe_idle)
    affordances: list[ActionStats] | None = None  # press sets recorded on this turn's screen (affordances.Affordances.lookup); None or [] = no line
    goal_age: int = 0  # turns under the current goal topic (StuckFlag.goal_age)
    goal_trips: int = 0  # stuck trips under the current goal topic (StuckFlag.goal_trips)
    stuck_reason: str | None = None  # why the stuck flag tripped (StuckFlag.reason: "repeat", "unchanged" or "goal"); None = not known, a generic line
    stuck_count: int = 0  # the count that tripped it (StuckFlag.count)
    motion: MotionSummary | None = None  # the view's movement over recent turns (motion.Odometer.summary); None = no line
    fixed_region: tuple[int, tuple[tuple[int, int, int, int], ...]] | None = None  # (scrolling presses remembered, boxes) from motion.FixedRegion.region(); None = no line
    game_facts: list[dict] = field(default_factory=list)  # the game plug-in's typed fact records (probe "facts"; see game_facts); each shown while run setting facts_<key> is on
    previous_frame: object = None  # the frame the model saw on its previous finished turn; None when there is none, e.g. the first turn of a process; shown first when run setting before_after is on
    reflect: bool = False  # this is a review turn (run setting reflect): the reply may hold only a thought and notebook operations, and the prompt lists all recent turns
    dwell: DwellSummary | None = None  # time and positions in the current area (game_facts.Dwell.summary); shown while facts_dwell is on
    previous_now: str = ""  # the previous reply's now field, shown once while run setting screen_now is on; "" = no line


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
    ttft_s: float | None = None  # seconds to the first streamed token (PlanResult.ttft_s); None when not measured
    finish_reason: str | None = None  # the server's finish_reason; "length" on a cut-off reply, None on other failures
    now: str = ""  # the reply's one-line now field (run setting screen_now); "" when off or absent


def _region_mark(button: str, region: tuple[bool, tuple[tuple[int, int, int, int], ...], bool]) -> str:
    changed, boxes, most = region
    if not changed:
        return f"{button} (no change)"
    if most:
        return f"{button} (changed most of the screen)"
    return f"{button} (changed {cells_text(boxes)})" if boxes else f"{button} (changed)"


def _turn_line(t: Turn, texts: dict[str, str], press_outcomes: bool = False, press_locations: bool = False) -> str:
    def clip(s: str, n: int) -> str:
        return " ".join(s.split())[:n]  # one line per turn, whatever the model wrote

    changed = {True: "yes", False: "no", None: "not yet"}[t.screen_changed]
    regions = t.press_regions if press_locations and t.press_regions is not None and len(t.press_regions) == len(t.buttons) else None
    marks = t.press_outcomes if press_outcomes and t.press_outcomes is not None and len(t.press_outcomes) == len(t.buttons) else None
    if regions is not None:  # run setting press_locations (takes precedence over press_outcomes): each press with the grid cells it changed
        pressed = ", ".join(_region_mark(b, r) for b, r in zip(t.buttons, regions)) or "-"
    elif marks is None:
        pressed = ", ".join(t.buttons) or "-"
    else:  # run setting press_outcomes: each press with what it did to the screen
        pressed = ", ".join(f"{b} ({'changed' if c else 'no change'})" for b, c in zip(t.buttons, marks)) or "-"
    if t.repeats:
        pressed += " (" + "; ".join(t.repeats) + ")"
    # old thought left out: the model copied it instead of reading the screen (docs/measurements/2026-11-thought-lag.md)
    return prompts.fill(texts["turn_line"], {
        "pressed": pressed,
        "expected": clip(t.expect, 120) or "-",
        "changed": changed,
        "notebook": "; ".join(t.notebook) or "-",
    })


def _is_no_reply(text: str) -> bool:
    return text.strip().strip("\"'").strip().rstrip(".!").lower() in {"", "none", "null", "{}", "[]"}


def _press_counts(turns: list[Turn], buttons: tuple[str, ...]) -> str:
    singles = dict.fromkeys(buttons, 0)
    combos: dict[str, int] = {}
    for t in turns:
        for b in t.buttons:
            b = b.split(" x")[0]  # "LEFT x8" counts as one LEFT press
            if "+" in b:
                combos[b] = combos.get(b, 0) + 1
            elif b in singles:
                singles[b] += 1
    line = ", ".join(f"{b} {singles[b]}" for b in sorted(buttons, key=lambda b: -singles[b]))
    if combos:
        line += "; together: " + ", ".join(
            f"{b} {n}" for b, n in sorted(combos.items(), key=lambda kv: (-kv[1], kv[0])))
    return line


def build_sections(inp: TurnInput, texts: dict[str, str] | None = None, memory_diffs: bool = True,
                   affordances: bool = True, goal_staleness: bool = True,
                   movement_summary: bool = False, facts_on: frozenset[str] = frozenset(),
                   show_removed: bool = False, facts_names: bool = False, press_outcomes: bool = False,
                   before_after: bool = False, reflect: bool = False, press_locations: bool = False,
                   fixed_region: bool = False, max_presses: int | None = None, screen_now: bool = False) -> list[str]:
    """The turn prompt as up to three groups (operator, notebook, the rest), each joined by a blank line.
    memory_diffs=False leaves out the memory bytes that changed (an admin-page switch).
    affordances=False leaves out the "on this screen before" line (an admin-page switch).
    goal_staleness=False leaves out the "goal has not changed" line (an admin-page switch).
    movement_summary=True adds the view movement line (an admin-page switch).
    show_removed=True lists the last 5 entries that left the notebook, under it (an admin-page switch).
    press_outcomes=True marks each press in the recent turns with whether the screen changed over it (an admin-page switch).
    before_after=True closes with the two-image request (turn_closing_pair) because this turn carries two images.
    reflect=True lists all recent turns and closes with the review-turn request (turn_reflect).
    press_locations=True marks each press in the recent turns with the grid cells it changed (an admin-page switch; wins over press_outcomes).
    fixed_region=True adds the line naming the grid cells that stayed in place while the picture scrolled (an admin-page switch).
    max_presses=N makes the closing request say "Choose up to N button presses" (run setting press_cap).
    facts_on: the fact keys whose run setting facts_<key> is on; their game facts (and the time-here line for "dwell") are shown as one block.
    facts_names: show the names the game supplies instead of neutral ids.
    screen_now=True shows previous_now once, first in the notebook group (run setting screen_now)."""
    texts = prompts.defaults() if texts is None else texts
    parts = []
    latest = bool(inp.operator_latest) and not inp.operator_new  # shown above; its history entry is dropped
    if latest:
        parts.append(prompts.fill(texts["turn_operator_latest"], {"message": inp.operator_latest, "turns": str(inp.operator_latest_turns)}))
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
    if screen_now and inp.previous_now:
        parts.append(prompts.fill(texts["turn_now"], {"now": inp.previous_now}))
    if rendered := inp.notebook.render():
        parts.append(prompts.fill(texts["turn_notebook"], {"notebook": rendered}))
    if show_removed and (removed := inp.notebook.removed_lines()):
        parts.append(prompts.fill(texts["turn_removed"], {"removed": removed}))
    nb_end = len(parts)
    if inp.recent_turns:
        recent = inp.recent_turns if reflect else inp.recent_turns[-MAX_RECENT_TURNS:]
        parts.append(prompts.fill(texts["turn_recent"], {"turns": "\n".join(_turn_line(t, texts, press_outcomes, press_locations) for t in recent)}))
        goal, goal_turns = inp.notebook.goal or "", 0
        for t in reversed(inp.recent_turns):
            if t.goal != goal:
                break
            goal_turns += 1
        parts.append(prompts.fill(texts["turn_presses"], {
            "turns": str(len(inp.recent_turns)), "counts": _press_counts(inp.recent_turns, inp.platform.buttons),
            "goal_turns": str(goal_turns)}))
    if inp.actions:
        parts.append(prompts.fill(texts["turn_actions"], {"actions": "\n".join(inp.actions[-10:])}))
    parts.append(prompts.fill(texts["turn_screen_changed"], {"changed": "yes" if inp.screen_changed else "no"}))
    if inp.screen_visit is not None:
        parts.append(prompt_line(inp.screen_visit, texts))
    if facts_on and (facts := game_facts.prompt_block(inp.game_facts, inp.dwell, facts_on, facts_names, texts)):
        parts.append(facts)
    if movement_summary and inp.motion is not None:
        parts.append(motion_line(inp.motion, texts, inp.platform.grid_px))
    if fixed_region and inp.fixed_region is not None:
        n, boxes = inp.fixed_region
        parts.append(prompts.fill(texts["turn_fixed_region"], {"n": str(n), "where": cells_text(boxes)}))
    if affordances and inp.affordances:
        line = affordance_line(inp.affordances, inp.platform.buttons, texts["turn_affordances"])
        if line is not None:
            parts.append(line)
    if inp.stuck:
        why_id = f"turn_stuck_{inp.stuck_reason}" if inp.stuck_reason in ("repeat", "unchanged", "goal") else "turn_stuck_generic"
        why = prompts.fill(texts[why_id], {"count": str(inp.stuck_count)})
        parts.append(prompts.fill(texts["turn_stuck"], {"why": why}))
    stale_goal = " ".join((inp.notebook.goal or "").split())
    if goal_staleness and stale_goal and inp.goal_trips >= GOAL_STALE_TRIPS:
        parts.append(prompts.fill(texts["turn_goal_stale"], {
            "goal": stale_goal[:120], "turns": str(inp.goal_age), "trips": str(inp.goal_trips)}))
    if memory_diffs and inp.previous_memory is not None:
        noise = NoiseFilter()
        noise.observe(inp.recent_memory)
        noise.observe_idle(inp.idle_memory)
        changes = [c for c in diff_memory(inp.previous_memory, inp.obs.memory) if not noise.is_noise(c.address)]
        if changes:
            parts.append(prompts.fill(texts["turn_memory"], {"changes": format_changes(changes, cap=MEMORY_LIST_CAP, digits=inp.platform.address_digits)}))
    if inp.read_results:
        parts.append(prompts.fill(texts["turn_reads"], {"reads": inp.read_results}))
    if inp.feedback:
        parts.append(prompts.fill(texts["turn_problems"], {"problems": "\n".join(inp.feedback)}))
    if reflect:
        parts.append(prompts.fill(texts["turn_reflect"], {"turns": str(len(inp.recent_turns))}))
    else:
        closing = "turn_closing_pair" if before_after else "turn_closing"
        text = prompts.fill(texts[closing], {"grid_px": str(inp.platform.grid_px)})
        if max_presses is not None:
            text = text.replace("Choose up to 12 button presses", f"Choose up to {max_presses} button presses")
        parts.append(text)
    groups = [parts[:op_end], parts[op_end:nb_end], parts[nb_end:]]
    return ["\n\n".join(g) for g in groups if g]


def build_prompt(inp: TurnInput, texts: dict[str, str] | None = None) -> tuple[str, bytes]:
    return "\n\n".join(build_sections(inp, texts)), grid_png(inp.obs.frame, every=inp.platform.grid_px)


def _drop_nulls(v):
    """v without null-valued object keys, at any depth: a strict-mode reply writes null for every field it leaves out."""
    if isinstance(v, dict):
        return {k: _drop_nulls(x) for k, x in v.items() if x is not None}
    if isinstance(v, list):
        return [_drop_nulls(x) for x in v]
    return v


def _items(data: dict, key: str, problems: list[str]) -> list:
    value = data.get(key)
    if value is None:
        return []
    if isinstance(value, list):
        return value
    problems.append(f"{key} must be a list")
    return []


def parse_presses(items: list, notebook: Notebook, platform, problems: list[str], max_presses: int = MAX_PRESSES) -> list[Press]:
    presses: list[Press] = []
    for item in items:
        try:
            if isinstance(item, dict) and "routine" in item:
                if item["routine"] not in notebook.routines:
                    raise ValueError(f"unknown routine {item['routine']!r}")
                routine = notebook.routines[item["routine"]]
                for p in routine:
                    p.validate(platform)  # a routine saved under other limits must never reach the game loop
                presses += routine
            else:
                presses.append(_press(item, platform))  # _press validates against the platform
        except (ValueError, TypeError) as e:
            problems.append(str(e))
    if len(presses) > max_presses:
        problems.append(f"too many presses; only the first {max_presses} were used")
        presses = presses[:max_presses]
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

    def __init__(self, notebook: Notebook, platform, on_presses, max_presses: int = MAX_PRESSES) -> None:
        self.notebook, self.platform, self.on_presses, self.max_presses = notebook, platform, on_presses, max_presses
        self.items: list | None = None  # the complete "presses" array, once seen
        self.presses: list[Press] = []
        self.thought = ""
        self.text = ""  # everything streamed so far

    def feed(self, text: str) -> None:
        self.text = text
        if self.items is not None:
            return
        fields = normalise_keys(_drop_nulls(_top_level_fields(text)), [])  # parse() reports the problems
        if "presses" not in fields:
            return
        thought = fields.get("thought")
        self.thought = thought if isinstance(thought, str) else ""
        items = fields["presses"]
        self.items = items if isinstance(items, list) else []
        self.presses = parse_presses(self.items, self.notebook, self.platform, [], self.max_presses)
        if self.presses and self.on_presses is not None:
            self.on_presses(list(self.presses), self.thought)


def _prefix_len(a: str, b: str) -> int:
    n = 0
    for x, y in zip(a, b):
        if x != y:
            break
        n += 1
    return n


def _edit_distance(a: str, b: str) -> int:
    """Levenshtein distance."""
    prev = list(range(len(b) + 1))
    for i, x in enumerate(a, 1):
        cur = [i]
        for j, y in enumerate(b, 1):
            cur.append(min(prev[j] + 1, cur[j - 1] + 1, prev[j - 1] + (x != y)))
        prev = cur
    return prev[-1]


def _repair(n: str) -> str | None:
    """The one reply key that n is a near miss of (sharing its first 4 letters, or within 2 edits), else None.
    Only the module KEYS are repaired to: "now" is accepted as an exact key only (it is one edit from "not" and two from "note")."""
    hits = {k for k in KEYS if _prefix_len(n, k) >= 4 or _edit_distance(n, k) <= 2}
    return hits.pop() if len(hits) == 1 else None


def _key_name(k, keys: tuple[str, ...] = KEYS) -> str | None:
    if not isinstance(k, str):
        return None
    n = re.sub(r"[\s\-]+", "_", k.strip().lower())
    return n if n in keys else _repair(n)


def normalise_keys(data: dict, problems: list[str], keys: tuple[str, ...] = KEYS) -> dict:
    """Maps near-miss top-level keys ("notebook-op", "Expect ", "expected") to keys and reports each repair; an exact key always wins, and unknown keys are reported."""
    out = {k: v for k, v in data.items() if k in keys}
    for k, v in data.items():
        if k in keys:
            continue
        n = _key_name(k, keys)
        if n is not None and n not in out:
            out[n] = v
            problems.append(f"field {k!r} read as {n!r}")
        else:
            problems.append(f"unknown field {k!r} ignored; use: {', '.join(keys)}")
    return out


NOW_MAX_CHARS = 300  # one line; a runaway reply must not fill the next prompt


def parse(data: dict, notebook: Notebook, platform, max_presses: int = MAX_PRESSES, now: bool = False) -> SlowDecision:
    problems: list[str] = []
    if not isinstance(data, dict):
        problems.append("reply was not a JSON object")
        data = {}
    data = _drop_nulls(data)
    data = normalise_keys(data, problems, (KEYS + ("now",)) if now else KEYS)
    presses = parse_presses(_items(data, "presses", problems), notebook, platform, problems, max_presses)
    reads: list[tuple[int, int]] = []
    total = 0
    for item in _items(data, "read", problems):
        try:
            start, length = parse_address(item["start"], platform), item["length"]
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
    shown_now = data.get("now")
    return SlowDecision(str(data.get("thought", "")), presses, ops, reads, problems, "", 0.0, None, None,
                        expect=expect if isinstance(expect, str) else "",
                        reply=reply if isinstance(reply, str) else "",
                        now=" ".join(shown_now.split())[:NOW_MAX_CHARS] if now and isinstance(shown_now, str) else "")


def serve_reads(memory: dict[int, int], reads: list[tuple[int, int]], digits: int) -> str:
    return "\n".join(
        f"{start:0{digits}X}: " + " ".join(f"{memory[a]:02X}" if a in memory else "unmapped" for a in range(start, start + n))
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
        system = self.system if self.system is not None else texts["player_brief"]
        settings = run_settings.load(inp.run_dir)  # read every turn: the admin switches apply next turn
        memory_diffs, affordances = settings["memory_diffs"], settings["affordances"]
        goal_staleness = settings["goal_staleness"]
        movement_summary = settings["movement_summary"]
        show_removed = settings["show_removed"]
        press_outcomes = settings["press_outcomes"]
        before_after = settings["before_after"]
        reflect = inp.reflect
        thinking = settings["thinking"] or (settings["thinking_escalated"] and escalate and not inp.reflect)  # a review turn is not an escalation
        press_locations, fixed_region = settings["press_locations"], settings["fixed_region"]
        press_cap = settings["press_cap"]
        cap = PRESS_CAP if press_cap else MAX_PRESSES
        screen_now = settings["screen_now"]
        facts_on = game_facts.enabled(settings)
        facts_names = game_facts.names_on(settings)
        if not memory_diffs:
            system = without_memory_diffs(system)
        if not affordances:
            system = without_affordances(system)
        if not settings["repeat_presses"]:
            system = without_repeat(system)
        if not movement_summary:
            system = without_movement_summary(system)
        if not settings["button_labels_note"]:
            system = without_button_labels_note(system)
        if not facts_on:
            system = without_game_facts(system)
        if not show_removed:
            system = without_show_removed(system)
        if not press_outcomes:
            system = without_press_outcomes(system)
        if not before_after:
            system = without_before_after(system)
        if not press_locations:
            system = without_press_locations(system)
        if not fixed_region:
            system = without_fixed_region(system)
        if press_cap:
            system = with_press_cap(system, PRESS_CAP)
        if not settings["reflect"]:
            system = without_reflect(system)
        if not screen_now:
            system = without_screen_now(system)
        if self.system is None:
            system = player_brief(inp.platform, system)
        pair = before_after and inp.previous_frame is not None  # this turn sends two images
        sections = build_sections(inp, texts, memory_diffs, affordances, goal_staleness,
                                  movement_summary=movement_summary, facts_on=facts_on, show_removed=show_removed,
                                  facts_names=facts_names, press_outcomes=press_outcomes,
                                  before_after=pair, reflect=reflect, press_locations=press_locations,
                                  fixed_region=fixed_region, max_presses=PRESS_CAP if press_cap else None,
                                  screen_now=screen_now)
        text = "\n\n".join(sections)
        prompt = {"t": time.time(), "system": system, "user": text}
        png = grid_png(inp.obs.frame, every=inp.platform.grid_px)
        if pair:  # the earlier screen first, then the current one
            png = [grid_png(inp.previous_frame, every=inp.platform.grid_px), png]
        if inp.run_dir is not None:  # the exact prompt of the latest turn, for the admin page
            record = {"t": prompt["t"], "model": model, "system": system, "user": text}
            try:
                _write_last_prompt(inp.run_dir / "last_prompt.json", record)
            except (OSError, ValueError) as e:  # ValueError: a lone surrogate in operator text
                prompt_problems.append(f"could not write last_prompt.json: {e}")
        # an operator message must get a "reply"; a profile with strict_schema gets the strict form (every key listed, optional ones nullable); compact_schema gets one notebook-op object instead of an anyOf
        strict, compact = strict_schema(model), compact_schema(model)
        call_schema = (reflect_schema(inp.platform.buttons, strict=strict, compact=compact) if reflect
                       else schema(inp.platform.buttons, strict=strict, reply=bool(inp.operator_new), compact=compact,
                                   max_presses=cap, now=screen_now))
        watcher = _PressWatcher(inp.notebook, inp.platform, None if inp.reflect else inp.on_presses, cap)  # a review turn never presses, even if a reply ignores its schema
        try:
            res = client.complete_json(system, sections, png, call_schema, reasoning="on" if thinking else "off",
                                       on_partial=watcher.feed,
                                       max_tokens=THINKING_MAX_TOKENS if thinking else MAX_REPLY_TOKENS)
        except PlannerError as e:
            # a cut-off reply still reports how long the call ran and what the server counted
            lat, pt, ct = (e.latency_s, e.prompt_tokens, e.completion_tokens) if isinstance(e, ReplyCutOff) \
                else (0.0, None, None)
            ttft, finish = (e.ttft_s, "length") if isinstance(e, ReplyCutOff) else (None, None)
            if watcher.presses:  # already handed to the bot: report the cut-off as feedback, keep the presses
                partial = {"thought": watcher.thought, "presses": watcher.items}
                d = parse(partial, inp.notebook, inp.platform, cap, now=screen_now and not reflect)
                d.model = model
                d.latency_s, d.prompt_tokens, d.completion_tokens = lat, pt, ct
                d.ttft_s, d.finish_reason = ttft, finish
                d.problems = [*prompt_problems, *d.problems,
                              f"your reply was cut off after its presses ({e}); the rest of it was lost"]
                d.prompt, d.answer = prompt, {**partial, "cut_off_tail": watcher.text[-CUT_OFF_TAIL_CHARS:]}
                return d
            return SlowDecision("", [], [], [], [*prompt_problems, f"planner call failed: {e}"], model, lat, pt, ct,
                                prompt=prompt,
                                answer={"cut_off_tail": watcher.text[-CUT_OFF_TAIL_CHARS:]} if watcher.text else None,
                                ttft_s=ttft, finish_reason=finish)
        d = parse(res.data, inp.notebook, inp.platform, cap, now=screen_now and not reflect)
        d.prompt, d.answer = prompt, res.data
        # a reply only answers a new operator message; junk replies crowded out the operator's directions
        if not inp.operator_new or _is_no_reply(d.reply):
            d.reply = ""
        d.model, d.latency_s, d.prompt_tokens = model, res.latency_s, res.prompt_tokens
        d.completion_tokens = res.completion_tokens
        d.ttft_s, d.finish_reason = res.ttft_s, res.finish_reason
        d.problems = [*prompt_problems, *d.problems, *([TRAILING_TEXT_PROBLEM] if res.trailing_text else [])]
        return d
