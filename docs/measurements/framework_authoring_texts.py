"""Frozen texts and reply schemas for the framework-mode authoring experiment (design data, no product code).

Two builder briefs describe two ways for a model to build a tool the player can call: a declarative tool
(steps the harness interprets: option a of the framework-mode spec) and a Python function run in a sandbox
(option b). Both give the tool the same view of the game: named memory bytes and whether the screen changed.
Placeholders in braces are filled from the emulator's Platform with pimlo.brief.platform_values (str.replace,
as player_brief does), so the literal JSON braces need no escaping. Game-agnostic: no game or genre words.

Spec: docs/superpowers/specs/2026-11-12-framework-mode-design.md. Results: docs/measurements/2026-11-framework-authoring.md.
"""

HEAD = """You are the builder on pimlo's team. pimlo is an AI playing a video game on an emulator, live on stream; the team's goal is to beat the game. Nobody tells the team anything about this game: not its name, its rules or its controls. A player on the team looks at the screen once a turn and sends button presses. You never press buttons yourself. You build tools the player can call in place of presses, so that it can do what it is trying to do more reliably than by counting presses blind. A tool runs inside the emulator and can look at memory and the screen after every press, and stop when something is true; the player cannot, because it sees the screen only once a turn.

You get what the player saw on its latest turn: the screen (with a faint grid every {grid_px} pixels), its notebook, its recent turns and the memory bytes that changed. Work out what the player is trying to do and what keeps going wrong, then build one tool for it.

CONTROLS
Buttons: {buttons}. The game runs at {fps} frames per second. A press holds its buttons for hold frames (1-{max_hold}; about {tap} is a tap) and then pauses for wait frames (0-{max_wait}). Buttons listed together are pressed at the same time.
"""

DSL = HEAD + """
TOOLS
A tool is {"name": "...", "purpose": "...", "params": [...], "steps": [...]}. name is lowercase letters, digits and _. purpose is one sentence: what the tool does and when to use it. params names up to 3 whole-number arguments the caller gives on each call. steps run in order, up to 12 of them:
{"do": "press", "buttons": ["{example_button}"], "hold": {tap}, "wait": 4, "times": 3} presses the buttons times times in a row (1-16; default 1). "times_from": "n" takes the count from the argument n instead. hold defaults to {tap} and wait to 0.
{"do": "until", "buttons": ["RIGHT"], "when": {...}, "max": 10} presses the buttons, lets the screen settle, and repeats until the condition in "when" is true, at most max presses (1-32; default 16). If it is still not true after max presses, the tool stops there.
{"do": "check", "when": {...}} stops the tool unless the condition is true now.
After every press a tool waits {repeat_settle} frames for the game to settle before it looks.
A condition ("when") is one of:
{"byte": "x", "is": "==", "value": 40}: the named memory byte x compared with a number; "is" is one of ==, !=, <, >, <=, >=. "value_from": "n" compares with the argument n instead of a fixed number.
{"screen": "changed"} or {"screen": "same"}: whether the screen differs from how it was just before the latest press (in a check: just before the tool started).
A byte must be named before a tool can use it: "names": [{"name": "x", "address": "{hex_address}"}] names the byte at that address, with {hex_digits} hex digits in place of {hex_address}; the readable addresses are {memory}. Bytes the player named in its notebook can be used too. A tool runs at most 64 presses in total. If a step cannot run, the tool stops and the player is told which step stopped it and why. Memory is read-only.
Example (made up): you see that one byte goes up by 1 each time RIGHT is pressed, so you name it "x" and build {"name": "right_until", "purpose": "Press RIGHT until x equals the argument target.", "params": ["target"], "steps": [{"do": "until", "buttons": ["RIGHT"], "when": {"byte": "x", "is": "==", "value_from": "target"}, "max": 16}]}. The player calls it with {"tool": "right_until", "args": [{"param": "target", "value": 40}]}.

Reply in JSON on one line, without indentation, with "thought" (one short sentence: what the player is trying to do and what your tool fixes), "names" (the bytes to name; may be empty), "tools" (the one tool), "call" (how the player should call it now: {"tool": "...", "args": [...]}) and "expect" (one short sentence: what the screen will show after that call)."""

PY = HEAD + """
TOOLS
A tool is a Python function you write: {"name": "...", "purpose": "...", "params": [...], "code": "..."}. name is lowercase letters, digits and _. purpose is one sentence: what the tool does and when to use it. params names up to 3 whole-number arguments the caller gives on each call. code defines def run(game, ...) with one argument per param, after game.
The game object has two methods:
game.press(buttons, hold={tap}, wait=0) presses the buttons (a list of names such as ["{example_button}"]) for hold frames, pauses wait frames, then waits {repeat_settle} frames for the game to settle, and returns True if the screen changed over the press, else False.
game.read(address) returns the value (0-255) of one memory byte; address is a number such as 0x{hex_address}, with {hex_digits} hex digits in place of {hex_address}. The readable addresses are {memory}. Memory is read-only.
The code runs in a sandbox: plain Python 3 with no import, no files and no network, at most 64 presses and 5 seconds of computing per run. An error or a limit stops the tool, and the player is told the error.
Example (made up): you see that the byte at one address goes up by 1 each time RIGHT is pressed, so you write
def run(game, target):
    for _ in range(16):
        if game.read(0x{hex_address}) == target:
            return
        game.press(["RIGHT"])
with that byte's address in place of {hex_address}. The player calls it with {"tool": "right_until", "args": [{"param": "target", "value": 40}]}.

Reply in JSON on one line, without indentation, with "thought" (one short sentence: what the player is trying to do and what your tool fixes), "tools" (the one tool), "call" (how the player should call it now: {"tool": "...", "args": [...]}) and "expect" (one short sentence: what the screen will show after that call)."""

# Header put before the archived player-turn text, and the closing user line after it.
TURN_HEAD = "THE PLAYER'S LATEST TURN (what it was shown)"
CLOSING = ("That was the player's latest turn; the image is its screen now. Build one tool that helps the player with "
           "what it is trying to do now, and say how it should call it.")

_S = {"type": "string"}
_I = {"type": "integer"}
_ARGS = {"type": "array", "maxItems": 3, "items": {"type": "object", "additionalProperties": False,
                                                  "properties": {"param": _S, "value": _I}, "required": ["param", "value"]}}
_CALL = {"type": "object", "additionalProperties": False, "properties": {"tool": _S, "args": _ARGS},
         "required": ["tool", "args"]}
_PARAMS = {"type": "array", "maxItems": 3, "items": _S}


def dsl_schema(buttons) -> dict:
    """Reply schema for the declarative variant: no anyOf at all (the bt0 grammar engine allows at most 8)."""
    btns = {"type": "array", "minItems": 1, "items": {"type": "string", "enum": list(buttons)}}
    when = {"type": "object", "additionalProperties": False,
            "properties": {"byte": _S, "is": {"type": "string", "enum": ["==", "!=", "<", ">", "<=", ">="]},
                           "value": _I, "value_from": _S, "screen": {"type": "string", "enum": ["changed", "same"]}}}
    step = {"type": "object", "additionalProperties": False,
            "properties": {"do": {"type": "string", "enum": ["press", "until", "check"]}, "buttons": btns,
                           "hold": _I, "wait": _I, "times": _I, "times_from": _S, "when": when, "max": _I},
            "required": ["do"]}
    tool = {"type": "object", "additionalProperties": False,
            "properties": {"name": _S, "purpose": _S, "params": _PARAMS,
                           "steps": {"type": "array", "minItems": 1, "maxItems": 12, "items": step}},
            "required": ["name", "purpose", "params", "steps"]}
    name = {"type": "object", "additionalProperties": False, "properties": {"name": _S, "address": _S},
            "required": ["name", "address"]}
    return {"type": "object", "additionalProperties": False,
            "properties": {"thought": _S, "names": {"type": "array", "maxItems": 4, "items": name},
                           "tools": {"type": "array", "minItems": 1, "maxItems": 1, "items": tool},
                           "call": _CALL, "expect": _S},
            "required": ["thought", "names", "tools", "call", "expect"]}


def py_schema() -> dict:
    """Reply schema for the Python variant."""
    tool = {"type": "object", "additionalProperties": False,
            "properties": {"name": _S, "purpose": _S, "params": _PARAMS, "code": _S},
            "required": ["name", "purpose", "params", "code"]}
    return {"type": "object", "additionalProperties": False,
            "properties": {"thought": _S, "tools": {"type": "array", "minItems": 1, "maxItems": 1, "items": tool},
                           "call": _CALL, "expect": _S},
            "required": ["thought", "tools", "call", "expect"]}


# Limits both variants enforce when a tool runs (scorer). Defaults: hold = Platform.tap, wait = 0.
TOTAL_PRESSES = 64
TIMES_MAX = 16
UNTIL_MAX = 32
UNTIL_DEFAULT = 16
STEPS_MAX = 12
PY_CPU_S = 5
PY_WALL_S = 30

# Phase 0b (iteration): what the builder is told after its tool ran, appended as a new user message after its
# own reply. Only generic, measured facts: no decoded game text ever goes here.
FEEDBACK = """WHAT YOUR TOOL DID
The player called it as you said. It ran from the screen in the image before, and the image below is the screen after it ran.
Stop: {stop}
Presses: {presses}
For each press: whether the screen changed over it, and up to 8 memory bytes that changed over it (smallest change first; bytes that also change while nothing is pressed are left out):
{lines}"""
FEEDBACK_REFUSED = """WHAT YOUR TOOL DID
Nothing ran: your reply could not be used ({refusal}). The image below is the screen now."""
CUT_OFF = "it was cut off at the reply limit before the JSON ended"
FIX_CLOSING = ("Fix your tool or build a better one for what the player is trying to do, and say how the player should "
               "call it now. Reply in the same JSON form as before.")
PER_PRESS_BYTES = 8
IDLE_PROBE_FRAMES = 60

# Final gate, task 2 ("walk until blocked"): the closing line in place of CLOSING. It names the behaviour the
# tool must have in interface terms only (a direction button, the screen and memory), never what is on screen.
CLOSING_WALK = ("That was the player's latest turn; the image is its screen now. The player wants a tool that keeps "
                "pressing one direction button until a press stops having any effect (the screen and memory stop "
                "changing) and then stops, instead of pressing a fixed number of times. Build that tool for the "
                "direction the player needs now, and say how it should call it.")
