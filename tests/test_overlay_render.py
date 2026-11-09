import itertools
import json
import os
import time

import numpy as np
import pytest

from pimlo import overlay as ov
from pimlo.overlay import EventFollower, OverlayState, ProgressView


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


# -- render_layer (Unit D) ---------------------------------------------------------------------

NOW = 10_000.0
_LOREM = "lorem ipsum dolor sit amet "


def _long(n):
    return (_LOREM * (n // len(_LOREM) + 1))[:n]


def _full(now=NOW):
    return OverlayState(
        slow_model="ternary-bonsai-2-9b", goal=_long(2000), thought=_long(2000), last_latency_s=7.1,
        expect=_long(2000), buttons=[f"B{i}" for i in range(30)],
        notebook_ops=[f"add belief {i} about the fence" for i in range(10)], problems=3,
        look_t=now - 60, uptime_s=32684.0, decisions=12838, looks=1284, run_name="run-7",
        progress=ProgressView(
            clock_s=32684, as_of=None,
            splits=[(f"Reached a new area {i}", 3600.0 * i, now - 60 * i) for i in range(1, 6)],
            display=[(f"Label {i}", _long(60)) for i in range(20)], looks=1284, presses=12838),
    )


def _states(now=NOW):
    goal = "Find the way out"
    return {
        "empty": OverlayState(),
        "full": _full(now),
        "stuck": OverlayState(goal=goal, thought="Pressing A again.", stuck_since=now - 5, stuck_recent=3,
                              look_t=now - 30),
        "chat": OverlayState(goal=goal, thought="Heading left.", chat_active=True,
                             operator_msg="Go up the stairs and talk to the old man", operator_t=now - 120,
                             chat_reply="On it. Going up the stairs now.", reply_t=now, look_t=now - 60),
        "milestone": OverlayState(goal=goal, milestone=("Reached somewhere", 3600.0, now)),
        "look_error": OverlayState(goal=goal, thought="Heading left.", look_error="timeout after 60 s"),
        "escalated": OverlayState(goal=goal, thought="Heading left.", escalated=True, escalate_reason="stuck",
                                  thinking_since=now - 23, slow_model="ternary-bonsai-2-27b",
                                  last_latency_s=12.0, look_t=now - 60),
    }


def _is(region, hex_):
    return bool((region == np.array(ov._rgb(hex_), np.uint8)).all())


def _px(img, y, x):
    return tuple(int(v) for v in img[y, x])


@pytest.mark.parametrize("name", list(_states()))
def test_render_layer_shape_and_render_panels_match(name):
    s = _states()[name]
    layer = ov.render_layer(s, NOW)
    assert layer.img.shape == (1080, 1920, 3) and layer.img.dtype == np.uint8
    assert np.array_equal(ov.render_panels(s, NOW), layer.img)


@pytest.mark.parametrize("name", list(_states()))
def test_game_area_is_never_covered(name):
    img = ov.render_layer(_states()[name], NOW).img
    assert _is(img[36:1044, 32:1152], ov.SURFACE)


@pytest.mark.parametrize("name", list(_states()))
def test_margins_outside_bezel_and_panel_are_background(name):
    img = ov.render_layer(_states()[name], NOW).img
    assert _is(img[:, 1160:1192], ov.BG)
    assert _is(img[:, 1896:], ov.BG)
    assert _is(img[:28], ov.BG)
    assert _is(img[1052:], ov.BG)


@pytest.mark.parametrize("name", list(_states()))
def test_text_stays_inside_panel_padding_and_mind_stops_at_mind_y1(name):
    # rows 29..40 and 1040..1050 are the panel's rounded corners (BG outside the radius), so the
    # padding checks start 12 px inside the top and stop 12 px above the bottom
    img = ov.render_layer(_states()[name], NOW).img
    assert _is(img[41:1039, 1196:1222], ov.SURFACE)
    assert _is(img[41:1039, 1866:1891], ov.SURFACE)
    assert _is(img[ov.MIND_Y1 + 1:791, ov.CX0:ov.CX1], ov.SURFACE)


def test_missing_progress_shows_uptime_and_differs_from_progress_view():
    base = dict(goal="Find the way out", looks=12, decisions=34, run_name="run-7", uptime_s=2940.0)
    no_p = ov.render_layer(OverlayState(**base), NOW).img
    with_p = ov.render_layer(OverlayState(**base, progress=ProgressView(
        clock_s=2940, as_of=None, splits=[], display=[], looks=12, presses=34)), NOW).img
    region = (slice(ov.PROG_Y0, 1020), slice(ov.CX0, ov.CX1))
    assert not np.array_equal(no_p[region], with_p[region])


def test_milestone_banner_and_bezel_are_teal():
    layer = ov.render_layer(_states()["milestone"], NOW)
    img = layer.img
    band = img[64:148, 1230:1860]
    assert np.all(band == np.array(ov._rgb(ov.TEAL), np.uint8), axis=-1).mean() > 0.5
    assert _px(img, 540, 24) == ov._rgb(ov.TEAL)
    assert layer.banner == (1224, 60, 1864, 152)
    assert layer.banner_t0 == NOW and layer.bezel_run_t0 == NOW


def test_bezel_is_amber_when_stuck_and_line_when_calm():
    stuck = ov.render_layer(_states()["stuck"], NOW).img
    calm = ov.render_layer(OverlayState(), NOW).img
    assert _px(stuck, 540, 24) == ov._rgb(ov.AMBER)
    assert _px(calm, 540, 24) == ov._rgb(ov.LINE)


def test_keys_boxes_and_lit_copies_for_a_fresh_look():
    layer = ov.render_layer(OverlayState(buttons=["UP", "A"], look_t=NOW), NOW)
    assert len(layer.keys) == 2 and len(layer.keys_lit) == 2
    for (x0, y0, x1, y1), lit in zip(layer.keys, layer.keys_lit):
        assert lit.shape == (y1 - y0, x1 - x0, 3)
    assert layer.keys_t0 == NOW
    old = ov.render_layer(OverlayState(buttons=["UP", "A"], look_t=NOW - 10), NOW)
    assert old.keys_t0 is None


def test_reveal_lines_for_a_fresh_thought():
    layer = ov.render_layer(OverlayState(thought="hello world", look_t=NOW), NOW)
    assert layer.reveal_lines
    for x0, y0, x1, y1 in layer.reveal_lines:
        assert ov.CX0 <= x0 and x1 <= ov.CX1 + 2 and ov.MIND_Y0 <= y0 and y1 <= ov.MIND_Y1
    assert layer.reveal_t0 == NOW


def test_sweep_only_while_a_slow_look_is_in_flight():
    slow = ov.render_layer(_states()["escalated"], NOW)
    normal = ov.render_layer(OverlayState(thought="x"), NOW)
    assert slow.sweep is not None
    assert normal.sweep is None


def test_status_pill_colour_follows_state():
    region = (slice(62, 106), slice(1600, 1864))
    err = ov.render_layer(OverlayState(look_error="boom"), NOW).img[region]
    ok = ov.render_layer(OverlayState(), NOW).img[region]
    assert np.all(err == np.array(ov._rgb(ov.RED), np.uint8), axis=-1).any()
    assert np.all(ok == np.array(ov._rgb(ov.TEAL), np.uint8), axis=-1).any()


def test_clock_ordinal_and_ago_helpers():
    assert ov._clock(32684) == "9:04:44"
    assert ov._clock(2940) == "49:00"
    assert ov._clock(-5) == "0:00"
    assert ov._ordinal(2) == "2nd"
    assert ov._ordinal(12) == "12th"
    assert ov._ordinal(21) == "21st"
    assert ov._ago(30) == "just now"
    assert ov._ago(600) == "10 min ago"
    assert ov._ago(7200) == "2 h ago"


def test_full_state_renders_under_120_ms():
    s = _full()
    ov.render_layer(s, NOW)  # warm-up: font, icon and mark caches
    t0 = time.perf_counter()
    ov.render_layer(s, NOW)
    assert time.perf_counter() - t0 < 0.120
