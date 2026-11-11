import json
import random
import string
from dataclasses import asdict

import pytest

from pimlo.buttons import Press
from pimlo.fast_brain import FastQuestion
from pimlo.notebook import (
    HALVE_EVERY, REPEAT_TURNS, TOMBSTONES, Entry, Notebook, Tombstone, _is_duplicate, _press,
    _topic_similarity, describe_op, parse_address, readable,
)
from pimlo.platform import Platform

GB = Platform(("A", "B", "SELECT", "START", "UP", "DOWN", "LEFT", "RIGHT"), 59.7275, 160, 144, ((0xC000, 0x2000), (0xFF80, 0x7F)))
WIDE = Platform(("B", "A", "MODE", "START", "UP", "DOWN", "LEFT", "RIGHT", "C", "Y", "X", "Z"), 50.0, 320, 224, ((0xFF0000, 0x10000),))


def _distinct(n: int) -> list[str]:
    """n texts that are different topics: each is its own random 30-letter word in a short sentence, so no two are similar."""
    rng = random.Random(7)
    return ["".join(rng.choice(string.ascii_lowercase) for _ in range(30)) + " is here" for _ in range(n)]


EMPTY = "each option must describe the game state in which that button is right; empty options give the fast helper nothing to choose between"
TWO = "a fast question needs at least 2 options to choose between"
NO_SLOT = "a fast question must read at least one named byte, like {x}; name a byte first with a name op, then use {its_name} in the options"


def test_press_defaults_hold_and_wait():
    assert _press({"buttons": ["A"]}, GB) == Press(frozenset({"A"}), 8, 0)
    assert _press({"buttons": ["A"], "hold": 8}, GB).wait == 0
    assert _press({"buttons": ["A"], "wait": 4}, GB).hold == 8
    with pytest.raises(ValueError):
        _press({"buttons": ["A"], "wait": "x"}, GB)


def test_wait_only_press_and_bad_presses():
    assert _press({"wait": 30}, GB) == Press(frozenset(), 0, 30)
    assert _press({"buttons": [], "hold": 8, "wait": 4}, GB) == Press(frozenset(), 0, 4)
    assert _press({"buttons": ["A"]}, GB) == Press(frozenset({"A"}), 8, 0)
    for bad in [{}, {"wait": 0}, {"buttons": []}, {"hold": 8}]:
        with pytest.raises(ValueError, match='to do nothing, send {"wait": 30}'):
            _press(bad, GB)
    with pytest.raises(ValueError):
        _press({"wait": 121}, GB)


def test_routine_with_wait_only_press_renders_it():
    n = Notebook(platform=GB)
    assert n.apply([{"op": "routine", "name": "pause", "presses": [{"wait": 30}]}], 1.0) == []
    assert "pause: wait 30" in n.render()


def test_legacy_empty_buttons_routine_still_loads(tmp_path):
    n = Notebook(platform=GB); n.apply([{"op": "routine", "name": "old", "presses": [{"buttons": ["A"]}]}], 1.0)
    p = tmp_path / "nb.json"; n.save(p)
    d = json.loads(p.read_text()); d["routines"]["old"] = [{"buttons": [], "hold": 8, "wait": 0}]
    p.write_text(json.dumps(d))
    assert Notebook.load(p, GB).routines == {"old": [Press(frozenset(), 8, 0)]}


def test_add_vote_delete():
    n = Notebook(platform=GB); n.apply([{"op": "add", "kind": "belief", "text": "byte 0xC000 moves with RIGHT", "evidence": "turn 3"}], 1.0)
    (bid,) = n.entries; assert n.entries[bid].votes == 2
    n.apply([{"op": "vote", "id": bid, "delta": -1}, {"op": "vote", "id": bid, "delta": -1}], 2.0)
    assert bid not in n.entries


def test_rejects_bad_ops_with_reasons():
    errs = Notebook(platform=GB).apply([{"op": "vote", "id": "nope", "delta": 1}, {"op": "name", "name": "x", "address": "0x0100"},
                             {"op": "fast", "question": "q", "options": {"UP": "{hp}"}}, {"op": "teleport"}], 1.0)
    assert len(errs) == 4 and all(isinstance(e, str) and e for e in errs)


def test_rejects_malformed_fields_without_raising():
    errs = Notebook(platform=GB).apply([
        "junk", {"op": "add", "kind": "nope", "text": "t", "evidence": "e"},
        {"op": "add", "kind": "belief", "text": 5, "evidence": "e"},
        {"op": "vote", "id": "b1", "delta": 5}, {"op": "name", "name": "x", "address": "zz"},
        {"op": "routine", "name": "r", "presses": [{"buttons": ["X"], "hold": 1, "wait": 0}]},
        {"op": "routine", "name": "r", "presses": [{"buttons": ["A"], "hold": 1, "wait": 0}] * 13},
        {"op": "routine", "name": "r", "presses": [{"buttons": ["A"], "hold": "x", "wait": 0}]},
    ], 1.0)
    assert len(errs) == 8


def test_good_ops():
    n = Notebook(platform=GB)
    errs = n.apply([
        {"op": "name", "name": "hp", "address": "0xC000"},
        {"op": "routine", "name": "r", "presses": [{"buttons": ["A"], "hold": 2, "wait": 3}]},
        {"op": "fast", "question": "hp {hp}?", "options": {"UP": "{hp+1}", "DOWN": "{hp-1}"}},
        {"op": "goal", "text": "explore"},
    ], 1.0)
    assert errs == [] and n.named == {"hp": 0xC000} and n.goal == "explore"
    assert n.routines["r"] == [Press(frozenset({"A"}), 2, 3)]
    assert n.fast == FastQuestion("hp {hp}?", {"UP": "{hp+1}", "DOWN": "{hp-1}"})
    assert n.apply([{"op": "clear_fast"}], 2.0) == [] and n.fast is None


def test_cap_drops_lowest_votes_first():
    n = Notebook(cap_chars=300, platform=GB)
    for i, text in enumerate(_distinct(20)): n.apply([{"op": "add", "kind": "lesson", "text": text, "evidence": "e"}], float(i))
    n.apply([{"op": "vote", "id": "l20", "delta": 1}], 30.0)
    dropped = n.enforce_cap(); assert "l20" in n.entries and dropped and len(n.render()) <= 300


def test_save_is_atomic(tmp_path, monkeypatch):
    n = Notebook(platform=GB); n.apply([{"op": "goal", "text": "explore"}], 1.0); p = tmp_path / "nb.json"; n.save(p)
    monkeypatch.setattr("os.replace", lambda *a: (_ for _ in ()).throw(OSError("killed")))
    n.apply([{"op": "goal", "text": "changed"}], 2.0)
    with pytest.raises(OSError): n.save(p)
    assert Notebook.load(p, GB).goal == "explore"


def test_round_trip(tmp_path):
    n = Notebook(platform=GB)
    n.apply([{"op": "add", "kind": "place", "text": "t is here", "evidence": "e"},
             {"op": "name", "name": "hp", "address": "0xC000"},
             {"op": "routine", "name": "r", "presses": [{"buttons": ["A", "B"], "hold": 2, "wait": 3}]},
             {"op": "fast", "question": "q {hp}", "options": {"UP": "{hp}", "DOWN": "x"}}, {"op": "goal", "text": "g"}], 1.0)
    p = tmp_path / "nb.json"; n.save(p); m = Notebook.load(p, GB)
    assert (m.entries, m.routines, m.named, m.fast, m.goal) == (n.entries, n.routines, n.named, n.fast, n.goal)
    m.apply([{"op": "add", "kind": "place", "text": "river bank", "evidence": "e"}], 2.0)
    assert set(m.entries) == {"p1", "p2"}


JUNK = [0, None, {}, [], ["b1"], {"a": 1}, 1.5, True]  # 0: a vote delta of 0 is junk, any other int is a valid vote
GOOD = {
    "add": {"kind": "belief", "text": "t is here", "evidence": "e"}, "vote": {"id": "b1", "delta": 1},
    "forget": {"id": "b1"}, "goal": {"text": "g"},
    "routine": {"name": "r", "presses": [{"buttons": ["A"], "hold": 1, "wait": 0}]},
    "name": {"name": "hp", "address": "0xC000"},
    "fast": {"question": "q", "options": {"UP": "x"}},
}


def _snapshot(n):
    return (dict(n.entries), n.goal, dict(n.routines), dict(n.named), n.fast)


def _cases():
    for op, fields in GOOD.items():
        for field in fields:
            for junk in JUNK:
                if junk == fields[field]:
                    continue
                yield {"op": op, **fields, field: junk}
    for junk in JUNK:
        yield {"op": junk}
    yield {"op": "routine", "name": "r", "presses": [{"buttons": [["A"]], "hold": 1, "wait": 0}]}
    yield {"op": "routine", "name": "r", "presses": [{"buttons": "A", "hold": 1, "wait": 0}]}
    yield {"op": "fast", "question": "q", "options": {"UP": 5}}
    yield {"op": "fast", "question": "q", "options": {5: "x"}}


@pytest.mark.parametrize("bad", list(_cases()), ids=lambda b: repr(b)[:60])
def test_apply_never_raises_on_junk_fields(bad):
    n = Notebook(platform=GB); n.apply([{"op": "add", "kind": "belief", "text": "t is here", "evidence": "e"}], 1.0)
    before = _snapshot(n)
    assert len(n.apply([bad], 2.0)) == 1 and _snapshot(n) == before


def test_routines_bounded_to_eight_oldest_dropped():
    n = Notebook(platform=GB)
    for i in range(9):
        assert n.apply([{"op": "routine", "name": f"r{i}", "presses": [{"buttons": ["A"]}]}], float(i)) == []
    assert list(n.routines) == [f"r{i}" for i in range(1, 9)]


def test_replacing_routine_keeps_its_slot():
    n = Notebook(platform=GB)
    n.apply([{"op": "routine", "name": f"r{i}", "presses": [{"buttons": ["A"]}]} for i in range(8)], 1.0)
    n.apply([{"op": "routine", "name": "r0", "presses": [{"buttons": ["B"]}]}], 2.0)
    assert list(n.routines) == [f"r{i}" for i in range(8)]
    assert n.routines["r0"] == [Press(frozenset({"B"}), 8, 0)]


def test_named_bounded_to_24_oldest_dropped():
    n = Notebook(platform=GB)
    for i in range(25):
        assert n.apply([{"op": "name", "name": f"n{i}", "address": 0xC000 + i}], 1.0) == []
    assert len(n.named) == 24 and "n0" not in n.named and "n24" in n.named


def test_named_values_use_platform_address_width():
    n = Notebook(platform=WIDE)
    assert n.apply([{"op": "name", "name": "x", "address": "FF0010"}], 1.0) == []
    assert "Named values: x=0xFF0010" in n.render()
    g = Notebook(platform=GB)
    assert g.apply([{"op": "name", "name": "y", "address": "C000"}], 1.0) == []
    assert "y=0xC000" in g.render()


def test_goal_truncated_to_200():
    n = Notebook(platform=GB)
    n.apply([{"op": "goal", "text": "g" * 300}], 1.0)
    assert n.goal == "g" * 200


def test_enforce_cap_keeps_lessons_when_routines_are_full():
    n = Notebook(platform=GB)
    for i in range(40):
        n.apply([{"op": "routine", "name": f"r{i}", "presses": [{"buttons": ["A", "B"], "hold": 8, "wait": 0}] * 12}], 1.0)
    for text in _distinct(5):
        n.apply([{"op": "add", "kind": "lesson", "text": text, "evidence": "e"}], 1.0)
    assert n.enforce_cap() == []
    assert sum(e.kind == "lesson" for e in n.entries.values()) == 5


def test_enforce_cap_never_deletes_entries_for_non_entry_overflow():
    n = Notebook(cap_chars=100, platform=GB)
    n.apply([{"op": "goal", "text": "x" * 200}, {"op": "add", "kind": "lesson", "text": "keep me", "evidence": "e"}], 1.0)
    assert n.enforce_cap() == [] and len(n.entries) == 1
    empty = Notebook(cap_chars=10, platform=GB)
    empty.apply([{"op": "goal", "text": "x" * 50}], 1.0)
    assert empty.enforce_cap() == []  # no entries and still over the cap: stops at once


def test_rejects_unusable_fast_questions_and_keeps_the_old_one():
    n = Notebook(platform=GB)
    n.apply([{"op": "name", "name": "x", "address": "0xC000"},
             {"op": "fast", "question": "Which moves x?", "options": {"UP": "x is {x}", "DOWN": "x is {x}-1"}}], 1.0)
    before = n.fast
    assert before is not None
    cases = [
        ({"UP": "", "DOWN": ""}, "What does the text box mean now?", EMPTY),
        ({"UP": "   ", "DOWN": "x is {x}"}, "Which moves x?", EMPTY),
        ({"UP": "x is {x}"}, "Which moves x?", TWO),
        ({"UP": "text box", "DOWN": "menu"}, "What does the text box mean now?", NO_SLOT),
    ]
    for options, question, msg in cases:
        errs = n.apply([{"op": "fast", "question": question, "options": options}], 2.0)
        assert errs == [f"fast: {msg}"], (options, errs)
        assert n.fast is before


def test_accepts_fast_question_with_a_named_byte():
    n = Notebook(platform=GB)
    errs = n.apply([{"op": "name", "name": "x", "address": "0xC000"},
                    {"op": "fast", "question": "Which button moves x toward 40?",
                     "options": {"RIGHT": "x is {x}, which is below 40", "LEFT": "x is {x}, which is above 40"}}], 1.0)
    assert errs == []
    assert n.fast == FastQuestion("Which button moves x toward 40?",
                                  {"RIGHT": "x is {x}, which is below 40", "LEFT": "x is {x}, which is above 40"})
    assert n.apply([{"op": "fast", "question": "x is {x+1}. Which?", "options": {"UP": "up", "DOWN": "down"}}], 2.0) == []


def _state(n):
    return {k: asdict(v) for k, v in n.entries.items()}


def _lessons(n, *texts):
    for i in range(0, len(texts), 2):  # at most 2 new entries per apply()
        n.apply([{"op": "add", "kind": "lesson", "text": t, "evidence": "e"} for t in texts[i:i + 2]], 1.0)


def test_edit_replaces_text_keeps_votes_and_confirms():
    n = Notebook(platform=GB)
    _lessons(n, "wall blocks the way north")
    n.apply([{"op": "vote", "id": "l1", "delta": 1}], 2.0)
    assert n.apply([{"op": "edit", "id": "l1", "text": "wall blocks north", "evidence": "turn 9"}], 5.0) == []
    e = n.entries["l1"]
    assert (e.text, e.evidence, e.votes, e.confirmed) == ("wall blocks north", "turn 9", 3, 5.0)


def test_edit_missing_id_lists_current_ids_and_changes_nothing():
    n = Notebook(platform=GB)
    _lessons(n, "wall blocks the way north", "rapid button presses fix menus")
    before = _state(n)
    assert n.apply([{"op": "edit", "id": "l9", "text": "x", "evidence": "e"}], 2.0) == [
        "edit: no entry 'l9': that id was never given out; an entry's id appears in your notebook after its add succeeds; current ids: l1, l2"]
    assert _state(n) == before


def test_merge_sums_votes_keeps_first_id_and_deletes_the_rest():
    n = Notebook(platform=GB)
    _lessons(n, "wall blocks the way north", "rapid button presses fix menus", "menu text needs confirm")
    n.apply([{"op": "vote", "id": "l2", "delta": 1}], 2.0)
    errs = n.apply([{"op": "merge", "ids": ["l2", "l1", "l3"], "text": "menus and walls", "evidence": "turns"}], 3.0)
    assert errs == []
    assert list(n.entries) == ["l2"]
    e = n.entries["l2"]
    assert (e.text, e.evidence, e.votes, e.confirmed) == ("menus and walls", "turns", 7, 3.0)


def test_merge_caps_summed_votes_at_20():
    n = Notebook(platform=GB)
    _lessons(n, "wall blocks the way north", "rapid button presses fix menus")
    n.entries["l1"].votes, n.entries["l2"].votes = 15, 12
    assert n.apply([{"op": "merge", "ids": ["l1", "l2"], "text": "t is here", "evidence": "e"}], 2.0) == []
    assert n.entries["l1"].votes == 20


@pytest.mark.parametrize("ids, msg", [
    (["l1"], "merge: merge needs at least 2 ids"),
    (["l1", "l1"], "merge: merge needs at least 2 ids"),
    (["l1", "p1"], "merge: merge ids must all be one kind"),
    (["l1", "l9"], "merge: no entry 'l9': that id was never given out; an entry's id appears in your notebook after its add succeeds; current ids: l1, p1"),
    ("l1", "merge: ids must be a list of id strings"),
])
def test_merge_errors_change_nothing(ids, msg):
    n = Notebook(platform=GB)
    _lessons(n, "wall blocks the way north")
    n.apply([{"op": "add", "kind": "place", "text": "north gate", "evidence": "e"}], 1.0)
    before = _state(n)
    assert n.apply([{"op": "merge", "ids": ids, "text": "t", "evidence": "e"}], 2.0) == [msg]
    assert _state(n) == before


def test_duplicate_is_not_added_and_not_voted():
    n = Notebook(platform=GB)
    _lessons(n, "wall blocks the way north")
    errs = n.apply([{"op": "add", "kind": "lesson", "text": "wall blocks the way north now", "evidence": "e"}], 4.0)
    assert errs == ["add: already known as l1; not added again. Vote it +1 only if it held this turn"]
    assert list(n.entries) == ["l1"] and n.entries["l1"].votes == 2 and n.entries["l1"].confirmed == 1.0


def test_duplicate_of_a_one_vote_entry_leaves_it_at_one_vote():
    n = Notebook(platform=GB)
    _lessons(n, "wall blocks the way north")
    n.apply([{"op": "vote", "id": "l1", "delta": -1}], 2.0)
    assert n.entries["l1"].votes == 1
    errs = n.apply([{"op": "add", "kind": "lesson", "text": "wall blocks the way north now", "evidence": "e"}], 3.0)
    assert errs == ["add: already known as l1; not added again. Vote it +1 only if it held this turn"]
    assert n.entries["l1"].votes == 1 and n.entries["l1"].confirmed == 1.0


def test_non_duplicate_is_still_added():
    n = Notebook(platform=GB)
    _lessons(n, "wall blocks the way north")
    assert n.apply([{"op": "add", "kind": "lesson", "text": "rapid button presses fix menus", "evidence": "e"}], 2.0) == []
    assert list(n.entries) == ["l1", "l2"]


def test_duplicate_only_matches_the_same_kind():
    n = Notebook(platform=GB)
    _lessons(n, "wall blocks the way north")
    assert n.apply([{"op": "add", "kind": "place", "text": "wall blocks the way north", "evidence": "e"}], 2.0) == []
    assert set(n.entries) == {"l1", "p1"}


def test_vote_is_capped_at_20():
    n = Notebook(platform=GB)
    _lessons(n, "wall blocks the way north")
    for i in range(30):
        assert n.apply([{"op": "vote", "id": "l1", "delta": 1}], 2.0 + i) == []
    assert n.entries["l1"].votes == 20
    n.apply([{"op": "add", "kind": "lesson", "text": "wall blocks the way north now", "evidence": "e"}], 50.0)
    assert n.entries["l1"].votes == 20


SAME_TOPIC_L1 = "same topic as l1; not added. Edit l1 to hold what you learned (one entry per topic), or vote it"


@pytest.mark.parametrize("first, second", [
    ("Press A to open the menu", "Press B to open the menu"),
    ("Door 1 is locked", "Door 2 is locked"),
    ("Hold A to fight the boss now", "Hold B to fight the boss now"),
])
def test_button_or_number_difference_is_the_same_topic(first, second):
    n = Notebook(platform=GB)
    n.apply([{"op": "add", "kind": "lesson", "text": first, "evidence": "e"}], 1.0)
    assert n.apply([{"op": "add", "kind": "lesson", "text": second, "evidence": "e"}], 2.0) == [f"add: {SAME_TOPIC_L1}"]
    assert [e.text for e in n.entries.values()] == [first]


def test_reworded_copy_of_a_lesson_is_refused_as_the_same_topic():
    first = "NPC at house door requires facing EAST and pressing A while adjacent"
    second = "NPC at house door requires moving AWAY then TOWARDS (RIGHT) and pressing A while adjacent facing east"
    assert _topic_similarity(first, second) >= 0.45
    assert not _is_duplicate(first, second)
    n = Notebook(platform=GB)
    n.apply([{"op": "add", "kind": "lesson", "text": first, "evidence": "e"}], 1.0)
    before = _state(n)
    assert n.apply([{"op": "add", "kind": "lesson", "text": second, "evidence": "e"}], 2.0) == [f"add: {SAME_TOPIC_L1}"]
    assert _state(n) == before and n.entries["l1"].votes == 2


def test_unrelated_texts_are_both_added():
    n = Notebook(platform=GB)
    n.apply([{"op": "add", "kind": "lesson", "text": "The door is locked", "evidence": "e"}], 1.0)
    assert n.apply([{"op": "add", "kind": "lesson", "text": "The menu opens with START", "evidence": "e"}], 2.0) == []
    assert [e.text for e in n.entries.values()] == ["The door is locked", "The menu opens with START"]


def test_topic_matching_is_per_kind():
    n = Notebook(platform=GB)
    n.apply([{"op": "add", "kind": "lesson", "text": "wall blocks the way north", "evidence": "e"}], 1.0)
    assert n.apply([{"op": "add", "kind": "place", "text": "wall blocks the way north", "evidence": "e"}], 2.0) == []
    assert set(n.entries) == {"l1", "p1"}


def test_topic_refusal_does_not_use_the_turn_limit():
    n = Notebook(platform=GB)
    _lessons(n, "NPC at house door requires facing EAST and pressing A while adjacent")
    errs = n.apply([
        {"op": "add", "kind": "lesson", "text": "NPC at house door requires moving AWAY then TOWARDS (RIGHT) and pressing A while adjacent facing east", "evidence": "e"},
        {"op": "add", "kind": "lesson", "text": "Walls block movement", "evidence": "e"},
        {"op": "add", "kind": "lesson", "text": "Talk to people by pressing A next to them", "evidence": "e"},
    ], 2.0)
    assert errs == [f"add: {SAME_TOPIC_L1}"]
    assert [e.text for e in n.entries.values()] == [
        "NPC at house door requires facing EAST and pressing A while adjacent",
        "Walls block movement", "Talk to people by pressing A next to them"]


def test_topic_similarity_is_zero_for_texts_without_three_characters():
    assert _topic_similarity("", "wall blocks the way north") == 0.0
    assert _topic_similarity("a", "a") == 0.0
    assert _topic_similarity("wall blocks the way north", "ab") == 0.0


def test_rephrasing_with_only_filler_words_is_a_duplicate():
    n = Notebook(platform=GB)
    n.apply([{"op": "add", "kind": "lesson", "text": "Fast RIGHT then DOWN activates the cluster", "evidence": "e"}], 1.0)
    errs = n.apply([{"op": "add", "kind": "lesson", "text": "Fast RIGHT then DOWN activates cluster", "evidence": "e"}], 2.0)
    assert errs == ["add: already known as l1; not added again. Vote it +1 only if it held this turn"] and list(n.entries) == ["l1"]


def test_missing_id_message_lists_at_most_40_ids():
    n = Notebook(platform=GB)
    for i in range(41):
        n.entries[f"l{i + 1}"] = Entry(f"l{i + 1}", "lesson", "t", "e", 2, 1.0, 1.0)
    ids = ", ".join(f"l{i}" for i in range(1, 41))
    assert n.apply([{"op": "vote", "id": "l99", "delta": 1}], 2.0) == [
        f"vote: no entry 'l99': that id was never given out; an entry's id appears in your notebook after its add succeeds; current ids: {ids}"]
    assert n.apply([{"op": "forget", "id": "l99"}], 2.0) == [
        f"forget: no entry 'l99': that id was never given out; an entry's id appears in your notebook after its add succeeds; current ids: {ids}"]


def test_missing_id_message_when_notebook_is_empty():
    assert Notebook(platform=GB).apply([{"op": "forget", "id": "l1"}], 1.0) == [
        "forget: no entry 'l1': that id was never given out; an entry's id appears in your notebook after its add succeeds; current ids: none"]


@pytest.mark.parametrize("op, text", [
    ({"op": "add", "kind": "lesson", "text": "hello world", "evidence": "e"}, "add lesson: hello world"),
    ({"op": "vote", "id": "l3", "delta": 1}, "vote l3 +1"),
    ({"op": "vote", "id": "l3", "delta": -1}, "vote l3 -1"),
    ({"op": "edit", "id": "l3", "text": "new", "evidence": "e"}, "edit l3: new"),
    ({"op": "merge", "ids": ["l3", "l7"], "text": "t", "evidence": "e"}, "merge l3,l7 → l3"),
    ({"op": "forget", "id": "l3"}, "forget l3"),
    ({"op": "goal", "text": "explore"}, "goal: explore"),
    ({"op": "routine", "name": "walk", "presses": []}, "routine walk"),
    ({"op": "name", "name": "x", "address": 0xC0F3}, "name x = C0F3"),
    ({"op": "fast", "question": "which?", "options": {}}, "fast: which?"),
    ({"op": "clear_fast"}, "clear fast"),
    ({"op": "teleport"}, "?"),
])
def test_describe_op_for_every_kind(op, text):
    assert describe_op(op) == text


def test_describe_op_truncates_long_text_to_80_chars():
    s = describe_op({"op": "add", "kind": "lesson", "text": "x" * 300, "evidence": "e"})
    assert len(s) <= 80 and s.startswith("add lesson: x") and s.endswith("…")


@pytest.mark.parametrize("junk", [5, None, [], "add", 1.5, True, {}, {"op": None}, {"op": ["x"]},
                                  {"op": "merge", "ids": 5}, {"op": "vote", "delta": {"a": 1}},
                                  {"op": "name", "name": None, "address": [1]}])
def test_describe_op_never_raises(junk):
    s = describe_op(junk)
    assert isinstance(s, str) and len(s) <= 80


@pytest.mark.parametrize("addr", ["C0F3", "c0f3", "0xC0F3", "0XC0F3", " C0F3 ", 0xC0F3])
def test_parse_address_accepts_hex_with_or_without_prefix(addr):
    assert parse_address(addr, GB) == 0xC0F3


@pytest.mark.parametrize("addr", ["ZZ", "", "0x", "C0F3A", "-1"])
def test_parse_address_rejects_non_hex(addr):
    with pytest.raises(ValueError, match="^bad address .*: use 4 hex digits, with or without 0x$"):
        parse_address(addr, GB)


def test_readable_formats_ranges():
    assert readable([(0xC000, 0x2000), (0xFF80, 0x7F)], 4) == "C000-DFFF, FF80-FFFE"
    assert readable([(0x8000, 0x100)], 4) == "8000-80FF"


def test_parse_address_still_requires_mapped_memory():
    with pytest.raises(ValueError, match="is not in mapped memory") as err:
        parse_address("0000", GB)
    assert str(err.value) == "address 0x0000 is not in mapped memory; readable: " + readable(GB.regions, 4)
    with pytest.raises(ValueError, match="is not in mapped memory"):
        parse_address("0100", GB)
    with pytest.raises(ValueError, match="bad address True"):
        parse_address(True, GB)


def test_name_op_accepts_hex_without_prefix():
    n = Notebook(platform=GB)
    assert n.apply([{"op": "name", "name": "hp", "address": "C0F3"}], 1.0) == []
    assert n.named == {"hp": 0xC0F3}


def _old_lessons(n, count, votes_of):
    for i in range(1, count + 1):
        n.apply([{"op": "add", "kind": "lesson", "text": _distinct(count)[i - 1], "evidence": "e"}], float(i))
        n.entries[f"l{i}"].votes = votes_of(i)


def test_enforce_cap_protects_new_entries_over_high_vote_old_ones():
    n = Notebook(platform=GB)
    _old_lessons(n, 10, lambda i: 10 + i)  # l1 has the fewest votes, l10 the most
    n.cap_chars = len(n._full())  # exactly full
    n.apply([{"op": "add", "kind": "lesson", "text": "fresh rule about doors", "evidence": "e"}], 100.0)
    dropped = n.enforce_cap()
    assert "l11" in n.entries and dropped[0] == "l1"
    assert len(n.render()) <= n.cap_chars


def test_enforce_cap_drops_oldest_protected_when_only_protected_remain():
    n = Notebook(platform=GB)
    _old_lessons(n, 5, lambda i: 5)
    n.cap_chars = len(n._full()) - 1
    assert n.enforce_cap() == ["l1"]
    assert list(n.entries) == ["l2", "l3", "l4", "l5"]


def test_load_clamps_votes_to_cap(tmp_path):
    n = Notebook(platform=GB)
    n.apply([{"op": "add", "kind": "belief", "text": "door opens north", "evidence": "e"}], 1.0)
    n.entries["b1"].votes = 22
    p = tmp_path / "nb.json"
    n.save(p)
    assert Notebook.load(p, GB).entries["b1"].votes == 20


def test_vote_stops_at_cap():
    n = Notebook(platform=GB)
    n.apply([{"op": "add", "kind": "belief", "text": "door opens north", "evidence": "e"}], 1.0)
    n.entries["b1"].votes = 20
    n.apply([{"op": "vote", "id": "b1", "delta": 1}], 2.0)
    assert n.entries["b1"].votes == 20


def test_third_new_entry_in_one_turn_is_rejected():
    n = Notebook(platform=GB)
    errs = n.apply([{"op": "add", "kind": "lesson", "text": "alpha beta gamma", "evidence": "e"},
                    {"op": "add", "kind": "lesson", "text": "delta epsilon zeta", "evidence": "e"},
                    {"op": "add", "kind": "lesson", "text": "eta theta iota", "evidence": "e"}], 1.0)
    assert errs == ["add: at most 2 new entries per turn; vote, edit or merge existing ones instead"]
    assert sorted(e.text for e in n.entries.values()) == ["alpha beta gamma", "delta epsilon zeta"]


def test_duplicate_add_does_not_use_the_turn_limit():
    n = Notebook(platform=GB)
    errs = n.apply([{"op": "add", "kind": "lesson", "text": "alpha beta gamma", "evidence": "e"},
                    {"op": "add", "kind": "lesson", "text": "delta epsilon zeta", "evidence": "e"},
                    {"op": "add", "kind": "lesson", "text": "alpha beta gamma", "evidence": "e"}], 1.0)
    assert errs == ["add: already known as l1; not added again. Vote it +1 only if it held this turn"]
    assert n.entries["l1"].votes == 2 and len(n.entries) == 2
    n.apply([{"op": "add", "kind": "lesson", "text": "eta theta iota", "evidence": "e"}], 2.0)
    assert len(n.entries) == 3  # a new turn starts a fresh limit


def test_evidence_is_optional_for_add_edit_and_merge():
    n = Notebook(platform=GB)
    assert n.apply([{"op": "add", "kind": "lesson", "text": "wall blocks north"}], 1.0) == []
    assert n.apply([{"op": "add", "kind": "lesson", "text": "menus need confirm", "evidence": None}], 1.0) == []
    assert n.entries["l1"].evidence == "" and n.entries["l2"].evidence == ""
    assert n.apply([{"op": "edit", "id": "l1", "text": "wall blocks the north path"}], 2.0) == []
    assert n.entries["l1"].text == "wall blocks the north path" and n.entries["l1"].evidence == ""
    assert n.apply([{"op": "merge", "ids": ["l1", "l2"], "text": "walls and menus"}], 3.0) == []
    assert n.entries["l1"].text == "walls and menus" and n.entries["l1"].evidence == ""


def test_text_is_still_required_and_evidence_must_be_text():
    n = Notebook(platform=GB)
    errs = n.apply([{"op": "add", "kind": "lesson", "evidence": "e"},
                    {"op": "add", "kind": "lesson", "text": "  ", "evidence": "e"},
                    {"op": "add", "kind": "lesson", "text": "t", "evidence": 5}], 1.0)
    assert len(errs) == 3 and n.entries == {}


def test_vote_accepts_any_nonzero_int_and_applies_its_sign():
    n = Notebook(platform=GB)
    n.apply([{"op": "add", "kind": "belief", "text": "door opens north", "evidence": "e"}], 1.0)
    n.apply([{"op": "vote", "id": "b1", "delta": 5}], 2.0)
    assert n.entries["b1"].votes == 3 and n.entries["b1"].confirmed == 2.0
    n.apply([{"op": "vote", "id": "b1", "delta": -7}], 3.0)
    assert n.entries["b1"].votes == 2 and n.entries["b1"].confirmed == 2.0
    for bad in (0, "1", 1.0, True, None):
        errs = n.apply([{"op": "vote", "id": "b1", "delta": bad}], 4.0)
        assert errs == ["vote: delta must be a non-zero whole number"], bad
    assert n.entries["b1"].votes == 2


def _spaced_lessons(n, count):
    for i, text in enumerate(_distinct(count)):
        n.apply([{"op": "add", "kind": "lesson", "text": text, "evidence": "e"}], float(i + 1))


def test_halve_votes_spares_five_newest_and_keeps_at_least_one():
    n = Notebook(platform=GB)
    _spaced_lessons(n, 8)
    for eid, votes in zip(["l1", "l2", "l3", "l4", "l5", "l6", "l7", "l8"], [20, 3, 1, 7, 8, 9, 10, 11]):
        n.entries[eid].votes = votes
    n.halve_votes()
    assert len(n.entries) == 8
    assert [n.entries[f"l{i}"].votes for i in range(1, 9)] == [10, 1, 1, 7, 8, 9, 10, 11]


def test_removed_lines_empty_on_fresh_notebook():
    assert Notebook(platform=GB).removed_lines() == ""


def test_removed_lines_forgotten_reads_one_turn_ago():
    n = Notebook(platform=GB)
    _spaced_lessons(n, 2)
    n.apply([{"op": "forget", "id": "l1"}], 3.0)
    assert n.removed_lines() == f"- l1 forgotten 1 turn ago: {n.tombstones['l1'].text}"


def test_removed_lines_voted_out_and_merged():
    n = Notebook(platform=GB)
    _spaced_lessons(n, 3)
    n.apply([{"op": "vote", "id": "l3", "delta": -1}, {"op": "vote", "id": "l3", "delta": -1}], 4.0)
    n.apply([{"op": "merge", "ids": ["l1", "l2"], "text": "walls and doors", "evidence": "e"}], 5.0)
    lines = n.removed_lines().split("\n")
    assert lines[0].startswith("- l2 merged into l1 1 turn ago: ")
    assert lines[1].startswith("- l3 voted out 2 turns ago: ")


def test_removed_lines_cap_drop_reads_dropped_to_keep_the_notebook_short():
    n = Notebook(platform=GB)
    _spaced_lessons(n, 6)
    n.cap_chars = len(n._full()) - 1
    assert n.enforce_cap() == ["l1"]
    assert n.removed_lines() == f"- l1 dropped to keep the notebook short 1 turn ago: {n.tombstones['l1'].text}"


def test_removed_lines_shows_newest_five_newest_first_and_cuts_long_text():
    n = Notebook(platform=GB)
    _spaced_lessons(n, 12)
    n.entries["l7"].text = "x" * 80
    n.apply([{"op": "forget", "id": f"l{i}"} for i in range(1, 8)], 20.0)
    lines = n.removed_lines().split("\n")
    assert [line.split()[1] for line in lines] == ["l7", "l6", "l5", "l4", "l3"]
    assert "l1 " not in n.removed_lines()
    text = lines[0].split(": ", 1)[1]
    assert len(text) == 60 and text.endswith("…")


def test_halve_votes_keep_start_never_lowers_below_two():
    n = Notebook(platform=GB)
    _spaced_lessons(n, 9)
    for eid, votes in zip([f"l{i}" for i in range(1, 10)], [20, 3, 2, 1, 7, 8, 9, 10, 11]):
        n.entries[eid].votes = votes
    assert n.halve_votes(keep_start=True)
    assert [n.entries[f"l{i}"].votes for i in range(1, 10)] == [10, 2, 2, 1, 7, 8, 9, 10, 11]


def test_halve_votes_without_keep_start_goes_to_one():
    n = Notebook(platform=GB)
    _spaced_lessons(n, 9)
    for eid, votes in zip([f"l{i}" for i in range(1, 10)], [20, 3, 2, 1, 7, 8, 9, 10, 11]):
        n.entries[eid].votes = votes
    assert n.halve_votes()
    assert [n.entries[f"l{i}"].votes for i in range(1, 5)] == [10, 1, 1, 1]


def test_halve_votes_noop_with_five_or_fewer_entries():
    n = Notebook(platform=GB)
    _spaced_lessons(n, 5)
    for e in n.entries.values():
        e.votes = 20
    n.halve_votes()
    assert [e.votes for e in n.entries.values()] == [20] * 5


def test_halve_votes_leaves_confirmed_and_goal():
    n = Notebook(platform=GB)
    n.apply([{"op": "goal", "text": "explore"}], 1.0)
    _spaced_lessons(n, 8)
    n.apply([{"op": "vote", "id": "l1", "delta": 1}], 50.0)
    before = {eid: e.confirmed for eid, e in n.entries.items()}
    n.halve_votes()
    assert {eid: e.confirmed for eid, e in n.entries.items()} == before
    assert n.goal == "explore"


def test_last_applied_says_which_ops_changed_the_notebook():
    n = Notebook(platform=GB)
    errs = n.apply([
        {"op": "add", "kind": "lesson", "text": "wall blocks the way north", "evidence": "e"},
        {"op": "add", "kind": "lesson", "text": "wall blocks the way north now", "evidence": "e"},
        {"op": "vote", "id": "l9", "delta": 1},
        {"op": "vote", "id": "l1", "delta": 1},
    ], 1.0)
    assert len(errs) == 2
    assert n.last_applied == [True, False, False, True]
    n.apply([], 2.0)
    assert n.last_applied == []


def test_refused_duplicate_and_same_topic_adds_keep_their_messages_and_are_not_applied():
    n = Notebook(platform=GB)
    _lessons(n, "wall blocks the way north")
    assert n.apply([{"op": "add", "kind": "lesson", "text": "wall blocks the way north now", "evidence": "e"}], 2.0) == [
        "add: already known as l1; not added again. Vote it +1 only if it held this turn"]
    assert n.last_applied == [False]
    t = Notebook(platform=GB)
    _lessons(t, "NPC at house door requires facing EAST and pressing A while adjacent")
    assert t.apply([{"op": "add", "kind": "lesson", "text": "NPC at house door requires moving AWAY then TOWARDS (RIGHT) and pressing A while adjacent facing east", "evidence": "e"}], 2.0) == [
        f"add: {SAME_TOPIC_L1}"]
    assert t.last_applied == [False]


def test_voted_out_id_says_so_in_the_same_turn_and_one_turn_later():
    n = Notebook(platform=GB)
    _lessons(n, "wall blocks the way north")
    errs = n.apply([{"op": "vote", "id": "l1", "delta": -1}, {"op": "vote", "id": "l1", "delta": -1},
                    {"op": "vote", "id": "l1", "delta": 1}], 2.0)
    assert len(errs) == 1 and errs[0].startswith("vote: l1 was voted out this turn (it said: '")
    errs = n.apply([{"op": "edit", "id": "l1", "text": "x", "evidence": "e"}], 3.0)
    assert len(errs) == 1 and errs[0].startswith("edit: l1 was voted out 1 turn ago (it said: '")


def test_forgotten_id_says_so():
    n = Notebook(platform=GB)
    _lessons(n, "wall blocks the way north")
    assert n.apply([{"op": "forget", "id": "l1"}], 2.0) == []
    assert n.apply([{"op": "vote", "id": "l1", "delta": 1}], 3.0) == [
        "vote: l1 was forgotten 1 turn ago (it said: 'wall blocks the way north'); "
        "re-add it only if this screen shows it holds; current ids: none"]


def test_merged_id_points_at_the_survivor_then_says_it_is_gone_too():
    n = Notebook(platform=GB)
    _lessons(n, "wall blocks the way north", "rapid button presses fix menus")
    assert n.apply([{"op": "merge", "ids": ["l1", "l2"], "text": "walls and menus", "evidence": "e"}], 3.0) == []
    assert n.apply([{"op": "vote", "id": "l2", "delta": 1}], 4.0) == [
        "vote: l2 was merged into l1; use l1; current ids: l1"]
    assert n.apply([{"op": "forget", "id": "l1"}], 5.0) == []
    assert n.apply([{"op": "vote", "id": "l2", "delta": 1}], 6.0) == [
        "vote: l2 was merged into l1, which is gone too; current ids: none"]


def test_evicted_id_says_it_was_dropped_to_keep_the_notebook_short():
    n = Notebook(platform=GB)
    _spaced_lessons(n, 6)
    n.cap_chars = len(n._full()) - 1
    assert n.enforce_cap() == ["l1"]
    errs = n.apply([{"op": "vote", "id": "l1", "delta": 1}], 9.0)
    assert len(errs) == 1 and errs[0].startswith(
        "vote: l1 was dropped 1 turn ago to keep the notebook short (it said: '")


def test_id_never_given_out_says_so():
    n = Notebook(platform=GB)
    _lessons(n, "wall blocks the way north", "rapid button presses fix menus")
    assert n.apply([{"op": "vote", "id": "l50", "delta": 1}], 3.0) == [
        "vote: no entry 'l50': that id was never given out; an entry's id appears in your notebook "
        "after its add succeeds; current ids: l1, l2"]


def test_id_below_the_counter_without_a_tombstone_keeps_the_old_message():
    n = Notebook(platform=GB)
    _lessons(n, "wall blocks the way north")
    n.apply([{"op": "forget", "id": "l1"}], 2.0)
    n.tombstones.clear()
    assert n.apply([{"op": "vote", "id": "l1", "delta": 1}], 3.0) == [
        "vote: no entry 'l1' (merged or dropped?); current ids: none"]


def test_tombstones_are_bounded_and_drop_the_oldest():
    n = Notebook(platform=GB)
    for i in range(1, 41):
        n.entries[f"l{i}"] = Entry(f"l{i}", "lesson", f"t{i}", "e", 2, 1.0, 1.0)
    n.apply([{"op": "forget", "id": f"l{i}"} for i in range(1, 41)], 2.0)
    assert TOMBSTONES == 32 and len(n.tombstones) == 32
    assert list(n.tombstones) == [f"l{i}" for i in range(9, 41)]


def _gone(*parts):
    return "you cited gone ids: " + "; ".join(parts) + ". Describe the thing itself instead of its id"


def test_add_citing_a_live_id_is_added_with_no_note():
    n = Notebook(platform=GB)
    _lessons(n, "wall blocks the way north")
    assert n.apply([{"op": "add", "kind": "lesson", "text": "gate opens late, past l1", "evidence": "e"}], 2.0) == []
    assert n.last_applied == [True] and "l2" in n.entries


def test_add_citing_a_voted_out_id_is_added_with_a_note():
    n = Notebook(platform=GB)
    _lessons(n, "wall blocks the way north")
    n.apply([{"op": "vote", "id": "l1", "delta": -1}, {"op": "vote", "id": "l1", "delta": -1}], 2.0)
    errs = n.apply([{"op": "add", "kind": "lesson", "text": "the l1 route is closed for now", "evidence": "e"}], 3.0)
    assert errs == ["add: " + _gone("l1 was voted out (it said: 'wall blocks the way north')")]
    assert n.last_applied == [True] and "l2" in n.entries


def test_edit_citing_a_never_given_out_id_is_applied_with_a_note():
    n = Notebook(platform=GB)
    _lessons(n, "wall blocks the way north")
    errs = n.apply([{"op": "edit", "id": "l1", "text": "see l9 for the rest", "evidence": "e"}], 2.0)
    assert errs == ["edit: " + _gone("l9 was never given out")]
    assert n.entries["l1"].text == "see l9 for the rest" and n.last_applied == [True]


def test_merge_whose_text_cites_a_merged_away_id_is_applied_with_a_note():
    n = Notebook(platform=GB)
    _lessons(n, "wall blocks the way north", "rapid button presses fix menus")
    errs = n.apply([{"op": "merge", "ids": ["l1", "l2"], "text": "menus and walls, unlike l2", "evidence": "e"}], 2.0)
    assert errs == ["merge: " + _gone("l2 was merged into l1")]
    assert list(n.entries) == ["l1"] and n.entries["l1"].text == "menus and walls, unlike l2"
    assert n.last_applied == [True]


def test_id_in_evidence_only_also_counts():
    n = Notebook(platform=GB)
    errs = n.apply([{"op": "add", "kind": "lesson", "text": "gate opens late", "evidence": "see l9"}], 1.0)
    assert errs == ["add: " + _gone("l9 was never given out")] and list(n.entries) == ["l1"]


def test_dropped_id_and_no_tombstone_id_give_their_own_parts():
    n = Notebook(platform=GB)
    _spaced_lessons(n, 6)
    first = _distinct(6)[0]
    n.cap_chars = len(n._full()) - 1
    assert n.enforce_cap() == ["l1"]
    errs = n.apply([{"op": "add", "kind": "lesson", "text": "gate opens late, unlike l1", "evidence": "e"}], 9.0)
    assert errs == ["add: " + _gone(f"l1 was dropped to keep the notebook short (it said: '{first}')")]
    n.apply([{"op": "forget", "id": "l2"}], 10.0)
    n.tombstones.clear()
    errs = n.apply([{"op": "add", "kind": "lesson", "text": "rain falls on the river bank, see l2", "evidence": "e"}], 11.0)
    assert errs == ["add: " + _gone("l2 is gone")]


def test_add_with_a_repeat_and_a_stale_cite_gives_both_notes_joined():
    first = "NPC at house door requires facing EAST and pressing A while adjacent"
    second = "NPC at house door requires moving AWAY then TOWARDS (RIGHT) and pressing A while adjacent facing east"
    n = Notebook(platform=GB)
    _lessons(n, first)
    n.apply([{"op": "vote", "id": "l1", "delta": -1}, {"op": "vote", "id": "l1", "delta": -1}], 2.0)
    errs = n.apply([{"op": "add", "kind": "lesson", "text": second + ", see l9", "evidence": "e"}], 3.0)
    assert errs == [
        f"add: added as l2; it repeats l1, which you voted out 1 turn ago (it said: '{first}'). "
        "Keep it only if this screen shows it holds; " + _gone("l9 was never given out")]
    assert n.last_applied == [True]


def test_stale_cite_add_counts_toward_the_two_adds_limit():
    n = Notebook(platform=GB)
    errs = n.apply([{"op": "add", "kind": "lesson", "text": "alpha beta gamma, see l9", "evidence": "e"},
                    {"op": "add", "kind": "lesson", "text": "delta epsilon zeta", "evidence": "e"},
                    {"op": "add", "kind": "lesson", "text": "eta theta iota", "evidence": "e"}], 1.0)
    assert errs == ["add: " + _gone("l9 was never given out"),
                    "add: at most 2 new entries per turn; vote, edit or merge existing ones instead"]
    assert [e.text for e in n.entries.values()] == ["alpha beta gamma, see l9", "delta epsilon zeta"]


def test_button_names_and_level_numbers_are_not_entry_ids():
    n = Notebook(platform=GB)
    assert n.apply([{"op": "add", "kind": "lesson", "text": "Press B twice", "evidence": "level 2"}], 1.0) == []
    assert n.entries["l1"].text == "Press B twice"


def test_repeat_of_a_voted_out_lesson_gets_a_reminder_but_is_still_added():
    first = "NPC at house door requires facing EAST and pressing A while adjacent"
    second = "NPC at house door requires moving AWAY then TOWARDS (RIGHT) and pressing A while adjacent facing east"
    assert _topic_similarity(first, second) >= 0.45 and not _is_duplicate(first, second)
    n = Notebook(platform=GB)
    _lessons(n, first)
    n.apply([{"op": "vote", "id": "l1", "delta": -1}, {"op": "vote", "id": "l1", "delta": -1}], 2.0)
    assert "l1" not in n.entries
    assert n.apply([{"op": "add", "kind": "lesson", "text": second, "evidence": "e"}], 3.0) == [
        f"add: added as l2; it repeats l1, which you voted out 1 turn ago (it said: '{first}'). "
        "Keep it only if this screen shows it holds"]
    assert n.last_applied == [True] and "l2" in n.entries


def test_repeat_reminder_stops_after_repeat_turns():
    first = "NPC at house door requires facing EAST and pressing A while adjacent"
    second = "NPC at house door requires moving AWAY then TOWARDS (RIGHT) and pressing A while adjacent facing east"
    n = Notebook(platform=GB)
    _lessons(n, first)
    n.apply([{"op": "vote", "id": "l1", "delta": -1}, {"op": "vote", "id": "l1", "delta": -1}], 2.0)
    for i in range(REPEAT_TURNS):
        n.apply([], 3.0 + i)
    assert n.apply([{"op": "add", "kind": "lesson", "text": second, "evidence": "e"}], 200.0) == []
    assert "l2" in n.entries


def test_forgotten_lesson_does_not_trigger_the_repeat_reminder():
    first = "NPC at house door requires facing EAST and pressing A while adjacent"
    second = "NPC at house door requires moving AWAY then TOWARDS (RIGHT) and pressing A while adjacent facing east"
    n = Notebook(platform=GB)
    _lessons(n, first)
    n.apply([{"op": "forget", "id": "l1"}], 2.0)
    assert n.apply([{"op": "add", "kind": "lesson", "text": second, "evidence": "e"}], 3.0) == []
    assert n.last_applied == [True]


def test_halve_votes_acts_at_most_once_per_halve_every_turns():
    n = Notebook(platform=GB)
    _spaced_lessons(n, 8)
    for e in n.entries.values():
        e.votes = 10
    assert n.halve_votes() is True
    halved = [e.votes for e in n.entries.values()]
    assert halved == [5, 5, 5, 10, 10, 10, 10, 10]
    assert n.halve_votes() is False
    for _ in range(HALVE_EVERY - 1):
        n.apply([], 9.0)
    assert n.halve_votes() is False
    assert [e.votes for e in n.entries.values()] == halved
    n.apply([], 9.0)
    assert n.halve_votes() is True
    assert [e.votes for e in n.entries.values()] == [2, 2, 2, 10, 10, 10, 10, 10]


def test_save_round_trips_turns_halving_and_tombstones(tmp_path):
    n = Notebook(platform=GB)
    _lessons(n, "wall blocks the way north", "rapid button presses fix menus")
    n.apply([{"op": "forget", "id": "l1"}], 2.0)
    n.halve_votes()
    p = tmp_path / "nb.json"
    n.save(p)
    m = Notebook.load(p, GB)
    assert (m.turns, m._last_halve, m.tombstones) == (n.turns, n._last_halve, n.tombstones)
    assert (m.turns, m._last_halve) == (2, 2)
    assert m.tombstones["l1"] == Tombstone("l1", "lesson", "wall blocks the way north", "forgotten", None, 2)


def test_file_saved_before_these_fields_loads_with_defaults(tmp_path):
    n = Notebook(platform=GB)
    _lessons(n, "wall blocks the way north")
    p = tmp_path / "nb.json"
    n.save(p)
    d = json.loads(p.read_text())
    for k in ("turns", "last_halve", "tombstones"):
        del d[k]
    p.write_text(json.dumps(d))
    m = Notebook.load(p, GB)
    assert (m.turns, m._last_halve, m.tombstones) == (0, None, {})


def test_add_strips_a_copied_render_prefix_and_says_so():
    n = Notebook(platform=GB)
    errs = n.apply([{"op": "add", "kind": "lesson", "text": "p6 [2] White room continues", "evidence": "e"}], 1.0)
    assert n.entries["l1"].text == "White room continues"
    assert len(errs) == 1 and "removed 'p6 [2]'" in errs[0]


def test_add_that_is_only_a_render_prefix_is_refused():
    n = Notebook(platform=GB)
    errs = n.apply([{"op": "add", "kind": "lesson", "text": "p6 [2] ", "evidence": "e"}], 1.0)
    assert len(errs) == 1 and "only an id" in errs[0] and n.entries == {}


def test_add_that_is_a_bare_identifier_is_refused():
    n = Notebook(platform=GB)
    errs = n.apply([{"op": "add", "kind": "belief", "text": "p2_cabinet_x_minus_1_y_plus_0", "evidence": "e"}], 1.0)
    assert len(errs) == 1 and "single word or bare name" in errs[0] and n.entries == {}


@pytest.mark.parametrize("text, evidence", [
    ("Maybe SELECT works?", "e"),
    ("SELECT opens the menu", "worked once before?"),
    ("Wait — the notebook says DOWN scrolls", "e"),
    ("Let me re-read the menu", "e"),
    ("Maybe I should press B", "e"),
])
def test_add_that_thinks_aloud_is_refused(text, evidence):
    n = Notebook(platform=GB)
    errs = n.apply([{"op": "add", "kind": "lesson", "text": text, "evidence": evidence}], 1.0)
    assert len(errs) == 1 and "reads as thinking aloud" in errs[0] and n.entries == {}


@pytest.mark.parametrize("text", [
    "Wait — the notebook says DOWN scrolls",
    "Wait, DOWN did nothing",
    "DOWN scrolls. Wait... no",
    "re-read — wait, LEFT moves",
    "Wait: LEFT moves",
])
def test_sentence_starting_with_wait_as_a_thought_is_refused(text):
    n = Notebook(platform=GB)
    errs = n.apply([{"op": "add", "kind": "lesson", "text": text, "evidence": "e"}], 1.0)
    assert len(errs) == 1 and "reads as thinking aloud ('wait')" in errs[0] and n.entries == {}


@pytest.mark.parametrize("text", [
    "Dialogue says 'Are you ready?' after A",
    "Sequential presses: A then wait, then SELECT",
    "Wait 30 frames, then press A",
    "Wait for the text to finish, then press A",
    "Hold A, wait 30 frames, then press B",
    "DOWN didn't move the cursor",
    "Wait, then press A",
    "Press A. Wait.",
    "Press A. Wait",
])
def test_add_that_states_a_fact_is_accepted(text):
    n = Notebook(platform=GB)
    assert n.apply([{"op": "add", "kind": "lesson", "text": text, "evidence": "e"}], 1.0) == []
    assert n.entries["l1"].text == text


def test_edit_strips_a_copied_render_prefix_and_says_so():
    n = Notebook(platform=GB)
    _lessons(n, "wall blocks the way north")
    errs = n.apply([{"op": "edit", "id": "l1", "text": "l1 [2] wall blocks north", "evidence": "e"}], 2.0)
    assert n.entries["l1"].text == "wall blocks north"
    assert len(errs) == 1 and "removed 'l1 [2]'" in errs[0]


def test_edit_that_thinks_aloud_is_refused_and_changes_nothing():
    n = Notebook(platform=GB)
    _lessons(n, "wall blocks the way north")
    before = _state(n)
    errs = n.apply([{"op": "edit", "id": "l1", "text": "Wait, is the wall real?", "evidence": "e"}], 2.0)
    assert len(errs) == 1 and errs[0].startswith("edit: text reads as thinking aloud")
    assert _state(n) == before


def test_merge_that_thinks_aloud_is_refused_and_keeps_both_entries():
    n = Notebook(platform=GB)
    _lessons(n, "wall blocks the way north", "rapid button presses fix menus")
    before = _state(n)
    errs = n.apply([{"op": "merge", "ids": ["l1", "l2"], "text": "Let me think about walls", "evidence": "e"}], 3.0)
    assert len(errs) == 1 and errs[0].startswith("merge: text reads as thinking aloud")
    assert _state(n) == before


def test_press_accepts_repeat_and_rejects_bad_repeat():
    assert _press({"buttons": ["LEFT"], "hold": 8, "repeat": 8}, GB) == Press(frozenset({"LEFT"}), 8, 0, 8)
    assert _press({"buttons": ["LEFT"]}, GB).repeat == 1
    for bad in [True, "8", 0, 17, 2.0]:
        with pytest.raises(ValueError):
            _press({"buttons": ["LEFT"], "repeat": bad}, GB)
    with pytest.raises(ValueError, match="repeat needs buttons"):
        _press({"wait": 30, "repeat": 2}, GB)


def test_routine_repeat_round_trips_and_defaults_to_one(tmp_path):
    n = Notebook(platform=GB)
    n.apply([{"op": "routine", "name": "walk", "presses": [{"buttons": ["LEFT"], "hold": 8, "repeat": 8},
                                                           {"buttons": ["A"], "hold": 1}]}], 1.0)
    p = tmp_path / "nb.json"; n.save(p)
    saved = json.loads(p.read_text())["routines"]["walk"]
    assert saved == [{"buttons": ["LEFT"], "hold": 8, "wait": 0, "repeat": 8},
                     {"buttons": ["A"], "hold": 1, "wait": 0}]
    assert Notebook.load(p, GB).routines == n.routines

    d = json.loads(p.read_text()); d["routines"]["walk"] = [{"buttons": ["A"], "hold": 1, "wait": 0}]
    p.write_text(json.dumps(d))
    assert Notebook.load(p, GB).routines == {"walk": [Press(frozenset({"A"}), 1, 0)]}


def test_routine_text_shows_repeat():
    n = Notebook(platform=GB)
    n.apply([{"op": "routine", "name": "walk", "presses": [{"buttons": ["LEFT"], "hold": 8, "repeat": 8}]}], 1.0)
    assert "walk: LEFT hold 8 wait 0 x8" in n._full()


def test_notebook_without_platform_refuses_console_ops_and_keeps_the_rest():
    n = Notebook()
    errs = n.apply([{"op": "routine", "name": "r", "presses": [{"buttons": ["A"]}]},
                    {"op": "name", "name": "hp", "address": "C000"},
                    {"op": "fast", "question": "q {hp}", "options": {"UP": "{hp}", "DOWN": "x"}}], 1.0)
    assert len(errs) == 3 and all("no emulator platform" in e for e in errs)
    assert n.apply([{"op": "add", "kind": "belief", "text": "pressing things changes the picture", "evidence": "e"},
                    {"op": "goal", "text": "explore"}], 2.0) == []
    assert n.goal == "explore" and len(n.entries) == 1


def test_parse_address_follows_the_platform_width_and_map():
    assert parse_address("FF0010", WIDE) == 0xFF0010
    assert parse_address("0xFFFFFF", WIDE) == 0xFFFFFF
    with pytest.raises(ValueError, match="FF0000-FFFFFF"):
        parse_address("C000", WIDE)
    with pytest.raises(ValueError, match="6 hex digits"):
        parse_address("1234567", WIDE)


def test_parse_address_refuses_a_platform_without_memory_map():
    with pytest.raises(ValueError, match="not available"):
        parse_address("C000", Platform(("A",), 60.0, 160, 144))


def test_press_hold_limits_come_from_the_platform():
    n = Notebook(platform=WIDE)
    assert n.apply([{"op": "routine", "name": "r", "presses": [{"buttons": ["A"]}]}], 1.0) == []
    assert n.routines["r"] == [Press(frozenset({"A"}), WIDE.tap, 0)] and WIDE.tap == 7
    errs = n.apply([{"op": "routine", "name": "long", "presses": [{"buttons": ["A"], "hold": 51}]}], 1.0)
    assert len(errs) == 1 and "hold must be 1-50" in errs[0]


def test_fast_question_options_must_be_buttons_of_the_platform():
    n = Notebook(platform=WIDE)
    n.apply([{"op": "name", "name": "x", "address": "FF0000"}], 1.0)
    errs = n.apply([{"op": "fast", "question": "q {x}", "options": {"SELECT": "x is {x}", "A": "x is {x}"}}], 1.0)
    assert len(errs) == 1 and "bad option 'SELECT'" in errs[0] and n.fast is None
    assert n.apply([{"op": "fast", "question": "q {x}", "options": {"MODE": "x is {x}", "A": "x is {x}+1"}}], 1.0) == []
    assert n.fast is not None and set(n.fast.options) == {"MODE", "A"}


def test_word_dedupe_treats_the_platform_buttons_as_words():
    # Jaccard 0.75 with only the button letters C and Z different: a new fact on WIDE, a repeat where C and Z are no buttons
    a, b = "Press C to open the door now", "Press Z to open the door now"
    assert not _is_duplicate(a, b, WIDE.buttons)
    assert _is_duplicate(a, b, ())
