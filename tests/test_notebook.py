import pytest

from pimlo.buttons import Press
from pimlo.fast_brain import FastQuestion
from pimlo.notebook import Notebook, _press

EMPTY = "each option must describe the game state in which that button is right; empty options give the fast helper nothing to choose between"
TWO = "a fast question needs at least 2 options to choose between"
NO_SLOT = "a fast question must read at least one named byte, like {x}; name a byte first with a name op, then use {its_name} in the options"


def test_press_defaults_hold_and_wait():
    assert _press({"buttons": ["A"]}) == Press(frozenset({"A"}), 8, 0)
    assert _press({"buttons": ["A"], "hold": 8}).wait == 0
    assert _press({"buttons": ["A"], "wait": 4}).hold == 8
    with pytest.raises(ValueError):
        _press({"buttons": ["A"], "wait": "x"})


def test_add_vote_delete():
    n = Notebook(); n.apply([{"op": "add", "kind": "belief", "text": "byte 0xC000 moves with RIGHT", "evidence": "look 3"}], 1.0)
    (bid,) = n.entries; assert n.entries[bid].votes == 2
    n.apply([{"op": "vote", "id": bid, "delta": -1}, {"op": "vote", "id": bid, "delta": -1}], 2.0)
    assert bid not in n.entries


def test_rejects_bad_ops_with_reasons():
    errs = Notebook().apply([{"op": "vote", "id": "nope", "delta": 1}, {"op": "name", "name": "x", "address": "0x0100"},
                             {"op": "fast", "question": "q", "options": {"UP": "{hp}"}}, {"op": "teleport"}], 1.0)
    assert len(errs) == 4 and all(isinstance(e, str) and e for e in errs)


def test_rejects_malformed_fields_without_raising():
    errs = Notebook().apply([
        "junk", {"op": "add", "kind": "nope", "text": "t", "evidence": "e"},
        {"op": "add", "kind": "belief", "text": 5, "evidence": "e"},
        {"op": "vote", "id": "b1", "delta": 5}, {"op": "name", "name": "x", "address": "zz"},
        {"op": "routine", "name": "r", "presses": [{"buttons": ["X"], "hold": 1, "wait": 0}]},
        {"op": "routine", "name": "r", "presses": [{"buttons": ["A"], "hold": 1, "wait": 0}] * 13},
        {"op": "routine", "name": "r", "presses": [{"buttons": ["A"], "hold": "x", "wait": 0}]},
    ], 1.0)
    assert len(errs) == 8


def test_good_ops():
    n = Notebook()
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
    n = Notebook(cap_chars=300)
    for i in range(20): n.apply([{"op": "add", "kind": "lesson", "text": f"lesson {i} " * 3, "evidence": "e"}], float(i))
    n.apply([{"op": "vote", "id": "l20", "delta": 1}], 30.0)
    dropped = n.enforce_cap(); assert "l20" in n.entries and dropped and len(n.render()) <= 300


def test_save_is_atomic(tmp_path, monkeypatch):
    n = Notebook(); n.apply([{"op": "goal", "text": "explore"}], 1.0); p = tmp_path / "nb.json"; n.save(p)
    monkeypatch.setattr("os.replace", lambda *a: (_ for _ in ()).throw(OSError("killed")))
    n.apply([{"op": "goal", "text": "changed"}], 2.0)
    with pytest.raises(OSError): n.save(p)
    assert Notebook.load(p).goal == "explore"


def test_round_trip(tmp_path):
    n = Notebook()
    n.apply([{"op": "add", "kind": "place", "text": "t", "evidence": "e"},
             {"op": "name", "name": "hp", "address": "0xC000"},
             {"op": "routine", "name": "r", "presses": [{"buttons": ["A", "B"], "hold": 2, "wait": 3}]},
             {"op": "fast", "question": "q {hp}", "options": {"UP": "{hp}", "DOWN": "x"}}, {"op": "goal", "text": "g"}], 1.0)
    p = tmp_path / "nb.json"; n.save(p); m = Notebook.load(p)
    assert (m.entries, m.routines, m.named, m.fast, m.goal) == (n.entries, n.routines, n.named, n.fast, n.goal)
    m.apply([{"op": "add", "kind": "place", "text": "t2", "evidence": "e"}], 2.0)
    assert set(m.entries) == {"p1", "p2"}


JUNK = [5, None, {}, [], ["b1"], {"a": 1}, 1.5, True]
GOOD = {
    "add": {"kind": "belief", "text": "t", "evidence": "e"}, "vote": {"id": "b1", "delta": 1},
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
    n = Notebook(); n.apply([{"op": "add", "kind": "belief", "text": "t", "evidence": "e"}], 1.0)
    before = _snapshot(n)
    assert len(n.apply([bad], 2.0)) == 1 and _snapshot(n) == before


def test_routines_bounded_to_eight_oldest_dropped():
    n = Notebook()
    for i in range(9):
        assert n.apply([{"op": "routine", "name": f"r{i}", "presses": [{"buttons": ["A"]}]}], float(i)) == []
    assert list(n.routines) == [f"r{i}" for i in range(1, 9)]


def test_replacing_routine_keeps_its_slot():
    n = Notebook()
    n.apply([{"op": "routine", "name": f"r{i}", "presses": [{"buttons": ["A"]}]} for i in range(8)], 1.0)
    n.apply([{"op": "routine", "name": "r0", "presses": [{"buttons": ["B"]}]}], 2.0)
    assert list(n.routines) == [f"r{i}" for i in range(8)]
    assert n.routines["r0"] == [Press(frozenset({"B"}), 8, 0)]


def test_named_bounded_to_24_oldest_dropped():
    n = Notebook()
    for i in range(25):
        assert n.apply([{"op": "name", "name": f"n{i}", "address": 0xC000 + i}], 1.0) == []
    assert len(n.named) == 24 and "n0" not in n.named and "n24" in n.named


def test_goal_truncated_to_200():
    n = Notebook()
    n.apply([{"op": "goal", "text": "g" * 300}], 1.0)
    assert n.goal == "g" * 200


def test_enforce_cap_keeps_lessons_when_routines_are_full():
    n = Notebook()
    for i in range(40):
        n.apply([{"op": "routine", "name": f"r{i}", "presses": [{"buttons": ["A", "B"], "hold": 8, "wait": 0}] * 12}], 1.0)
    for i in range(5):
        n.apply([{"op": "add", "kind": "lesson", "text": f"lesson {i}", "evidence": "e"}], 1.0)
    assert n.enforce_cap() == []
    assert sum(e.kind == "lesson" for e in n.entries.values()) == 5


def test_enforce_cap_never_deletes_entries_for_non_entry_overflow():
    n = Notebook(cap_chars=100)
    n.apply([{"op": "goal", "text": "x" * 200}, {"op": "add", "kind": "lesson", "text": "keep me", "evidence": "e"}], 1.0)
    assert n.enforce_cap() == [] and len(n.entries) == 1
    empty = Notebook(cap_chars=10)
    empty.apply([{"op": "goal", "text": "x" * 50}], 1.0)
    assert empty.enforce_cap() == []  # no entries and still over the cap: stops at once


def test_rejects_unusable_fast_questions_and_keeps_the_old_one():
    n = Notebook()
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
    n = Notebook()
    errs = n.apply([{"op": "name", "name": "x", "address": "0xC000"},
                    {"op": "fast", "question": "Which button moves x toward 40?",
                     "options": {"RIGHT": "x is {x}, which is below 40", "LEFT": "x is {x}, which is above 40"}}], 1.0)
    assert errs == []
    assert n.fast == FastQuestion("Which button moves x toward 40?",
                                  {"RIGHT": "x is {x}, which is below 40", "LEFT": "x is {x}, which is above 40"})
    assert n.apply([{"op": "fast", "question": "x is {x+1}. Which?", "options": {"UP": "up", "DOWN": "down"}}], 2.0) == []
