import itertools
import json
import os

from pimlo.overlay import EventFollower


def _ev(path, *events, mode="a"):
    with open(path, mode) as f:
        for e in events:
            f.write(json.dumps(e) + "\n")


_PROG_WRITES = itertools.count(1)


def _progress(run_dir, doc):
    path = run_dir / "progress.json"
    path.write_text(doc if isinstance(doc, str) else json.dumps(doc))
    stamp = next(_PROG_WRITES) * 10**9  # a distinct mtime on every write, even same-length ones
    os.utime(path, ns=(stamp, stamp))


def _doc(updated=1000.0, wall_s=50.0, looks=3, presses=7, milestones=None, display=None):
    return {
        "version": 1, "updated": updated,
        "totals": {"wall_s": wall_s, "looks": looks, "presses": presses},
        "display": display if display is not None else [],
        "milestones": milestones if milestones is not None else [],
    }


def _ms(id_, label, t=None, wall_s=None):
    reached = None if t is None else {"t": t, "wall_s": wall_s, "emulated_s": 0.0, "looks": 1, "presses": 1}
    return {"id": id_, "label": label, "kind": "story", "reached": reached}


def test_look_fields_and_look_failed_cleared_by_next_look(tmp_path):
    ev = tmp_path / "events.jsonl"
    _ev(ev, {"t": 10.0, "kind": "look", "thought": "t", "buttons": ["A", 2], "expect": "a door",
             "notebook_ops": ["add", None, "bump"], "problems": ["p1", "p2"]},
        {"t": 11.0, "kind": "look_failed", "error": "timeout"})
    f = EventFollower(tmp_path)
    s = f.poll(now=12.0)
    assert s.looks == 1 and s.look_t == 10.0
    assert s.expect == "a door"
    assert s.buttons == ["A", "2"]
    assert s.notebook_ops == ["add", "bump"]
    assert s.problems == 2
    assert s.look_error == "timeout"
    _ev(ev, {"t": 20.0, "kind": "look", "thought": "t2"})
    s = f.poll(now=21.0)
    assert s.look_error is None and s.looks == 2 and s.look_t == 20.0


def test_escalate_reason_operator_stuck_and_cleared(tmp_path):
    def reason(name, *events):
        d = tmp_path / name
        d.mkdir()
        _ev(d / "events.jsonl", *events)
        return EventFollower(d).poll(now=5.0).escalate_reason

    assert reason("op", {"t": 1.0, "kind": "escalate", "reason": "operator"},
                  {"t": 1.0, "kind": "look_start", "model": "m", "escalated": True}) == "operator"
    assert reason("stuck", {"t": 1.0, "kind": "escalate"},
                  {"t": 1.0, "kind": "look_start", "model": "m", "escalated": True}) == "stuck"
    assert reason("calm", {"t": 1.0, "kind": "look_start", "model": "m", "escalated": False}) is None


def test_stuck_since_shows_for_sixty_seconds(tmp_path):
    _ev(tmp_path / "events.jsonl", {"t": 100.0, "kind": "stuck"})
    f = EventFollower(tmp_path)
    assert f.poll(now=150.0).stuck_since == 100.0
    assert f.poll(now=161.0).stuck_since is None


def test_chat_active_for_ninety_seconds_after_operator(tmp_path):
    ev = tmp_path / "events.jsonl"
    _ev(ev, {"t": 100.0, "kind": "operator", "text": "go up"})
    f = EventFollower(tmp_path)
    s = f.poll(now=110.0)
    assert s.chat_active is True and s.chat_reply is None and s.reply_t is None


def test_chat_ignores_reply_older_than_latest_operator(tmp_path):
    _ev(tmp_path / "events.jsonl", {"t": 95.0, "kind": "reply", "text": "old"},
        {"t": 100.0, "kind": "operator", "text": "go"})
    s = EventFollower(tmp_path).poll(now=110.0)
    assert s.chat_reply is None and s.reply_t is None and s.chat_active is True


def test_chat_reply_and_expiry_after_reply(tmp_path):
    ev = tmp_path / "events.jsonl"
    _ev(ev, {"t": 100.0, "kind": "operator", "text": "go"}, {"t": 120.0, "kind": "reply", "text": "on it"})
    f = EventFollower(tmp_path)
    s = f.poll(now=121.0)
    assert s.chat_reply == "on it" and s.reply_t == 120.0 and s.chat_active is True
    assert f.poll(now=209.0).chat_active is True
    assert f.poll(now=211.0).chat_active is False


def test_progress_missing_or_bad_or_wrong_version_is_none(tmp_path):
    f = EventFollower(tmp_path)
    assert f.poll(now=1000.0).progress is None
    _progress(tmp_path, "{not json")
    assert f.poll(now=1002.5).progress is None
    _progress(tmp_path, {**_doc(), "version": 2})
    assert f.poll(now=1005.0).progress is None


def test_progress_fresh_and_stale_clock(tmp_path):
    _progress(tmp_path, _doc(
        updated=1000.0, wall_s=50.0, looks=3, presses=7,
        display=[{"key": "location", "label": "Location", "value": "Town (5, 6)"},
                 {"key": "badges", "label": "Badges", "value": "2"}],
        milestones=[_ms("m1", "Early", t=1100.0, wall_s=10.0), _ms("m2", "Later", t=1200.0, wall_s=20.0),
                    _ms("m3", "Not yet")]))
    f = EventFollower(tmp_path)
    p = f.poll(now=1010.0).progress
    assert p.clock_s == 60 and p.as_of is None
    assert p.splits == [("Later", 20.0, 1200.0), ("Early", 10.0, 1100.0)]
    assert p.display == [("Location", "Town (5, 6)"), ("Badges", "2")]
    assert p.looks == 3 and p.presses == 7
    p = f.poll(now=1031.0).progress
    assert p.clock_s == 50 and p.as_of == 1000.0


def test_progress_is_reread_at_most_every_two_seconds(tmp_path):
    f = EventFollower(tmp_path)
    _progress(tmp_path, _doc(looks=1))
    assert f.poll(now=1000.0).progress.looks == 1
    _progress(tmp_path, _doc(looks=2))
    assert f.poll(now=1001.0).progress.looks == 1
    assert f.poll(now=1002.5).progress.looks == 2


def test_milestone_moment_for_new_ids_only(tmp_path):
    f = EventFollower(tmp_path)
    _progress(tmp_path, _doc(milestones=[_ms("m1", "First", t=100.0, wall_s=1.0)]))
    assert f.poll(now=1000.0).milestone is None  # first doc fills the set silently
    _progress(tmp_path, _doc(milestones=[_ms("m1", "First", t=100.0, wall_s=1.0),
                                         _ms("m2", "Second", t=150.0, wall_s=42.0)]))
    assert f.poll(now=1003.0).milestone == ("Second", 42.0, 1003.0)
    assert f.poll(now=1012.0).milestone is None  # 9 s later
    (tmp_path / "progress.json").unlink()
    assert f.poll(now=1020.0).progress is None
    _progress(tmp_path, _doc(milestones=[_ms("m1", "First", t=100.0, wall_s=1.0),
                                         _ms("m2", "Second", t=150.0, wall_s=42.0)]))
    s = f.poll(now=1030.0)
    assert s.progress is not None and s.milestone is None  # same ids back: no flash


def test_progress_with_garbage_fields_never_raises(tmp_path):
    f = EventFollower(tmp_path)
    _progress(tmp_path, {"version": 1, "updated": 1000.0, "totals": "x", "milestones": 5, "display": "y"})
    assert f.poll(now=1000.0).progress is None
    _progress(tmp_path, {"version": 1, "updated": 1000.0, "totals": {"wall_s": 5.0},
                         "milestones": 5, "display": "y"})
    p = f.poll(now=1002.5).progress
    assert p is not None and p.splits == [] and p.display == []


def test_unknown_kinds_do_not_change_state(tmp_path):
    base = [
        {"t": 1.0, "kind": "start"},
        {"t": 2.0, "kind": "look_start", "model": "m", "escalated": False},
        {"t": 3.0, "kind": "look", "buttons": ["A"], "thought": "x", "problems": [], "expect": "y",
         "notebook_ops": ["a"]},
        {"t": 4.0, "kind": "stuck"},
    ]
    noisy = [base[0], {"t": 1.5, "kind": "prompt_edit", "name": "x"}, base[1],
             {"t": 2.5, "kind": "prompt_edit", "name": "y"}, base[2], base[3]]
    clean_dir, noisy_dir = tmp_path / "clean", tmp_path / "noisy"
    clean_dir.mkdir()
    noisy_dir.mkdir()
    _ev(clean_dir / "events.jsonl", *base)
    _ev(noisy_dir / "events.jsonl", *noisy)
    assert EventFollower(clean_dir).poll(now=10.0) == EventFollower(noisy_dir).poll(now=10.0)
