import re

import pytest

from pimlo import prompts
from pimlo.brief import fast_brief, fast_user, player_brief, with_press_cap, without_button_labels_note, without_screen_now, without_fixed_region, without_game_facts, without_movement_summary, without_press_locations, without_show_removed
from pimlo.buttons import Press
from pimlo.notebook import MAX_PRESSES, readable
from pimlo.platform import Platform

GAME_WORDS = ["pokemon", "pokémon", "pallet", "oak", "trainer", "battle", "level"]
GB = Platform(("A", "B", "SELECT", "START", "UP", "DOWN", "LEFT", "RIGHT"), 59.7275, 160, 144, ((0xC000, 0x2000), (0xFF80, 0x7F)))
WIDE = Platform(("B", "A", "MODE", "START", "UP", "DOWN", "LEFT", "RIGHT", "C", "Y", "X", "Z"), 50.0, 320, 224, ((0xFF0000, 0x10000),))


def test_player_brief_names_readable_memory():
    text = player_brief(GB)
    assert readable(GB.regions, 4) in text and 'Leave "read" out' in text and "{memory}" not in text


def test_player_brief_renders_memory_from_regions():
    text = prompts.fill(prompts.defaults()["player_brief"], {"buttons": "A", "fps": "60", "memory": readable([(0x8000, 0x100)], 4)})
    assert "8000-80FF" in text


def test_player_brief_contents():
    text = player_brief(GB)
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
    from pimlo.slow_brain import MAX_READ_BYTES
    assert MAX_PRESSES == 12
    assert MAX_READ_BYTES == 2048
    assert "1-60" in player_brief(GB) and "0-120" in player_brief(GB)
    ok = Press(frozenset({"A"}), hold=1, wait=0)
    ok.validate(GB)
    Press(frozenset({"A"}), hold=60, wait=120).validate(GB)
    for hold, wait in [(0, 0), (61, 0), (1, -1), (1, 121)]:
        with pytest.raises(ValueError):
            Press(frozenset({"A"}), hold=hold, wait=wait).validate(GB)


def test_fast_brief_contents():
    text = fast_brief(GB.buttons)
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
    texts = [player_brief(GB), fast_brief(GB.buttons)]
    for text in texts:
        low = text.lower()
        for word in GAME_WORDS:
            assert word not in low, word
        assert not re.search(r"\bhp\b", text, re.I)
    low = player_brief(GB).lower()
    for console in ("game boy", "gameboy", "nintendo"):
        assert console not in low, console


def test_brief_teaches_evidence():
    lines = player_brief(GB).split("\n")
    assert "EVIDENCE" in lines
    text = "\n".join(lines)
    for s in ('"Screen changed: yes" only means some pixels differ',
              "a long list of changed bytes is normal",
              "Doing the same thing again is not a reason to vote."):
        assert s in text, s


def test_brief_explains_how_to_learn_a_byte():
    text = player_brief(GB)
    assert "send a single press in a turn" in text
    assert "Use it when you keep making the same simple choice" in text


def test_notebook_brief_states_the_bounds():
    text = player_brief(GB)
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
    assert FAST_EXAMPLE in player_brief(GB).split("\n")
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
              'expected and whether the screen changed. A notebook entry that misled you can be fixed with edit or '
              'voted down.')


def test_player_brief_grid_spacing_comes_from_grid_px():
    text = player_brief(GB)
    assert f"every {GB.grid_px} pixels" in text and "every 16 pixels" in text
    assert "{grid_px}" not in text


def test_brief_has_edit_and_merge_after_forget():
    lines = player_brief(GB).split("\n")
    i = lines.index('{"op": "forget", "id": "b3"} deletes an entry.')
    assert lines[i + 1].startswith('Under your notebook, "Recently removed"')  # the show_removed sentence
    assert lines[i + 2].startswith("Every 50 turns you get a review turn")  # the reflect sentence
    assert lines[i + 3] == EDIT_LINE
    assert lines[i + 4] == MERGE_LINE


HYGIENE = (' Write entries as plain statements of what you saw: an add, edit or merge whose text or evidence asks a '
           'question or thinks aloud (a "?", a sentence starting with "Wait", "let me", "maybe I should") is refused, '
           'and so is a text that is only a name or an id. The notebook shows each entry\'s id and votes itself; do '
           'not write them into the text.')

TURN_CAP = (' Add at most 2 new entries per turn; the 5 newest are kept while you test them, and after that the '
            'lowest-voted, least recently confirmed entries are dropped when the notebook is full.')


def test_brief_documents_vote_cap_on_add_line():
    lines = player_brief(GB).split("\n")
    add = [line for line in lines if line.startswith('{"op": "add"')]
    assert len(add) == 1 and ("New entries start with 2 votes." + VOTE_CAP + TURN_CAP) in add[0]
    assert add[0].endswith(HYGIENE)


def test_brief_says_add_at_most_two_and_evidence_is_optional():
    text = player_brief(GB)
    assert "at most 2 new entries per turn" in text
    assert '"evidence": "..." (optional)} adds an entry.' in text


def test_brief_final_line_mentions_expect():
    lines = without_screen_now(player_brief(GB)).split("\n")  # the switched-off brief, as the default turn sends it
    assert lines[-1] == REPLY_LINE


def test_player_brief_teaches_control_and_combinations():
    text = player_brief(GB)
    assert "Find out what each button does: press it on its own and watch what changes on the screen." in text
    assert "compare it with each of its buttons pressed alone" in text
    assert re.search(r"\blook\b", text) is None


def test_brief_says_how_to_do_nothing():
    assert 'To do nothing this turn, send a press with only "wait", like {"wait": 30}.' in player_brief(GB)


def test_brief_without_memory_diffs():
    from pimlo.brief import MEMORY_DIFF_TEXT, PLAYER, without_memory_diffs
    off = without_memory_diffs(player_brief(GB))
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
    text = player_brief(GB)
    for on, _ in MEMORY_DIFF_TEXT:
        assert on in text


def test_brief_with_affordances_on_has_the_sentence():
    from pimlo.brief import _AFFORDANCE_SENTENCE
    text = player_brief(GB)
    assert "On this screen before" in text
    assert "what your presses did on this screen before" in text
    assert _AFFORDANCE_SENTENCE in text


def test_brief_without_affordances():
    from pimlo.brief import AFFORDANCE_TEXT, MEMORY_DIFF_TEXT, PLAYER, _AFFORDANCE_SENTENCE
    from pimlo.brief import without_affordances, without_memory_diffs
    base = player_brief(GB)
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


def test_brief_has_notebook_hygiene_on_the_add_line():
    from pimlo.brief import PLAYER
    assert PLAYER.count(HYGIENE.strip()) == 1
    assert HYGIENE.strip() in player_brief(GB)


def test_brief_with_repeat_presses_on_has_the_sentence_once():
    from pimlo.brief import _REPEAT_SENTENCE
    text = player_brief(GB)
    filled = player_brief(GB, _REPEAT_SENTENCE)
    assert text.count(filled) == 1
    assert text.index(filled) > text.index("Thinking is slow and pressing is fast:")
    assert text.index(filled) < text.index("The game may ignore presses")


def test_brief_without_repeat_presses():
    from pimlo.brief import REPEAT_TEXT, PLAYER, _REPEAT_SENTENCE, without_repeat
    base = player_brief(GB)
    for on, _ in REPEAT_TEXT:
        assert PLAYER.count(on) == 1
    off = player_brief(GB, without_repeat(PLAYER))
    assert player_brief(GB, _REPEAT_SENTENCE) in base and player_brief(GB, _REPEAT_SENTENCE) not in off
    assert '"repeat"' not in off
    assert "The game may ignore presses while it is busy" in off
    assert "\n\n\n" not in off and "\n\n" not in off[off.index("Thinking is slow"):off.index("The game may ignore")]
    assert without_repeat(PLAYER) == without_repeat(without_repeat(PLAYER))
    for w in GAME_WORDS:
        assert w not in off.lower()


def test_without_press_outcomes_removes_only_its_sentence():
    from pimlo.brief import PLAYER, _PRESS_OUTCOMES_SENTENCE, without_affordances, without_press_outcomes
    off = without_press_outcomes(PLAYER)
    assert '"(changed)" or "(no change)"' not in off  # the press-locations sentence also says "(no change)"
    assert off == PLAYER.replace("\n" + _PRESS_OUTCOMES_SENTENCE, "")
    assert "Judge a turn by your" in off
    both = without_affordances(off)
    assert "On this screen before" not in both
    assert both == without_press_outcomes(without_affordances(PLAYER))


def test_brief_without_movement_summary():
    from pimlo.brief import MOTION_TEXT, PLAYER, _MOTION_SENTENCE
    from pimlo.brief import without_affordances, without_memory_diffs
    base = player_brief(GB)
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
    others = (without_affordances, without_memory_diffs)
    for other in others:
        assert without_movement_summary(other(base)) == other(without_movement_summary(base))
    assert ", ," not in off and "  " not in off and "\n\n\n" not in off


def test_brief_without_button_labels_note_removes_only_its_sentence():
    from pimlo.brief import _LABELS_SENTENCE
    base = player_brief(GB)
    assert base.count("\n" + _LABELS_SENTENCE) == 1
    off = without_button_labels_note(base)
    assert off == base.replace("\n" + _LABELS_SENTENCE, "")
    assert len(base) - len(off) == len("\n" + _LABELS_SENTENCE)
    assert "Find out what each button does" in off
    assert "Button names are only labels" not in off


def test_brief_movement_summary_sentence_is_game_agnostic():
    from pimlo.brief import _MOTION_SENTENCE
    for w in GAME_WORDS:
        assert w not in _MOTION_SENTENCE.lower()


def test_brief_without_show_removed_removes_only_its_sentence():
    from pimlo.brief import _REFLECT_SENTENCE, _REMOVED_SENTENCE
    base = player_brief(GB)
    assert base.count(_REMOVED_SENTENCE) == 1
    off = without_show_removed(base)
    assert off == base.replace("\n" + _REMOVED_SENTENCE, "")
    assert len(base) - len(off) == len("\n" + _REMOVED_SENTENCE)
    assert "deletes an entry.\n" + _REFLECT_SENTENCE + "\n{\"op\": \"edit\"" in off  # the reflect sentence stays
    assert _REMOVED_SENTENCE not in off


def test_brief_show_removed_sentence_is_game_agnostic():
    from pimlo.brief import _REMOVED_SENTENCE
    for w in GAME_WORDS:
        assert w not in _REMOVED_SENTENCE.lower()


def test_brief_numbers_follow_platform():
    text = player_brief(WIDE)
    for sub in ("Buttons: B, A, MODE, START, UP, DOWN, LEFT, RIGHT, C, Y, X, Z.", "runs at 50 frames per second",
                "(1-50; about 7 is a tap", "(0-100)", "hold defaults to 7", '{"wait": 25}', "at least 13 frames",
                "as 6 hex digits", '"XXXXXX"', "(6 hex digits,", "FF0000-FFFFFF", "every 32 pixels",
                '{"buttons": ["A"], "hold": 7'):
        assert sub in text, sub
    for sub in ("1-60", "0-120", "16 frames", "4 hex digits", '"XXXX"', "every 16 pixels", '"hold": 8'):
        assert sub not in text, sub
    for name in next(spec for spec in prompts.REGISTRY if spec.id == "player_brief").placeholders:
        assert "{" + name + "}" not in text, name


def test_brief_for_current_console_keeps_its_numbers():
    text = player_brief(GB)
    for sub in ("(1-60; about 8 is a tap", "(0-120)", '{"wait": 30}', "at least 16 frames", "as 4 hex digits",
                '"XXXX"', "C000-DFFF, FF80-FFFE", "every 16 pixels", '{"buttons": ["A"], "hold": 8, "wait": 4}'):
        assert sub in text, sub


def test_brief_without_memory_map():
    text = player_brief(Platform(("A", "B"), 60.0, 160, 144))
    assert "The readable addresses are none, because this game's emulator does not say which memory is readable" in text


def test_example_button_without_A():
    text = player_brief(Platform(("BUTTON", "UP", "DOWN", "LEFT", "RIGHT"), 60.0, 160, 144))
    assert '"buttons": ["BUTTON"]' in text


def test_without_reflect_removes_only_its_sentence():
    from pimlo.brief import PLAYER, _REFLECT_SENTENCE, without_reflect
    assert _REFLECT_SENTENCE in PLAYER
    off = without_reflect(PLAYER)
    assert "review turn" not in off
    assert off == PLAYER.replace("\n" + _REFLECT_SENTENCE, "")
    assert "Your notebook is your only memory" in off


def test_without_before_after_removes_only_its_sentence():
    from pimlo.brief import PLAYER, _BEFORE_AFTER_SENTENCE, without_before_after
    assert _BEFORE_AFTER_SENTENCE in PLAYER
    off = without_before_after(PLAYER)
    assert "two images" not in off
    assert off == PLAYER.replace("\n" + _BEFORE_AFTER_SENTENCE, "")
    assert "Judge a turn by your" in off


def test_press_locations_sentence_is_inserted_and_removed_alone():
    from pimlo.brief import PLAYER, PRESS_LOCATIONS_TEXT, _PRESS_LOCATIONS_SENTENCE, without_press_locations
    full = player_brief(GB)
    assert _PRESS_LOCATIONS_SENTENCE in full and _PRESS_LOCATIONS_SENTENCE in PLAYER
    assert "(changed column 5, row 3)" in full
    off = without_press_locations(full)
    assert _PRESS_LOCATIONS_SENTENCE not in off
    assert off == full.replace("\n" + _PRESS_LOCATIONS_SENTENCE, "")
    for on, _ in PRESS_LOCATIONS_TEXT:
        assert on in full and on not in off


def test_fixed_region_sentence_is_inserted_and_removed_alone():
    from pimlo.brief import FIXED_REGION_TEXT, PLAYER, _FIXED_REGION_SENTENCE, _MOTION_SENTENCE, without_fixed_region
    full = player_brief(GB)
    assert _FIXED_REGION_SENTENCE in full and _FIXED_REGION_SENTENCE in PLAYER
    assert full.index(_FIXED_REGION_SENTENCE) == full.index(_MOTION_SENTENCE) + len(_MOTION_SENTENCE) + 1
    off = without_fixed_region(full)
    assert _FIXED_REGION_SENTENCE not in off
    assert off == full.replace("\n" + _FIXED_REGION_SENTENCE, "")
    for on, _ in FIXED_REGION_TEXT:
        assert on in full and on not in off


def test_new_switches_off_leave_the_brief_as_it_was_before_them():
    # Stripping both new sentences leaves exactly the pre-change template: only those two sentences were added.
    from pimlo.brief import PLAYER, _FIXED_REGION_SENTENCE, _PRESS_LOCATIONS_SENTENCE, without_fixed_region, without_press_locations
    assert without_fixed_region(without_press_locations(player_brief(GB))) == player_brief(GB).replace(
        "\n" + _PRESS_LOCATIONS_SENTENCE, "").replace("\n" + _FIXED_REGION_SENTENCE, "")
    assert without_fixed_region(without_press_locations(PLAYER)) == PLAYER.replace(
        "\n" + _PRESS_LOCATIONS_SENTENCE, "").replace("\n" + _FIXED_REGION_SENTENCE, "")


def test_with_press_cap_replaces_the_number_only():
    from pimlo.brief import PLAYER
    capped = with_press_cap(player_brief(GB), 3)
    assert 'Send up to 3 presses per turn (this run\'s limit) in "presses"' in capped
    assert "Send up to 12 presses" not in capped
    assert with_press_cap(player_brief(GB), 12).replace("(this run's limit) ", "") == player_brief(GB)
    assert capped.replace('Send up to 3 presses per turn (this run\'s limit) in "presses"', 'Send up to 12 presses per turn in "presses"') == player_brief(GB)
    assert PLAYER.count('Send up to 12 presses per turn in "presses"') == 1


def test_with_press_cap_returns_the_brief_unchanged_when_the_text_is_missing():
    assert with_press_cap("no limit sentence here", 3) == "no limit sentence here"
    twice = 'Send up to 12 presses per turn in "presses"; Send up to 12 presses per turn in "presses"'
    assert with_press_cap(twice, 3) == twice
