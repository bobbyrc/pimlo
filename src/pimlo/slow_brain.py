"""Slow brain: one observation plus the bot's own notebook -> one Bonsai call -> a parsed decision.

Generic method text only; knows nothing about any game. A bad answer item is dropped and reported
back in `problems` (fed into the next prompt); a failed call yields an empty decision, never raises.
"""

import copy
from dataclasses import dataclass

from pimlo.buttons import Press
from pimlo.memory import NoiseFilter, diff_memory, format_changes
from pimlo.notebook import BUTTONS, MAX_PRESSES, Notebook, _press, parse_address
from pimlo.planner_client import PlannerClient, PlannerError
from pimlo.screen import grid_png

MAX_READ_BYTES = 2048
SYSTEM = (
    "You are playing an unknown video game on a handheld console. Nobody has told you anything about "
    "it; you learn only by playing and by keeping your own notebook. Rules: whenever the game asks "
    "for your name, use pimlo. Save your progress in the game regularly. Your mistakes stand; there "
    "are no do-overs. Keep your notebook truthful: write a belief only after you have tested it, vote "
    "it up when it holds again and down when it fails. To learn what a memory byte means, press one "
    "button, see which bytes changed, then press the opposite button and check they change back. "
    "Reply in JSON."
)
SCHEMA = {
    "type": "object",
    "properties": {
        "thought": {"type": "string"},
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
    },
    "required": ["thought", "presses"],
}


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


def build_prompt(inp: LookInput) -> tuple[str, bytes]:
    parts = []
    if rendered := inp.notebook.render():
        parts.append(f"Your notebook:\n{rendered}")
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
    return SlowDecision(str(data.get("thought", "")), presses, ops, reads, problems, "", 0.0, None)


def serve_reads(memory: dict[int, int], reads: list[tuple[int, int]]) -> str:
    return "\n".join(
        f"{start:04X}: " + " ".join(f"{memory[a]:02X}" if a in memory else "unmapped" for a in range(start, start + n))
        for start, n in reads
    )


class SlowBrain:
    def __init__(self, client: PlannerClient, settings) -> None:
        self.client, self.settings = client, settings

    def look(self, inp: LookInput, escalate: bool) -> SlowDecision:
        model = self.settings.escalation_model if escalate else self.settings.slow_model
        client = copy.copy(self.client)  # per-call model without mutating the shared client
        client.model = model
        text, png = build_prompt(inp)
        try:
            res = client.complete_json(SYSTEM, text, png, SCHEMA, reasoning="off")
        except PlannerError as e:
            return SlowDecision("", [], [], [], [f"planner call failed: {e}"], model, 0.0, None)
        d = parse(res.data, inp.notebook, BUTTONS)
        d.model, d.latency_s, d.prompt_tokens = model, res.latency_s, res.prompt_tokens
        return d
