"""Slow brain: one observation plus the bot's own notebook -> one Bonsai call -> a parsed decision.

Generic method text only; knows nothing about any game. A bad answer item is dropped and reported
back in `problems` (fed into the next prompt); a failed call yields an empty decision, never raises.
"""

import copy
from dataclasses import dataclass, field

from pimlo.brief import player_brief
from pimlo.buttons import Press
from pimlo.memory import NoiseFilter, diff_memory, format_changes
from pimlo.notebook import BUTTONS, MAX_PRESSES, Notebook, _press, parse_address
from pimlo.planner_client import PlannerClient, PlannerError
from pimlo.runtime import FPS
from pimlo.screen import grid_png

MAX_READ_BYTES = 2048
MAX_RECENT_TURNS = 6
MAX_OPERATOR_HISTORY = 8
MAX_HISTORY_CHARS = 300
SYSTEM = player_brief(BUTTONS, FPS)
SCHEMA = {
    "type": "object",
    "properties": {
        "thought": {"type": "string"},
        "expect": {"type": "string"},
        "presses": {
            "type": "array",
            "maxItems": 12,
            "items": {
                "type": "object",
                "properties": {
                    "buttons": {
                        "type": "array",
                        "items": {"type": "string", "enum": ["UP", "DOWN", "LEFT", "RIGHT", "A", "B", "START", "SELECT"]},
                    },
                    "hold": {"type": "integer"},
                    "wait": {"type": "integer"},
                    "routine": {"type": "string"},
                },
            },
        },
        "notebook": {"type": "array", "items": {"type": "object"}},
        "read": {
            "type": "array",
            "maxItems": 4,
            "items": {
                "type": "object",
                "properties": {"start": {"type": "string"}, "length": {"type": "integer"}},
                "required": ["start", "length"],
            },
        },
        "reply": {"type": "string"},
    },
    "required": ["thought", "presses"],
}


@dataclass(frozen=True)
class Turn:
    thought: str
    buttons: list[str]  # e.g. ["A", "B+UP"]
    expect: str
    screen_changed: bool | None  # did the screen change before the next look? None = not known yet
    notebook: list[str]  # describe_op strings of the ops sent that turn


@dataclass
class LookInput:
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
    operator_latest: str = ""  # the newest operator message, shown on looks with no new message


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


def _turn_line(t: Turn) -> str:
    def clip(s: str, n: int) -> str:
        return " ".join(s.split())[:n]  # one line per turn, whatever the model wrote

    changed = {True: "yes", False: "no", None: "not yet"}[t.screen_changed]
    return (f"- thought: {clip(t.thought, 160)} | pressed: {', '.join(t.buttons) or '-'} | "
            f"expected: {clip(t.expect, 120) or '-'} | screen changed after: {changed} | "
            f"notebook: {'; '.join(t.notebook) or '-'}")


def build_prompt(inp: LookInput) -> tuple[str, bytes]:
    parts = []
    latest = bool(inp.operator_latest) and not inp.operator_new  # shown above; its history entry is dropped
    if latest:
        parts.append("Your operator's latest instruction (keep following it until they say otherwise):\n"
                     + inp.operator_latest)
    if inp.operator_new:
        lines = "\n".join(" ".join(m.split()) for m in inp.operator_new)
        parts.append('New message from your operator (the person running this stream). Read it, follow it, '
                     f'and answer it in "reply":\n{lines}')
    history = list(inp.operator_history)
    if latest:
        same = [i for i, h in enumerate(history) if h == ("operator", inp.operator_latest)]
        if same:
            del history[same[-1]]
    if history:
        who = {"operator": "operator", "pimlo": "you"}
        hist = "\n".join(f"- {who.get(w, w)}: {' '.join(t.split())[:MAX_HISTORY_CHARS]}"
                         for w, t in history[-MAX_OPERATOR_HISTORY:])
        parts.append("Earlier conversation with your operator (oldest first):\n" + hist)
    if rendered := inp.notebook.render():
        parts.append(f"Your notebook:\n{rendered}")
    if inp.recent_turns:
        recent = inp.recent_turns[-MAX_RECENT_TURNS:]
        parts.append("Your recent turns (oldest first):\n" + "\n".join(_turn_line(t) for t in recent))
    if inp.actions:
        parts.append("Your last actions:\n" + "\n".join(inp.actions[-10:]))
    parts.append(f"Screen changed since your last look: {'yes' if inp.screen_changed else 'no'}")
    if inp.stuck:
        parts.append("You seem stuck: try something different.")
    if inp.previous_memory is not None:
        noise = NoiseFilter()
        noise.observe(inp.recent_memory)
        changes = [c for c in diff_memory(inp.previous_memory, inp.obs.memory) if not noise.is_noise(c.address)]
        if changes:
            parts.append(
                "Memory bytes that changed since your last look (old → new; bytes that change on "
                "their own are hidden):\n" + format_changes(changes, cap=80)
            )
    if inp.read_results:
        parts.append(f"Bytes you asked to read:\n{inp.read_results}")
    if inp.feedback:
        parts.append("Problems with your last answer:\n" + "\n".join(inp.feedback))
    parts.append(
        "Choose up to 12 button presses (or run a saved routine), update your notebook, and optionally "
        "ask to read memory next time. The image is the current screen with a faint grid every 16 pixels."
    )
    return "\n\n".join(parts), grid_png(inp.obs.frame)


def _items(data: dict, key: str, problems: list[str]) -> list:
    value = data.get(key)
    if value is None:
        return []
    if isinstance(value, list):
        return value
    problems.append(f"{key} must be a list")
    return []


def parse(data: dict, notebook: Notebook, valid_buttons) -> SlowDecision:
    problems: list[str] = []
    if not isinstance(data, dict):
        problems.append("reply was not a JSON object")
        data = {}
    presses: list[Press] = []
    for item in _items(data, "presses", problems):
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
    reads: list[tuple[int, int]] = []
    total = 0
    for item in _items(data, "read", problems):
        try:
            start, length = parse_address(item["start"]), item["length"]
            if not isinstance(length, int) or isinstance(length, bool) or length < 1:
                raise ValueError(f"bad read length {length!r}")
            if total + length > MAX_READ_BYTES:
                raise ValueError(f"read of {length} bytes dropped: at most {MAX_READ_BYTES} bytes per look")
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


class SlowBrain:
    def __init__(self, client: PlannerClient, settings, system: str = SYSTEM) -> None:
        self.client, self.settings, self.system = client, settings, system

    def look(self, inp: LookInput, escalate: bool) -> SlowDecision:
        model = self.settings.escalation_model if escalate else self.settings.slow_model
        client = copy.copy(self.client)  # per-call model without mutating the shared client
        client.model = model
        text, png = build_prompt(inp)
        schema = SCHEMA
        if inp.operator_new:  # an operator message must get a "reply"; copied so SCHEMA stays unchanged
            schema = {**SCHEMA, "required": [*SCHEMA["required"], "reply"]}
        try:
            res = client.complete_json(self.system, text, png, schema, reasoning="off")
        except PlannerError as e:
            return SlowDecision("", [], [], [], [f"planner call failed: {e}"], model, 0.0, None, None)
        d = parse(res.data, inp.notebook, BUTTONS)
        d.model, d.latency_s, d.prompt_tokens = model, res.latency_s, res.prompt_tokens
        d.completion_tokens = res.completion_tokens
        return d
