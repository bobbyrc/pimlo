"""Player brief: the interface documentation the models get. Game-agnostic; imports only the readable memory ranges from pimlo.notebook.

Placeholders are filled with str.replace, so the literal JSON braces in the text need no escaping.
The text never names a console: other games run on other systems.
"""

from pimlo.notebook import READABLE

# Quoted by the rules reminder when an overridden brief has no RULES heading to take the paragraph from.
RULES_FALLBACK = "the RULES section of your instructions"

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
_CONTRADICTION_SENTENCE = (
    "When a notebook entry names a button that, pressed alone on this screen, did nothing at least 5 times and "
    "never anything else, the entry is shown with a note like (on this screen: B → nothing changed 6×): what the "
    "entry says about that button does not hold on this screen."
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
    "The \"Game facts\" lines are read from the game's memory by the harness, so they are accurate: for example where "
    "you are and which figure on the screen is you. They describe the present only and never say what to do. A grid "
    "cell (column, row) counts the grid's squares from (0, 0) at the top left of the screen."
)

# The sentence the button-labels switch (run setting button_labels_note) adds under CONTROLS and removes again.
_LABELS_SENTENCE = "Button names are only labels: what each button does is decided by the game, so test each one."

# The sentence the removed-entries switch (run setting show_removed) adds under NOTEBOOK and removes again.
_REMOVED_SENTENCE = (
    'Under your notebook, "Recently removed" lists the last 5 entries that left it (voted out, forgotten, merged '
    "or dropped), newest first. They are gone: add one again only if this screen shows it holds."
)

# The sentence the forced-explore switch (run setting forced_explore) adds under CONTROLS and removes again.
_EXPLORE_SENTENCE = (
    "When you stay on the same screen for 4 turns in a row, the harness adds one short tap of a button you have "
    "not pressed on its own during that time, after your presses. It does this again every 4 turns until every "
    "button has been pressed on its own there. Your recent turns show when it did and which button. It tests that "
    "button for you; it is not advice."
)

# The sentence the repeat switch (run setting repeat_presses) adds under CONTROLS and removes again.
_REPEAT_SENTENCE = (
    'A press can also repeat: {"buttons": ["RIGHT"], "repeat": 8} runs that press up to 8 times in a row (repeat is 1-16). '
    "After each time the game gets at least 16 frames to settle, and the repeats stop early as soon as one leaves the "
    "screen exactly as it was, for example when something blocks the way or a list ends. Your next turn says how many "
    "ran and why they stopped. Something on screen that moves or animates by itself keeps the screen changing, so then "
    "the repeats run to the end."
)

PLAYER = """You are pimlo, an AI playing a video game on an emulator, live on stream. Your goal is to beat the game: make as much progress as you can, and keep going. Nobody will tell you anything about this game: not its name, its rules or its controls. You learn it by playing, watching what happens, and keeping your own notebook.

Each turn you get the current screen (with a faint grid every 16 pixels so you can point at places), your notebook, a few facts read from the game's memory, your last actions, whether the screen changed since your last turn, whether you have seen this screen before and how often, how far the view has scrolled lately, what your presses did on this screen before, the memory bytes that changed, the results of any memory reads you asked for, and any problems with your last answer. The game keeps running while you think.

CONTROLS
Buttons: {buttons}.
""" + _LABELS_SENTENCE + """
Find out what you control: press one direction and watch what moves, or what the scene moves around.
A press is {"buttons": ["A"], "hold": 8, "wait": 4}. Buttons listed together are pressed at the same time. A game may act on only one of several buttons pressed together: before you rely on a combination, compare it with each of its buttons pressed alone. The game runs at {fps} frames per second: hold is how many frames the buttons stay down (1-60; about 8 is a tap, longer keeps something going), and wait is how many frames to pause before the next press (0-120). Both are optional: hold defaults to 8 and wait to 0. To do nothing this turn, send a press with only "wait", like {"wait": 30}.
Send up to 12 presses per turn in "presses"; they run in order. {"routine": "name"} in place of a press runs a routine you saved. Your next screen is taken about half a second after your last press ends.
Thinking is slow and pressing is fast: each turn costs you several seconds, while a tap takes a fraction of a second. Once you know what a press does, you can send in one turn all the presses you are sure of, for example several steps in a direction you have already tested, or several presses to go through text. Keep to one press per turn while you are still testing what a press does.
""" + _REPEAT_SENTENCE + "\n" + _EXPLORE_SENTENCE + """
The game may ignore presses while it is busy, for example while something on screen is still moving or changing. A press that seemed to do nothing may simply have come too early.

EVIDENCE
Much of what changes on screen is the game running, not your presses: things move and animate on their own. "Screen changed: yes" only means some pixels differ; it does not show that your presses did what you wanted. In the same way, many memory bytes change whenever anything moves or animates, so a long list of changed bytes is normal and is not a sign of a special effect.
Judge a turn by your "expect": did the screen show what you said it would? That, not "something changed", is your evidence.
""" + _AFFORDANCE_SENTENCE + "\n" + _CONTRADICTION_SENTENCE + "\n" + _MOTION_SENTENCE + "\n" + _FACTS_SENTENCE + """
To test an idea, change one thing at a time and repeat it. Then do the opposite, or leave the change out: if the result is the same either way, the idea was wrong. Before you believe that the speed, timing or order of a sequence matters, try the same buttons slowly, one press per turn; if that works too, the speed did not matter.

NOTEBOOK
Your notebook is your only memory between turns. Keep it short and truthful. Change it with a list of operations in "notebook":
{"op": "add", "kind": "belief" | "lesson" | "place", "text": "...", "evidence": "..." (optional)} adds an entry. Beliefs are how you think the game works, lessons are what worked or failed, places are where things are. Write a belief only after you have tested it, and say in evidence what you saw and how many times. New entries start with 2 votes. Adding something you already know adds nothing; vote for it instead. An add about the same thing as an entry of the same kind is refused: edit that entry to hold what you learned, so there is one entry per topic. Votes stop at 20, so a belief that keeps failing can always be voted out. Add at most 2 new entries per turn; the 5 newest are kept while you test them, and after that the lowest-voted, least recently confirmed entries are dropped when the notebook is full. Write entries as plain statements of what you saw: an add, edit or merge whose text or evidence asks a question or thinks aloud (a "?", a sentence starting with "Wait", "let me", "maybe I should") is refused, and so is a text that is only a name or an id. The notebook shows each entry's id and votes itself; do not write them into the text.
{"op": "vote", "id": "b3", "delta": 1} when you relied on an entry and what you expected happened, or "delta": -1 when it did not. Doing the same thing again is not a reason to vote. An entry at 0 votes is deleted.
{"op": "forget", "id": "b3"} deletes an entry.
""" + _REMOVED_SENTENCE + """
{"op": "edit", "id": "l3", "text": "...", "evidence": "..."} rewrites an entry you got partly wrong; it keeps its votes.
{"op": "merge", "ids": ["l3", "l7"], "text": "...", "evidence": "..."} combines entries that say the same thing into the first one.
{"op": "goal", "text": "..."} sets your current goal.
{"op": "routine", "name": "...", "presses": [...]} saves a sequence of presses you use often. You can keep up to 8 routines; saving a 9th replaces the oldest.
{"op": "name", "name": "lowercase_name", "address": "XXXX"} names a memory byte once you have tested what it means; put its address in place of XXXX, as 4 hex digits. You can name up to 24 bytes; naming a 25th replaces the oldest.
{"op": "fast", "question": "...", "options": {"UP": "...", "DOWN": "..."}} hands a simple, repeated decision to a fast helper that runs many times a second. It needs at least one named byte: write {name} or {name+1} in the question or options to insert a named byte's value. It presses the button whose option best answers the question, and hands control back to you when it is unsure or when nothing changes. {"op": "clear_fast"} stops it. Use it when you keep making the same simple choice turn after turn and a number in memory tells you which button is right.
Example (made up): you find that pressing RIGHT makes one memory byte go up and LEFT makes it go down, so you name it with {"op": "name", "name": "x", "address": "XXXX"}, with that byte's address in place of XXXX. Then {"op": "fast", "question": "Which button moves x toward 40?", "options": {"RIGHT": "x is {x}, which is below 40", "LEFT": "x is {x}, which is above 40"}} lets the helper steer x to 40 for you. Each option says what the game state looks like when that button is the right one.

MEMORY
"read": [{"start": "XXXX", "length": 16}] asks to see memory bytes, starting at the hex address you put in place of XXXX (4 hex digits, with or without 0x; up to 2048 bytes per turn); you get them on your next turn. The example is only an illustration: XXXX and 16 stand for an address and a length you choose. The readable addresses are {memory}; a read that starts anywhere else is refused. Leave "read" out when you have no particular address in mind. Memory is read-only.
The list of changed bytes covers everything since your last turn, so it mixes the effects of all your presses with the game running. To learn what one byte means, send a single press in a turn and note the few bytes that changed by a small amount; next turn, send the opposite press and see which of them change back. A byte that goes one way for one button and back for the other is worth naming.

RULES
Whenever the game asks for a name, use pimlo. Save your progress in the game regularly when it lets you. Your mistakes stand; there are no do-overs. If the screen did not change after your presses, do something different.

Reply in JSON on one line, without indentation, with "thought" (one short sentence), "presses", "expect" (one short sentence: what you expect the screen to show after your presses), and optionally "notebook", "read" and "reply" (your answer when your operator has messaged you). Your recent turns show what you expected and whether the screen changed; when something did not work, try something different and fix or vote down the notebook entry that misled you."""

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

# The brief's sentence about contradiction marks, and its replacement for when the owner turns them off
# (run setting contradiction_marks).
CONTRADICTION_TEXT: tuple[tuple[str, str], ...] = (("\n" + _CONTRADICTION_SENTENCE, ""),)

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
# The brief's sentences about forced exploration and button labels, each with its replacement for when the
# owner turns that switch off (run settings forced_explore, button_labels_note).
EXPLORE_TEXT: tuple[tuple[str, str], ...] = (("\n" + _EXPLORE_SENTENCE, ""),)
LABELS_TEXT: tuple[tuple[str, str], ...] = (("\n" + _LABELS_SENTENCE, ""),)
REMOVED_TEXT: tuple[tuple[str, str], ...] = (("\n" + _REMOVED_SENTENCE, ""),)

_FAST = """You are pimlo, an AI playing a video game on an emulator. Your goal is to beat the game: make as much progress as you can. Nobody will tell you the rules; you learn by trying things and watching the screen. Each turn you see the current screen and your recent buttons, each marked with whether the screen changed after it. Pick the single next button: {buttons}, each pressed briefly, or NONE to wait. If a button did not change the screen, try a different one. Reply in JSON."""


def player_brief(buttons: tuple[str, ...], fps: float) -> str:
    return (PLAYER.replace("{buttons}", ", ".join(buttons)).replace("{fps}", str(round(fps)))
            .replace("{memory}", READABLE))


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
    """The brief with the repeat paragraph removed (REPEAT_TEXT)."""
    # shortcut: matches the default sentence exactly, as without_affordances does; upgrade to placeholders
    # if the brief is ever overridden while the switch is off.
    for on, off in REPEAT_TEXT:
        brief = brief.replace(on, off)
    return brief


def without_contradiction_marks(brief: str) -> str:
    """The brief without the contradiction-mark sentence (CONTRADICTION_TEXT), for when the switch is off."""
    for on, off in CONTRADICTION_TEXT:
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


def without_forced_explore(brief: str) -> str:
    """The brief without the forced-explore sentence (EXPLORE_TEXT), for when the switch is off."""
    for on, off in EXPLORE_TEXT:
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


def rules_section(brief: str) -> str:
    """The paragraph under the brief's RULES heading, joined into one line; "" when the brief has no such heading."""
    lines = brief.splitlines()
    starts = [i for i, line in enumerate(lines) if line.strip() == "RULES"]
    if not starts:
        return ""
    out = []
    for line in lines[starts[0] + 1:]:
        if not line.strip():
            break
        out.append(line.strip())
    return " ".join(out)


def fast_brief(buttons: tuple[str, ...]) -> str:
    return _FAST.replace("{buttons}", ", ".join(buttons))


def fast_user(history: list[tuple[str, bool | None]]) -> str:
    if not history:
        return "No buttons pressed yet. Which button now?"

    def changed(c: bool | None) -> str:
        return "unknown" if c is None else ("yes" if c else "no")

    recent = "; ".join(f"{b} (screen changed: {changed(c)})" for b, c in history[-5:])
    return "Recent buttons, oldest first: " + recent + ". Which button now?"
