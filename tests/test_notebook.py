import pytest

from pimlo.buttons import Press
from pimlo.fast_brain import FastQuestion
from pimlo.notebook import Notebook, _press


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
        {"op": "fast", "question": "hp {hp}?", "options": {"UP": "{hp+1}"}},
        {"op": "goal", "text": "explore"},
    ], 1.0)
    assert errs == [] and n.named == {"hp": 0xC000} and n.goal == "explore"
    assert n.routines["r"] == [Press(frozenset({"A"}), 2, 3)]
    assert n.fast == FastQuestion("hp {hp}?", {"UP": "{hp+1}"})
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
             {"op": "fast", "question": "q {hp}", "options": {"UP": "{hp}"}}, {"op": "goal", "text": "g"}], 1.0)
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
