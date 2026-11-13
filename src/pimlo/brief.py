"""Player brief: the interface documentation the models get. Game-agnostic; console numbers come from the emulator's Platform.

Placeholders are filled with str.replace, so the literal JSON braces in the text need no escaping.
The text never names a console: other games run on other systems.
"""

from pimlo.notebook import NO_MEMORY, REFLECT_EVERY, readable

# The sentence the affordance switch (run setting affordances) adds to the EVIDENCE section and removes again.
_AFFORDANCE_SENTENCE = (
    'The line "On this screen before" counts what each set of presses you sent from this same screen led to '
    "earlier in this run: a new screen, another screen you have seen before, the same screen with something "
    "changed, or nothing changed at all. It also lists the buttons you have not pressed on their own on this "
    "screen yet: a button pressed only together with other buttons, or in the same turn as them, still counts as "
    "untried, because its effect cannot be told apart from theirs. "
    "It only reports what happened before; it is not advice, and a press can act differently another time, "
    "for example when it came too early."
)

# The sentence the movement switch (run setting movement_summary) adds to the EVIDENCE section and removes again.
_MOTION_SENTENCE = (
    'The movement line ("Your view moved ..." or "The screen changed completely ...") is measured from the screen '
    "alone: it counts how many grid squares the picture scrolled over your recent turns, and since you set your goal. "
    '"net" is how far you ended up from where you started, for example "3 left, 1 up net"; "walked" counts every '
    "square moved, so walked much larger than net means you went back and forth. When the whole screen changes at "
    "once, for example a new scene, a fade or a full-screen menu, the count starts again. It sees the picture scroll, "
    "not a figure moving across a still picture."
)

# The sentence the game-facts switches (run settings facts_*) add to the EVIDENCE section; removed when all are off.
_FACTS_SENTENCE = (
    'The "Game facts" lines are read from the game\'s memory by the harness, so they are accurate. They describe '
    'the present only and never say what to do. Names such as "area 38", "entity 4" and "counter 1" stand '
    'for things the game keeps: the same name always means the same thing. A grid cell (column, row) counts the grid\'s squares from (0, 0) '
    'at the top left of the screen.'
)

# The sentence the button-labels switch (run setting button_labels_note) adds under CONTROLS and removes again.
_LABELS_SENTENCE = "Button names are only labels: what each button does is decided by the game, so test each one."

# The sentence the removed-entries switch (run setting show_removed) adds under NOTEBOOK and removes again.
_REMOVED_SENTENCE = (
    'Under your notebook, "Recently removed" lists the last 5 entries that left it (voted out, forgotten, merged '
    "or dropped), newest first. They are gone: add one again only if this screen shows it holds."
)

# The sentence the reflect switch (run setting reflect) adds under NOTEBOOK and removes again.
_REFLECT_SENTENCE = (f"Every {REFLECT_EVERY} turns you get a review turn: you send no presses, only notebook operations, "
                     "and you see a longer list of your recent turns to check your notebook against.")

# The sentence the screen-now switch (run setting screen_now) adds under NOTEBOOK and removes again.
_NOW_SENTENCE = ('In "now" write one line: what you read on the screen this turn that your presses may change. Your next '
                 'turn shows it once, as your read of the previous screen, before your presses, and then it is gone. '
                 'Keep the notebook for facts that stay true.')
# The reply-line fragment the screen-now switch adds to the reply paragraph and removes again.
_NOW_REPLY = '"now" (one line: what you read on the screen now), '

# The sentence the press-outcomes switch (run setting press_outcomes) adds to the EVIDENCE section and removes again.
_PRESS_OUTCOMES_SENTENCE = (
    'In your recent turns each press is marked "(changed)" or "(no change)": whether the screen just before your '
    "next press (or, after the last press of a turn, a quarter second after it) differed from the screen just "
    "before this press, with a repeated press counted as one, so an effect that shows late is marked on the press after it."
)

# The sentence the press-locations switch (run setting press_locations) adds to the EVIDENCE section and removes again.
_PRESS_LOCATIONS_SENTENCE = (
    'In your recent turns each press says where the screen changed over it, as grid cells (column, row) counted from '
    '(0, 0) at the top left of the screen: "(changed column 5, row 3)", "(no change)", or "(changed most of the screen)". '
    "A repeated press counts as one, and an effect that shows late is marked on the press after it."
)

# The sentence the before-after switch (run setting before_after) adds to the EVIDENCE section and removes again.
_BEFORE_AFTER_SENTENCE = ("You get two images whenever there is an earlier one: the first is the screen as you saw it on your previous turn, the second is the screen now. What differs between them happened in between: your last presses, and the game running on its own.")

# The sentence the fixed-region switch (run setting fixed_region) adds to the EVIDENCE section and removes again.
_FIXED_REGION_SENTENCE = (
    "When the picture scrolled between your recent turns, a line names the grid cells (column, row, counted from (0, 0) at "
    "the top left of the screen) that stayed in place while the rest of the picture moved. It is measured from the screen "
    "alone, comparing the screen at the start of each turn with the one before, and it is left out when the picture did "
    "not scroll."
)

# The sentence the repeat switch (run setting repeat_presses) adds under CONTROLS and removes again.
_REPEAT_SENTENCE = (
    'A press can also repeat: {"buttons": ["RIGHT"], "repeat": 8} runs that press up to 8 times in a row (repeat is 1-16). '
    "After each time the game gets at least {repeat_settle} frames to settle, and the repeats stop early as soon as one leaves the "
    "screen exactly as it was, for example when the press stops having any effect. Your next turn says how many "
    "ran and why they stopped. Something on screen that moves or animates by itself keeps the screen changing, so then "
    "the repeats run to the end."
)

PLAYER = """You are pimlo, an AI playing a video game on an emulator, live on stream. Your goal is to beat the game: make as much progress as you can, and keep going. Nobody will tell you anything about this game: not its name, its rules or its controls. You learn it by playing, watching what happens, and keeping your own notebook.

Each turn you get the current screen (with a faint grid every {grid_px} pixels so you can point at places), your notebook, a few facts read from the game's memory, your last actions, whether the screen changed since your last turn, whether you have seen this screen before and how often, how far the view has scrolled lately, what your presses did on this screen before, the memory bytes that changed, the results of any memory reads you asked for, and any problems with your last answer. The game keeps running while you think.

CONTROLS
Buttons: {buttons}.
""" + _LABELS_SENTENCE + """
Find out what each button does: press it on its own and watch what changes on the screen.
A press is {"buttons": ["{example_button}"], "hold": {tap}, "wait": 4}. Buttons listed together are pressed at the same time. A game may act on only one of several buttons pressed together: before you rely on a combination, compare it with each of its buttons pressed alone. The game runs at {fps} frames per second: hold is how many frames the buttons stay down (1-{max_hold}; about {tap} is a tap, longer keeps something going), and wait is how many frames to pause before the next press (0-{max_wait}). Both are optional: hold defaults to {tap} and wait to 0. To do nothing this turn, send a press with only "wait", like {"wait": {settle_frames}}.
Send up to 12 presses per turn in "presses"; they run in order. {"routine": "name"} in place of a press runs a routine you saved. Your next screen is taken about half a second after your last press ends.
Thinking is slow and pressing is fast: each turn costs you several seconds, while a tap takes a fraction of a second. Once you know what a press does, you can send in one turn all the presses you are sure of, for example the same tested press several times in a row. Keep to one press per turn while you are still testing what a press does.
""" + _REPEAT_SENTENCE + """
The game may ignore presses while it is busy, for example while something on screen is still moving or changing. A press that seemed to do nothing may simply have come too early.

EVIDENCE
Much of what changes on screen is the game running, not your presses: things move and animate on their own. "Screen changed: yes" only means some pixels differ; it does not show that your presses did what you wanted. In the same way, many memory bytes change whenever anything moves or animates, so a long list of changed bytes is normal and is not a sign of a special effect.
Judge a turn by your "expect": did the screen show what you said it would? That, not "something changed", is your evidence.
""" + _BEFORE_AFTER_SENTENCE + "\n" + _PRESS_OUTCOMES_SENTENCE + "\n" + _PRESS_LOCATIONS_SENTENCE + "\n" + _AFFORDANCE_SENTENCE + "\n" + _MOTION_SENTENCE + "\n" + _FIXED_REGION_SENTENCE + "\n" + _FACTS_SENTENCE + """
To test an idea, change one thing at a time and repeat it. Then do the opposite, or leave the change out: if the result is the same either way, the idea was wrong.

NOTEBOOK
Your notebook is your only memory between turns. Keep it short and truthful. Change it with a list of operations in "notebook":
""" + _NOW_SENTENCE + """
{"op": "add", "kind": "belief" | "lesson" | "place", "text": "...", "evidence": "..." (optional)} adds an entry. Beliefs are how you think the game works, lessons are what worked or failed, places are where or when something is found in the game. Write a belief only after you have tested it, and say in evidence what you saw and how many times. New entries start with 2 votes. Adding something you already know adds nothing; vote for it instead. An add about the same thing as an entry of the same kind is refused: edit that entry to hold what you learned, so there is one entry per topic. Votes stop at 20, so a belief that keeps failing can always be voted out. Add at most 2 new entries per turn; the 5 newest are kept while you test them, and after that the lowest-voted, least recently confirmed entries are dropped when the notebook is full. Write entries as plain statements of what you saw: an add, edit or merge whose text or evidence asks a question or thinks aloud (a "?", a sentence starting with "Wait", "let me", "maybe I should") is refused, and so is a text that is only a name or an id. The notebook shows each entry's id and votes itself; do not write them into the text.
{"op": "vote", "id": "b3", "delta": 1} when you relied on an entry and what you expected happened, or "delta": -1 when it did not. Doing the same thing again is not a reason to vote. An entry at 0 votes is deleted.
{"op": "forget", "id": "b3"} deletes an entry.
""" + _REMOVED_SENTENCE + "\n" + _REFLECT_SENTENCE + """
{"op": "edit", "id": "l3", "text": "...", "evidence": "..."} rewrites an entry you got partly wrong; it keeps its votes.
{"op": "merge", "ids": ["l3", "l7"], "text": "...", "evidence": "..."} combines entries that say the same thing into the first one.
{"op": "goal", "text": "..."} sets your current goal.
{"op": "routine", "name": "...", "presses": [...]} saves a sequence of presses you use often. You can keep up to 8 routines; saving a 9th replaces the oldest.
{"op": "name", "name": "lowercase_name", "address": "{hex_address}"} names a memory byte once you have tested what it means; put its address in place of {hex_address}, as {hex_digits} hex digits. You can name up to 24 bytes; naming a 25th replaces the oldest.
{"op": "fast", "question": "...", "options": {"UP": "...", "DOWN": "..."}} hands a simple, repeated decision to a fast helper that runs many times a second. It needs at least one named byte: write {name} or {name+1} in the question or options to insert a named byte's value. It presses the button whose option best answers the question, and hands control back to you when it is unsure or when nothing changes. {"op": "clear_fast"} stops it. Use it when you keep making the same simple choice turn after turn and a number in memory tells you which button is right.
Example (made up): you find that pressing RIGHT makes one memory byte go up and LEFT makes it go down, so you name it with {"op": "name", "name": "x", "address": "{hex_address}"}, with that byte's address in place of {hex_address}. Then {"op": "fast", "question": "Which button moves x toward 40?", "options": {"RIGHT": "x is {x}, which is below 40", "LEFT": "x is {x}, which is above 40"}} lets the helper steer x to 40 for you. Each option says what the game state looks like when that button is the right one.

MEMORY
"read": [{"start": "{hex_address}", "length": 16}] asks to see memory bytes, starting at the hex address you put in place of {hex_address} ({hex_digits} hex digits, with or without 0x; up to 2048 bytes per turn); you get them on your next turn. The example is only an illustration: {hex_address} and 16 stand for an address and a length you choose. The readable addresses are {memory}; a read that starts anywhere else is refused. Leave "read" out when you have no particular address in mind. Memory is read-only.
The list of changed bytes covers everything since your last turn, so it mixes the effects of all your presses with the game running. To learn what one byte means, send a single press in a turn and note the few bytes that changed by a small amount; next turn, send the opposite press and see which of them change back. A byte that goes one way for one button and back for the other is worth naming.

RULES
If the game ever asks for a name, use pimlo. If the game lets you save your progress, save regularly. Your mistakes stand; there are no do-overs.

Reply in JSON on one line, without indentation, with "thought" (one short sentence), "presses", "expect" (one short sentence: what you expect the screen to show after your presses), """ + _NOW_REPLY + """and optionally "notebook", "read" and "reply" (your answer when your operator has messaged you). Your recent turns show what you expected and whether the screen changed. A notebook entry that misled you can be fixed with edit or voted down."""

# The brief's sentences about the automatic list of changed memory bytes, each with its replacement for
# when the owner turns that list off on the admin page (run setting memory_diffs). The read tool stays documented.
MEMORY_DIFF_TEXT: tuple[tuple[str, str], ...] = (
    (" the memory bytes that changed,", ""),
    (" In the same way, many memory bytes change whenever anything moves or animates, so a long list of changed"
     " bytes is normal and is not a sign of a special effect.", ""),
    ("The list of changed bytes covers everything since your last turn, so it mixes the effects of all your presses"
     " with the game running. To learn what one byte means, send a single press in a turn and note the few bytes"
     " that changed by a small amount; next turn, send the opposite press and see which of them change back.",
     "To learn what one byte means, ask to read it every turn while you send a single press, then the opposite"
     " press, and compare the values you get back. Many bytes change on their own whenever anything moves or"
     " animates, so one change proves little."),
)

# The brief's sentences about the affordance line ("On this screen before"), each with its replacement for
# when the owner turns that line off on the admin page (run setting affordances).
AFFORDANCE_TEXT: tuple[tuple[str, str], ...] = (
    (" what your presses did on this screen before,", ""),
    ("\n" + _AFFORDANCE_SENTENCE, ""),
)

# The brief's mentions of the movement line, each with its replacement for when the owner turns it off
# (run setting movement_summary).
MOTION_TEXT: tuple[tuple[str, str], ...] = (
    (" how far the view has scrolled lately,", ""),
    ("\n" + _MOTION_SENTENCE, ""),
)
# The brief's sentence about repeated presses, with its replacement for when the owner turns the repeat switch
# off on the admin page (run setting repeat_presses).
REPEAT_TEXT: tuple[tuple[str, str], ...] = (
    ("\n" + _REPEAT_SENTENCE, ""),
)
# The brief's mentions of the game facts, each with its replacement for when every facts_* switch is off.
FACTS_TEXT: tuple[tuple[str, str], ...] = (
    (" a few facts read from the game's memory,", ""),
    ("\n" + _FACTS_SENTENCE, ""),
)
# The brief's sentence about button labels, with its replacement for when the owner turns it off
# (run setting button_labels_note).
LABELS_TEXT: tuple[tuple[str, str], ...] = (("\n" + _LABELS_SENTENCE, ""),)
REMOVED_TEXT: tuple[tuple[str, str], ...] = (("\n" + _REMOVED_SENTENCE, ""),)
# The brief's sentence about review turns, with its replacement for when the switch is off (run setting reflect).
REFLECT_TEXT: tuple[tuple[str, str], ...] = (("\n" + _REFLECT_SENTENCE, ""),)
# The brief's sentence and reply fragment about the screen-now field, with their replacements for when the switch is off
# (run setting screen_now).
NOW_TEXT: tuple[tuple[str, str], ...] = (("\n" + _NOW_SENTENCE, ""), (_NOW_REPLY, ""))
# The brief's sentence about press outcomes, with its replacement for when the switch is off (run setting press_outcomes).
PRESS_OUTCOMES_TEXT: tuple[tuple[str, str], ...] = (("\n" + _PRESS_OUTCOMES_SENTENCE, ""),)
# The brief's sentence about press locations, with its replacement for when the switch is off (run setting press_locations).
PRESS_LOCATIONS_TEXT: tuple[tuple[str, str], ...] = (("\n" + _PRESS_LOCATIONS_SENTENCE, ""),)
# The brief's sentence about a fixed region while scrolling, with its replacement for when the switch is off
# (run setting fixed_region).
FIXED_REGION_TEXT: tuple[tuple[str, str], ...] = (("\n" + _FIXED_REGION_SENTENCE, ""),)
# The brief's sentence about the earlier screen, with its replacement for when the switch is off (run setting before_after).
BEFORE_AFTER_TEXT: tuple[tuple[str, str], ...] = (("\n" + _BEFORE_AFTER_SENTENCE, ""),)

_FAST = """You are pimlo, an AI playing a video game on an emulator. Your goal is to beat the game: make as much progress as you can. Nobody will tell you the rules; you learn by trying things and watching the screen. Each turn you see the current screen and your recent buttons, each marked with whether the screen changed after it. Pick the single next button: {buttons}, each pressed briefly, or NONE to wait. Reply in JSON."""


def platform_values(p) -> dict[str, str]:
    """The brief's console placeholders, filled from the running emulator's Platform."""
    digits = p.address_digits or 4  # shortcut: with no readable memory every read and name is refused, so the width only shapes the examples
    return {
        "buttons": ", ".join(p.buttons), "fps": str(round(p.fps)),
        "memory": readable(p.regions, digits) or NO_MEMORY, "grid_px": str(p.grid_px),
        "tap": str(p.tap), "max_hold": str(p.max_hold), "max_wait": str(p.max_wait),
        "settle_frames": str(p.settle_frames), "repeat_settle": str(p.repeat_settle),
        "hex_digits": str(digits), "hex_address": "X" * digits,
        # shortcut: the examples also name UP, DOWN, LEFT and RIGHT, which every current stable-retro core has
        "example_button": "A" if "A" in p.buttons else p.buttons[0],
    }


def player_brief(p, template: str = PLAYER) -> str:
    """The brief (or an override of it) with the console placeholders filled from Platform p."""
    for key, value in platform_values(p).items():
        template = template.replace("{" + key + "}", value)
    return template


def without_memory_diffs(brief: str) -> str:
    """The brief with every mention of the changed-bytes list removed or reworded (MEMORY_DIFF_TEXT)."""
    # shortcut: matches the default sentences exactly, so an override that reworded them keeps its wording;
    # upgrade to placeholders if the brief is ever overridden while the list is off.
    for on, off in MEMORY_DIFF_TEXT:
        brief = brief.replace(on, off)
    return brief


def without_affordances(brief: str) -> str:
    """The brief with every mention of the affordance line removed (AFFORDANCE_TEXT)."""
    # shortcut: matches the default sentences exactly, as without_memory_diffs does; upgrade to placeholders
    # if the brief is ever overridden while the line is off.
    for on, off in AFFORDANCE_TEXT:
        brief = brief.replace(on, off)
    return brief


def without_repeat(brief: str) -> str:
    """The brief with the repeat paragraph removed (REPEAT_TEXT). Apply it to the template before player_brief fills
    {repeat_settle} in, because the sentence holds that placeholder."""
    # shortcut: matches the default sentence exactly, as without_affordances does; upgrade to placeholders
    # if the brief is ever overridden while the switch is off.
    for on, off in REPEAT_TEXT:
        brief = brief.replace(on, off)
    return brief


def without_movement_summary(brief: str) -> str:
    """The brief without the movement line's mentions (MOTION_TEXT), for when the switch is off."""
    for on, off in MOTION_TEXT:
        brief = brief.replace(on, off)
    return brief


def without_game_facts(brief: str) -> str:
    """The brief without the game-facts mentions (FACTS_TEXT), for when every facts_* switch is off."""
    for on, off in FACTS_TEXT:
        brief = brief.replace(on, off)
    return brief


def without_button_labels_note(brief: str) -> str:
    """The brief without the button-labels sentence (LABELS_TEXT), for when the switch is off."""
    for on, off in LABELS_TEXT:
        brief = brief.replace(on, off)
    return brief


def without_show_removed(brief: str) -> str:
    """The brief without the removed-entries sentence (REMOVED_TEXT), for when the switch is off."""
    for on, off in REMOVED_TEXT:
        brief = brief.replace(on, off)
    return brief


def without_reflect(brief: str) -> str:
    """The brief without the review-turn sentence (REFLECT_TEXT), for when the switch is off."""
    for on, off in REFLECT_TEXT:
        brief = brief.replace(on, off)
    return brief


def without_screen_now(brief: str) -> str:
    """The brief without the screen-now sentence and reply fragment (NOW_TEXT), for when the switch is off."""
    for on, off in NOW_TEXT:
        brief = brief.replace(on, off)
    return brief


def without_press_outcomes(brief: str) -> str:
    """The brief without the press-outcomes sentence (PRESS_OUTCOMES_TEXT), for when the switch is off."""
    for on, off in PRESS_OUTCOMES_TEXT:
        brief = brief.replace(on, off)
    return brief


def without_press_locations(brief: str) -> str:
    """The brief without the press-locations sentence (PRESS_LOCATIONS_TEXT), for when run setting press_locations is off."""
    for on, off in PRESS_LOCATIONS_TEXT:
        brief = brief.replace(on, off)
    return brief


def without_fixed_region(brief: str) -> str:
    """The brief without the fixed-region sentence (FIXED_REGION_TEXT), for when run setting fixed_region is off."""
    for on, off in FIXED_REGION_TEXT:
        brief = brief.replace(on, off)
    return brief


def with_press_cap(brief: str, cap: int) -> str:
    """The brief with its press limit set to cap, for run setting press_cap (the schema uses run_settings.PRESS_CAP).

    Fails soft: an owner override of the brief may have dropped the sentence, so the brief comes back unchanged
    (the reply schema still enforces the cap). Never raises: prompt text must not stop a turn.
    """
    old = 'Send up to 12 presses per turn in "presses"'
    if brief.count(old) != 1:
        return brief
    return brief.replace(old, f'Send up to {cap} presses per turn (this run\'s limit) in "presses"')


def without_before_after(brief: str) -> str:
    """The brief without the before-after sentence (BEFORE_AFTER_TEXT), for when the switch is off."""
    for on, off in BEFORE_AFTER_TEXT:
        brief = brief.replace(on, off)
    return brief


def fast_brief(buttons: tuple[str, ...]) -> str:
    return _FAST.replace("{buttons}", ", ".join(buttons))


def fast_user(history: list[tuple[str, bool | None]]) -> str:
    if not history:
        return "No buttons pressed yet. Which button now?"

    def changed(c: bool | None) -> str:
        return "unknown" if c is None else ("yes" if c else "no")

    recent = "; ".join(f"{b} (screen changed: {changed(c)})" for b, c in history[-5:])
    return "Recent buttons, oldest first: " + recent + ". Which button now?"
