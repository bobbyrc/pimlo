import re
from types import SimpleNamespace

import numpy as np
import pytest

from pimlo import prompts, slow_brain
from pimlo.bot import EXPLORE_EVERY
from pimlo.brief import (fast_brief, fast_user, player_brief, without_button_labels_note, without_contradiction_marks,
                         without_forced_explore, without_movement_summary, without_show_removed)
from pimlo.buttons import Press
from pimlo.config import Settings
from pimlo.notebook import BUTTONS, MAX_PRESSES, READABLE, Notebook, readable
from pimlo.planner_client import PlanResult
from pimlo.runtime import FPS
from pimlo.slow_brain import MAX_READ_BYTES, SlowBrain, TurnInput

GAME_WORDS = ["pokemon", "pokémon", "pallet", "oak", "trainer", "battle", "level"]


def test_player_brief_names_readable_memory():
    text = player_brief(BUTTONS, FPS)
    assert READABLE in text and 'Leave "read" out' in text and "{memory}" not in text


def test_player_brief_renders_memory_from_regions():
    text = prompts.fill(prompts.defaults()["player_brief"], {"buttons": "A", "fps": "60", "memory": readable([(0x8000, 0x100)])})
    assert "8000-80FF" in text


def test_player_brief_contents():
    text = player_brief(BUTTONS, 59.7275)
    for s in ("60 frames per second", "A, B, SELECT, START, UP, DOWN, LEFT, RIGHT",
              '{"op": "fast"', "use pimlo", "up to 12 presses"):
        assert s in text
    assert "Game Boy" not in text and "{console}" not in text and "{buttons}" not in text and "{fps}" not in text
    assert "on an emulator" in text
    assert "Both are optional: hold defaults to 8 and wait to 0." in text
    assert "Your next screen is taken about half a second after your last press ends." in text
    assert ("Thinking is slow and pressing is fast: each turn costs you several seconds, while a tap takes "
            "a fraction of a second.") in text
    assert "Once you know what a press does, you can send in one turn all the presses you are sure of" in text
    assert "Keep to one press per turn while you are still testing what a press does." in text
    assert 'Reply in JSON on one line, without indentation, with "thought" (one short sentence)' in text
    assert '"expect" (one short sentence: what you expect the screen to show after your presses)' in text


def test_limits_match_code():
    assert MAX_PRESSES == 12
    assert MAX_READ_BYTES == 2048
    assert "1-60" in player_brief(BUTTONS, FPS) and "0-120" in player_brief(BUTTONS, FPS)
    ok = Press(frozenset({"A"}), hold=1, wait=0)
    ok.validate(BUTTONS)
    Press(frozenset({"A"}), hold=60, wait=120).validate(BUTTONS)
    for hold, wait in [(0, 0), (61, 0), (1, -1), (1, 121)]:
        with pytest.raises(ValueError):
            Press(frozenset({"A"}), hold=hold, wait=wait).validate(BUTTONS)


def test_fast_brief_contents():
    text = fast_brief(BUTTONS)
    assert "NONE" in text
    assert "A, B, SELECT, START, UP, DOWN, LEFT, RIGHT" in text
    assert "Game Boy" not in text and "{console}" not in text and "{buttons}" not in text
    assert "on an emulator" in text


def test_fast_user_history():
    assert fast_user([]) == "No buttons pressed yet. Which button now?"
    history = [("A", None), ("B", True), ("UP", False), ("DOWN", True), ("LEFT", None),
               ("RIGHT", False), ("START", True)]
    assert fast_user(history) == (
        "Recent buttons, oldest first: UP (screen changed: no); "
        "DOWN (screen changed: yes); LEFT (screen changed: unknown); RIGHT (screen changed: no); "
        "START (screen changed: yes). Which button now?")
    assert "A (screen" not in fast_user(history)


def test_briefs_are_game_agnostic():
    texts = [player_brief(BUTTONS, FPS), fast_brief(BUTTONS)]
    for text in texts:
        low = text.lower()
        for word in GAME_WORDS:
            assert word not in low, word
        assert not re.search(r"\bhp\b", text, re.I)
    low = player_brief(BUTTONS, FPS).lower()
    for console in ("game boy", "gameboy", "nintendo"):
        assert console not in low, console


def test_brief_teaches_evidence():
    lines = player_brief(BUTTONS, FPS).split("\n")
    assert "EVIDENCE" in lines
    text = "\n".join(lines)
    for s in ('"Screen changed: yes" only means some pixels differ',
              "a long list of changed bytes is normal",
              "try the same buttons slowly, one press per turn",
              "Doing the same thing again is not a reason to vote."):
        assert s in text, s


def test_brief_explains_how_to_learn_a_byte():
    text = player_brief(BUTTONS, FPS)
    assert "send a single press in a turn" in text
    assert "Use it when you keep making the same simple choice" in text


class Recorder:
    model = "?"

    def __init__(self):
        self.systems = []

    def complete_json(self, system, user, img, schema, reasoning="on", on_partial=None, max_tokens=None):
        user = "\n\n".join(user) if isinstance(user, list) else user
        self.systems.append(system)
        return PlanResult({"thought": "x", "presses": []}, None, 1.5, 7, None, None)


def _turn_input():
    obs = SimpleNamespace(frame=np.zeros((144, 160, 3), np.uint8), memory={})
    return TurnInput(obs=obs, previous_memory=None, recent_memory=[], notebook=Notebook(), actions=[],
                     screen_changed=True, stuck=False, read_results="", feedback=[])


def test_slow_brain_system_prompt(tmp_path):
    assert slow_brain.SYSTEM == player_brief(BUTTONS, FPS)
    rec = Recorder()
    SlowBrain(rec, Settings(data_dir=tmp_path)).take_turn(_turn_input(), False)
    assert rec.systems == [without_show_removed(without_button_labels_note(without_forced_explore(
        without_movement_summary(without_contradiction_marks(slow_brain.SYSTEM)))))]  # switch off by default
    rec = Recorder()
    SlowBrain(rec, Settings(data_dir=tmp_path), system="X").take_turn(_turn_input(), False)
    assert rec.systems == ["X"]


def test_notebook_brief_states_the_bounds():
    text = player_brief(BUTTONS, FPS)
    assert "You can keep up to 8 routines; saving a 9th replaces the oldest." in text
    assert "You can name up to 24 bytes; naming a 25th replaces the oldest." in text


FAST_EXAMPLE = ('Example (made up): you find that pressing RIGHT makes one memory byte go up and LEFT makes it go down, '
                'so you name it with {"op": "name", "name": "x", "address": "XXXX"}, with that byte\'s address in place of XXXX. Then {"op": "fast", "question": '
                '"Which button moves x toward 40?", "options": {"RIGHT": "x is {x}, which is below 40", "LEFT": "x is {x}, '
                'which is above 40"}} lets the helper steer x to 40 for you. Each option says what the game state looks '
                'like when that button is the right one.')


def test_brief_has_no_concrete_example_address():
    from pimlo.brief import PLAYER
    assert "C0F3" not in PLAYER and "C000" not in PLAYER


def test_notebook_brief_has_worked_fast_example():
    assert FAST_EXAMPLE in player_brief(BUTTONS, FPS).split("\n")
    assert "Which button moves x toward 40?" in FAST_EXAMPLE


EDIT_LINE = ('{"op": "edit", "id": "l3", "text": "...", "evidence": "..."} rewrites an entry you got partly '
             'wrong; it keeps its votes.')
MERGE_LINE = ('{"op": "merge", "ids": ["l3", "l7"], "text": "...", "evidence": "..."} combines entries that say '
              'the same thing into the first one.')
VOTE_CAP = (' Adding something you already know adds nothing; vote for it instead. An add about the same thing as an '
            'entry of the same kind is refused: edit that entry to hold what you learned, so there is one entry per '
            'topic. Votes stop at 20, so a belief that keeps failing can always be voted out.')
REPLY_LINE = ('Reply in JSON on one line, without indentation, with "thought" (one short sentence), "presses", '
              '"expect" (one short sentence: what you expect the screen to show after your presses), and optionally '
              '"notebook", "read" and "reply" (your answer when your '
              'operator has messaged you). Your recent turns show what you '
              'expected and whether the screen changed; when something did not work, try something different and '
              'fix or vote down the notebook entry that misled you.')


def test_brief_has_edit_and_merge_after_forget():
    lines = player_brief(BUTTONS, FPS).split("\n")
    i = lines.index('{"op": "forget", "id": "b3"} deletes an entry.')
    assert lines[i + 1].startswith('Under your notebook, "Recently removed"')  # the show_removed sentence
    assert lines[i + 2] == EDIT_LINE
    assert lines[i + 3] == MERGE_LINE


HYGIENE = (' Write entries as plain statements of what you saw: an add, edit or merge whose text or evidence asks a '
           'question or thinks aloud (a "?", a sentence starting with "Wait", "let me", "maybe I should") is refused, '
           'and so is a text that is only a name or an id. The notebook shows each entry\'s id and votes itself; do '
           'not write them into the text.')

TURN_CAP = (' Add at most 2 new entries per turn; the 5 newest are kept while you test them, and after that the '
            'lowest-voted, least recently confirmed entries are dropped when the notebook is full.')


def test_brief_documents_vote_cap_on_add_line():
    lines = player_brief(BUTTONS, FPS).split("\n")
    add = [line for line in lines if line.startswith('{"op": "add"')]
    assert len(add) == 1 and ("New entries start with 2 votes." + VOTE_CAP + TURN_CAP) in add[0]
    assert add[0].endswith(HYGIENE)


def test_brief_says_add_at_most_two_and_evidence_is_optional():
    text = player_brief(BUTTONS, FPS)
    assert "at most 2 new entries per turn" in text
    assert '"evidence": "..." (optional)} adds an entry.' in text


def test_brief_final_line_mentions_expect():
    lines = player_brief(BUTTONS, FPS).split("\n")
    assert lines[-1] == REPLY_LINE


def test_player_brief_teaches_control_and_combinations():
    text = player_brief(BUTTONS, FPS)
    assert "Find out what you control: press one direction and watch what moves, or what the scene moves around." in text
    assert "compare it with each of its buttons pressed alone" in text
    assert re.search(r"\blook\b", text) is None


def test_brief_says_how_to_do_nothing():
    assert 'To do nothing this turn, send a press with only "wait", like {"wait": 30}.' in player_brief(BUTTONS, FPS)


def test_brief_without_memory_diffs():
    from pimlo.brief import MEMORY_DIFF_TEXT, PLAYER, without_memory_diffs
    off = without_memory_diffs(player_brief(BUTTONS, FPS))
    for on, _ in MEMORY_DIFF_TEXT:
        assert on in PLAYER
        assert on not in off
    assert "changed bytes" not in off.lower()
    assert "bytes that changed" not in off.lower()
    assert '"read": [{"start": "XXXX", "length": 16}]' in off
    assert "Memory is read-only." in off
    assert '{"op": "name"' in off
    assert "ask to read it every turn" in off
    assert ("whether you have seen this screen before and how often, how far the view has scrolled lately, "
            "what your presses did on this screen before, "
            "the results of any memory reads you asked for") in off
    assert "did what you wanted.\nJudge a turn" in off
    for w in GAME_WORDS:
        assert w not in off.lower()


def test_brief_with_memory_diffs_on_is_unchanged():
    from pimlo.brief import MEMORY_DIFF_TEXT
    text = player_brief(BUTTONS, FPS)
    for on, _ in MEMORY_DIFF_TEXT:
        assert on in text



def test_brief_with_affordances_on_has_the_sentence():
    from pimlo.brief import _AFFORDANCE_SENTENCE
    text = player_brief(BUTTONS, FPS)
    assert "On this screen before" in text
    assert "what your presses did on this screen before" in text
    assert _AFFORDANCE_SENTENCE in text


def test_brief_without_affordances():
    from pimlo.brief import AFFORDANCE_TEXT, MEMORY_DIFF_TEXT, PLAYER, _AFFORDANCE_SENTENCE
    from pimlo.brief import without_affordances, without_memory_diffs
    base = player_brief(BUTTONS, FPS)
    for on, _ in AFFORDANCE_TEXT:
        assert on in PLAYER and PLAYER.count(on) == 1
    off = without_affordances(base)
    assert "On this screen before" not in off
    assert "what your presses did on this screen before" not in off
    assert _AFFORDANCE_SENTENCE not in off
    assert "Judge a turn by your" in off
    for w in GAME_WORDS:
        assert w not in off.lower()
    # both removals, in either order, give the same text with no dangling commas or doubled spaces
    both = without_affordances(without_memory_diffs(base))
    assert both == without_memory_diffs(without_affordances(base))
    assert ", ," not in both and "  " not in both
    assert "whether you have seen this screen before and how often, how far the view has scrolled lately, the results" in both
    assert "changed bytes" not in both.lower() and "what your presses" not in both


def test_affordance_sentence_is_game_agnostic():
    from pimlo.brief import _AFFORDANCE_SENTENCE
    low = _AFFORDANCE_SENTENCE.lower()
    for word in ("game boy", "pokemon", "pokémon", "nintendo"):
        assert word not in low


def test_rules_section_is_the_rules_paragraph_on_one_line():
    from pimlo.brief import PLAYER, rules_section
    text = rules_section(PLAYER)
    assert text.startswith("Whenever the game asks for a name")
    assert "\n" not in text
    assert text.endswith("do something different.")


def test_rules_section_without_heading_is_empty():
    from pimlo.brief import rules_section
    assert rules_section("no heading here") == ""


def test_rules_section_joins_lines_up_to_the_blank_line():
    from pimlo.brief import rules_section
    assert rules_section("X\n\nRULES\nline one\nline two\n\nafter") == "line one line two"


def test_rules_section_matches_heading_with_trailing_spaces():
    from pimlo.brief import rules_section
    assert rules_section("intro\n\nRULES  \nbe kind\n\nend") == "be kind"


def test_rules_section_handles_crlf_line_endings():
    from pimlo.brief import rules_section
    assert rules_section("intro\r\n\r\nRULES\r\nbe kind\r\nalso this\r\n\r\nend") == "be kind also this"


def test_brief_has_notebook_hygiene_on_the_add_line():
    from pimlo.brief import PLAYER
    assert PLAYER.count(HYGIENE.strip()) == 1
    assert HYGIENE.strip() in player_brief(BUTTONS, FPS)


def test_brief_with_contradiction_marks_has_the_sentence():
    from pimlo.brief import _CONTRADICTION_SENTENCE
    text = player_brief(BUTTONS, FPS)
    assert _CONTRADICTION_SENTENCE in text
    assert "(on this screen: B → nothing changed 6×)" in text
    assert text.split("\n").count(_CONTRADICTION_SENTENCE) == 1  # its own line in EVIDENCE


def test_brief_without_contradiction_marks():
    from pimlo.brief import _CONTRADICTION_SENTENCE, without_contradiction_marks
    base = player_brief(BUTTONS, FPS)
    off = without_contradiction_marks(base)
    assert _CONTRADICTION_SENTENCE not in off
    assert "nothing changed 6×" not in off
    assert "To test an idea" in off
    for w in GAME_WORDS:
        assert w not in off.lower()


def test_brief_without_affordances_and_contradiction_marks_in_either_order():
    from pimlo.brief import _AFFORDANCE_SENTENCE, _CONTRADICTION_SENTENCE
    from pimlo.brief import without_affordances, without_contradiction_marks
    base = player_brief(BUTTONS, FPS)
    both = without_contradiction_marks(without_affordances(base))
    assert both == without_affordances(without_contradiction_marks(base))
    for s in (_AFFORDANCE_SENTENCE, _CONTRADICTION_SENTENCE, "On this screen before"):
        assert s not in both
    assert "\n\n\n" not in both and ", ," not in both and "  " not in both
    assert "Judge a turn by your" in both and "\nTo test an idea" in both


def test_brief_with_repeat_presses_on_has_the_sentence_once():
    from pimlo.brief import _REPEAT_SENTENCE
    text = player_brief(BUTTONS, FPS)
    assert text.count(_REPEAT_SENTENCE) == 1
    assert text.index(_REPEAT_SENTENCE) > text.index("Thinking is slow and pressing is fast:")
    assert text.index(_REPEAT_SENTENCE) < text.index("The game may ignore presses")


def test_brief_without_repeat_presses():
    from pimlo.brief import REPEAT_TEXT, PLAYER, _REPEAT_SENTENCE, without_repeat
    base = player_brief(BUTTONS, FPS)
    for on, _ in REPEAT_TEXT:
        assert PLAYER.count(on) == 1
    off = without_repeat(base)
    assert _REPEAT_SENTENCE not in off and '"repeat"' not in off
    assert "The game may ignore presses while it is busy" in off
    assert "\n\n\n" not in off and "\n\n" not in off[off.index("Thinking is slow"):off.index("The game may ignore")]
    assert off == without_repeat(off)
    for w in GAME_WORDS:
        assert w not in off.lower()


def test_brief_without_movement_summary():
    from pimlo.brief import MOTION_TEXT, PLAYER, _MOTION_SENTENCE
    from pimlo.brief import without_affordances, without_contradiction_marks, without_memory_diffs
    base = player_brief(BUTTONS, FPS)
    for on, _ in MOTION_TEXT:
        assert on in PLAYER and PLAYER.count(on) == 1
    off = without_movement_summary(base)
    for on, _ in MOTION_TEXT:
        assert on not in off
    assert _MOTION_SENTENCE not in off
    assert "Your view moved" not in off
    assert "how far the view has scrolled" not in off
    assert "To test an idea" in off
    for w in GAME_WORDS:
        assert w not in off.lower()
    assert "Game Boy" not in off and "Pokémon" not in off
    # commutes with the other switches, in either order
    others = (without_affordances, without_memory_diffs, without_contradiction_marks)
    for other in others:
        assert without_movement_summary(other(base)) == other(without_movement_summary(base))
    assert ", ," not in off and "  " not in off and "\n\n\n" not in off


def test_brief_without_forced_explore_removes_only_its_sentence():
    from pimlo.brief import _EXPLORE_SENTENCE
    base = player_brief(BUTTONS, FPS)
    assert base.count("\n" + _EXPLORE_SENTENCE) == 1
    off = without_forced_explore(base)
    assert off == base.replace("\n" + _EXPLORE_SENTENCE, "")
    assert len(base) - len(off) == len("\n" + _EXPLORE_SENTENCE)
    assert f"{EXPLORE_EVERY} turns in a row" in _EXPLORE_SENTENCE
    assert "Button names are only labels" in off
    for w in GAME_WORDS:
        assert w not in _EXPLORE_SENTENCE.lower()


def test_brief_without_button_labels_note_removes_only_its_sentence():
    from pimlo.brief import _LABELS_SENTENCE
    base = player_brief(BUTTONS, FPS)
    assert base.count("\n" + _LABELS_SENTENCE) == 1
    off = without_button_labels_note(base)
    assert off == base.replace("\n" + _LABELS_SENTENCE, "")
    assert len(base) - len(off) == len("\n" + _LABELS_SENTENCE)
    assert "Find out what you control" in off
    assert "Button names are only labels" not in off


def test_brief_movement_summary_sentence_is_game_agnostic():
    from pimlo.brief import _MOTION_SENTENCE
    for w in GAME_WORDS:
        assert w not in _MOTION_SENTENCE.lower()


def test_brief_without_show_removed_removes_only_its_sentence():
    from pimlo.brief import _REMOVED_SENTENCE
    base = player_brief(BUTTONS, FPS)
    assert base.count(_REMOVED_SENTENCE) == 1
    off = without_show_removed(base)
    assert off == base.replace("\n" + _REMOVED_SENTENCE, "")
    assert len(base) - len(off) == len("\n" + _REMOVED_SENTENCE)
    assert "deletes an entry.\n{\"op\": \"edit\"" in off
    assert _REMOVED_SENTENCE not in off


def test_brief_show_removed_sentence_is_game_agnostic():
    from pimlo.brief import _REMOVED_SENTENCE
    for w in GAME_WORDS:
        assert w not in _REMOVED_SENTENCE.lower()
