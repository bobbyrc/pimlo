import itertools
import json
import os
import time

import numpy as np
import pytest
from PIL import Image, ImageDraw

from pimlo import overlay as ov
from pimlo.overlay import EventFollower, OverlayState, ProgressView, Toast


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


def _doc(updated=1000.0, wall_s=50.0, turns=3, presses=7, milestones=None, display=None):
    return {
        "version": 2, "updated": updated,
        "totals": {"wall_s": wall_s, "turns": turns, "presses": presses},
        "display": display if display is not None else [],
        "milestones": milestones if milestones is not None else [],
    }


def _ms(id_, label, t=None, wall_s=None):
    reached = None if t is None else {"t": t, "wall_s": wall_s, "emulated_s": 0.0, "turns": 1, "presses": 1}
    return {"id": id_, "label": label, "kind": "story", "reached": reached}


def test_turn_fields_and_turn_failed_cleared_by_next_turn(tmp_path):
    ev = tmp_path / "events.jsonl"
    _ev(ev, {"t": 10.0, "kind": "turn", "thought": "t", "buttons": ["A", 2], "expect": "a door",
             "notebook_ops": ["add", None, "bump"], "problems": ["p1", "p2"]},
        {"t": 11.0, "kind": "turn_failed", "error": "timeout"})
    f = EventFollower(tmp_path)
    s = f.poll(now=12.0)
    assert s.turns == 1 and s.turn_t == 10.0
    assert s.expect == "a door"
    assert s.buttons == ["A", "2"]
    assert s.notebook_ops == ["add", "bump"]
    assert s.problems == 2
    assert s.turn_error == "timeout"
    _ev(ev, {"t": 20.0, "kind": "turn", "thought": "t2"})
    s = f.poll(now=21.0)
    assert s.turn_error is None and s.turns == 2 and s.turn_t == 20.0


def test_escalate_reason_operator_stuck_and_cleared(tmp_path):
    def reason(name, *events):
        d = tmp_path / name
        d.mkdir()
        _ev(d / "events.jsonl", *events)
        return EventFollower(d).poll(now=5.0).escalate_reason

    assert reason("op", {"t": 1.0, "kind": "escalate", "reason": "operator"},
                  {"t": 1.0, "kind": "turn_start", "model": "m", "escalated": True}) == "operator"
    assert reason("stuck", {"t": 1.0, "kind": "escalate"},
                  {"t": 1.0, "kind": "turn_start", "model": "m", "escalated": True}) == "stuck"
    assert reason("calm", {"t": 1.0, "kind": "turn_start", "model": "m", "escalated": False}) is None


def test_stuck_since_shows_for_sixty_seconds(tmp_path):
    _ev(tmp_path / "events.jsonl", {"t": 100.0, "kind": "stuck"})
    f = EventFollower(tmp_path)
    assert f.poll(now=150.0).stuck_since == 100.0
    assert f.poll(now=161.0).stuck_since is None


def test_toast_shows_thirty_seconds_after_operator_message(tmp_path):
    _ev(tmp_path / "events.jsonl", {"t": 100.0, "kind": "operator", "text": "go up"})
    f = EventFollower(tmp_path)
    assert f.poll(now=110.0).toast == Toast("go up", 100.0, None, 130.0, 0)
    assert f.poll(now=131.0).toast is None


def test_toast_reply_extends_end_and_is_shown_until_then(tmp_path):
    _ev(tmp_path / "events.jsonl", {"t": 100.0, "kind": "operator", "text": "go"},
        {"t": 120.0, "kind": "reply", "text": "on it"})
    f = EventFollower(tmp_path)
    t = f.poll(now=121.0).toast
    assert t.reply == "on it" and t.op_t == 100.0 and t.end == 150.0
    assert f.poll(now=149.0).toast is not None
    assert f.poll(now=150.0).toast is None


def test_toast_counts_queued_messages_as_waiting(tmp_path):
    _ev(tmp_path / "events.jsonl", {"t": 100.0, "kind": "operator", "text": "go"},
        {"t": 105.0, "kind": "operator", "text": "stop"})
    t = EventFollower(tmp_path).poll(now=110.0).toast
    assert t.msg == "go" and t.waiting == 1


def test_progress_totals_give_stuck_and_escalations(tmp_path):
    _progress(tmp_path, {**_doc(), "totals": {"wall_s": 50.0, "turns": 3, "presses": 7, "stuck": 4,
                                              "escalations": 2}})
    p = EventFollower(tmp_path).poll(now=1010.0).progress
    assert p.stuck == 4 and p.escalations == 2
    _progress(tmp_path, _doc())
    assert EventFollower(tmp_path).poll(now=1010.0).progress.stuck == 0


def test_progress_missing_or_bad_or_wrong_version_is_none(tmp_path):
    f = EventFollower(tmp_path)
    assert f.poll(now=1000.0).progress is None
    _progress(tmp_path, "{not json")
    assert f.poll(now=1002.5).progress is None
    _progress(tmp_path, {**_doc(), "version": 3})
    assert f.poll(now=1005.0).progress is None


def test_progress_fresh_and_stale_clock(tmp_path):
    _progress(tmp_path, _doc(
        updated=1000.0, wall_s=50.0, turns=3, presses=7,
        display=[{"key": "location", "label": "Location", "value": "Town (5, 6)"},
                 {"key": "badges", "label": "Badges", "value": "2"}],
        milestones=[_ms("m1", "Early", t=1100.0, wall_s=10.0), _ms("m2", "Later", t=1200.0, wall_s=20.0),
                    _ms("m3", "Not yet")]))
    f = EventFollower(tmp_path)
    p = f.poll(now=1010.0).progress
    assert p.clock_s == 60 and p.as_of is None
    assert p.splits == [("Later", 20.0, 1200.0), ("Early", 10.0, 1100.0)]
    assert p.display == [("Location", "Town (5, 6)"), ("Badges", "2")]
    assert p.turns == 3 and p.presses == 7
    p = f.poll(now=1031.0).progress
    assert p.clock_s == 50 and p.as_of == 1000.0


def test_progress_is_reread_at_most_every_two_seconds(tmp_path):
    f = EventFollower(tmp_path)
    _progress(tmp_path, _doc(turns=1))
    assert f.poll(now=1000.0).progress.turns == 1
    _progress(tmp_path, _doc(turns=2))
    assert f.poll(now=1001.0).progress.turns == 1
    assert f.poll(now=1002.5).progress.turns == 2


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
    _progress(tmp_path, {"version": 2, "updated": 1000.0, "totals": "x", "milestones": 5, "display": "y"})
    assert f.poll(now=1000.0).progress is None
    _progress(tmp_path, {"version": 2, "updated": 1000.0, "totals": {"wall_s": 5.0},
                         "milestones": 5, "display": "y"})
    p = f.poll(now=1002.5).progress
    assert p is not None and p.splits == [] and p.display == []


def test_unknown_kinds_do_not_change_state(tmp_path):
    base = [
        {"t": 1.0, "kind": "start"},
        {"t": 2.0, "kind": "turn_start", "model": "m", "escalated": False},
        {"t": 3.0, "kind": "turn", "buttons": ["A"], "thought": "x", "problems": [], "expect": "y",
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
        turn_t=now - 60, uptime_s=32684.0, decisions=12838, turns=1284, run_name="run-7",
        progress=ProgressView(
            clock_s=32684, as_of=None,
            splits=[(f"Reached a new area {i}", 3600.0 * i, now - 60 * i) for i in range(1, 6)],
            display=[(f"Label {i}", _long(60)) for i in range(20)], turns=1284, presses=12838),
    )


def _states(now=NOW):
    goal = "Find the way out"
    return {
        "empty": OverlayState(),
        "full": _full(now),
        "stuck": OverlayState(goal=goal, thought="Pressing A again.", stuck_since=now - 5, stuck_recent=3,
                              turn_t=now - 30),
        "chat": OverlayState(goal=goal, thought="Heading left.",
                             toast=Toast("Go up the stairs", now - 5, "On it.", now + 25, 1)),
        "milestone": OverlayState(goal=goal, milestone=("Reached somewhere", 3600.0, now)),
        "turn_error": OverlayState(goal=goal, thought="Heading left.", turn_error="timeout after 60 s"),
        "escalated": OverlayState(goal=goal, thought="Heading left.", escalated=True, escalate_reason="stuck",
                                  thinking_since=now - 23, slow_model="ternary-bonsai-2-27b",
                                  last_latency_s=12.0, turn_t=now - 60),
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
    base = dict(goal="Find the way out", turns=12, decisions=34, run_name="run-7", uptime_s=2940.0)
    no_p = ov.render_layer(OverlayState(**base), NOW).img
    with_p = ov.render_layer(OverlayState(**base, progress=ProgressView(
        clock_s=2940, as_of=None, splits=[], display=[], turns=12, presses=34)), NOW).img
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


def test_keys_boxes_and_lit_copies_for_a_fresh_turn():
    layer = ov.render_layer(OverlayState(buttons=["UP", "A"], turn_t=NOW), NOW)
    assert len(layer.keys) == 2 and len(layer.keys_lit) == 2
    for (x0, y0, x1, y1), lit in zip(layer.keys, layer.keys_lit):
        assert lit.shape == (y1 - y0, x1 - x0, 3)
    assert layer.keys_t0 == NOW
    old = ov.render_layer(OverlayState(buttons=["UP", "A"], turn_t=NOW - 10), NOW)
    assert old.keys_t0 is None


def test_reveal_lines_for_a_fresh_thought():
    layer = ov.render_layer(OverlayState(thought="hello world", turn_t=NOW), NOW)
    assert layer.reveal_lines
    for x0, y0, x1, y1 in layer.reveal_lines:
        assert ov.CX0 <= x0 and x1 <= ov.CX1 + 2 and ov.MIND_Y0 <= y0 and y1 <= ov.MIND_Y1
    assert layer.reveal_t0 == NOW


def test_sweep_only_while_a_slow_turn_is_in_flight():
    slow = ov.render_layer(_states()["escalated"], NOW)
    normal = ov.render_layer(OverlayState(thought="x"), NOW)
    assert slow.sweep is not None
    assert normal.sweep is None


def test_status_pill_colour_follows_state():
    region = (slice(62, 106), slice(1600, 1864))
    err = ov.render_layer(OverlayState(turn_error="boom"), NOW).img[region]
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


def _spy_labels(monkeypatch):
    texts = []
    real = ov._label

    def spy(d, x, y, text, *a, **kw):
        texts.append(text)
        return real(d, x, y, text, *a, **kw)

    monkeypatch.setattr(ov, "_label", spy)
    return texts


def _spy_ages(monkeypatch):
    ages = []
    real = ov._age
    monkeypatch.setattr(ov, "_age", lambda sec: ages.append(sec) or real(sec))
    return ages


def test_age_helper():
    assert ov._age(4.7) == "4 s ago"
    assert ov._age(0) == "0 s ago"
    assert ov._age(-3) == "0 s ago"
    assert ov._age(600) == "10 min ago"


def test_header_says_thinking_only_while_a_turn_is_in_flight(monkeypatch):
    texts = _spy_labels(monkeypatch)
    ov.render_layer(OverlayState(thought="x", thinking_since=NOW - 3, turn_t=NOW - 4), NOW)
    assert "Thinking" in texts and "Last thought" in texts and "Last turn" not in texts
    texts.clear()
    ov.render_layer(OverlayState(thought="x", turn_t=NOW - 4), NOW)
    assert "Last turn" in texts and "Last thought" in texts and "Thinking" not in texts


def test_last_thought_age_only_while_in_flight(monkeypatch):
    ages = _spy_ages(monkeypatch)
    ov.render_layer(OverlayState(thought="x", thinking_since=NOW - 3, turn_t=NOW - 4), NOW)
    assert len(ages) == 1 and ages[0] == pytest.approx(4.0)
    ages.clear()
    ov.render_layer(OverlayState(thought="x", turn_t=NOW - 4), NOW)
    assert ages == []


def test_escalated_previous_thought_also_shows_age(monkeypatch):
    texts = _spy_labels(monkeypatch)
    ages = _spy_ages(monkeypatch)
    ov.render_layer(OverlayState(thought="x", escalated=True, escalate_reason="stuck",
                                 thinking_since=NOW - 23, turn_t=NOW - 60), NOW)
    assert "Previous thought" in texts
    assert len(ages) == 1 and ages[0] == pytest.approx(60.0)


def test_no_caption_without_a_thought(monkeypatch):
    texts = _spy_labels(monkeypatch)
    ov.render_layer(OverlayState(thinking_since=NOW - 1), NOW)
    assert "Last thought" not in texts


def test_full_state_renders_under_120_ms():
    s = _full()
    ov.render_layer(s, NOW)  # warm-up: font, icon and mark caches
    t0 = time.perf_counter()
    ov.render_layer(s, NOW)
    assert time.perf_counter() - t0 < 0.120


# -- viewer wording and model meta (Unit E, owner decisions A and C) ----------------------------

def test_viewer_words_say_turn_not_look(monkeypatch, tmp_path):
    assert ov._status(OverlayState(turn_error="boom"))[0] == "Turn failed"
    _ev(tmp_path / "events.jsonl", {"t": 1.0, "kind": "turn_failed"})
    assert EventFollower(tmp_path).poll(now=2.0).turn_error == "turn failed"
    titles, items = [], []
    real_notice, real_items = ov._notice, ov._draw_items
    monkeypatch.setattr(ov, "_notice", lambda *a: titles.append(a[6]) or real_notice(*a))
    monkeypatch.setattr(ov, "_draw_items", lambda d, its, y: items.append(its) or real_items(d, its, y))
    ov.render_layer(OverlayState(turn_error="boom"), NOW)
    ov.render_layer(OverlayState(turns=2), NOW)
    ov.render_layer(OverlayState(progress=ProgressView(clock_s=1, as_of=None, splits=[], display=[],
                                                       turns=2, presses=3)), NOW)
    assert titles == ["Turn failed"]
    labels = [[label for label, _ in its] for its in items]
    assert len(labels) == 3 and all("Turns" in ls and "Looks" not in ls for ls in labels)


def test_model_meta_shows_in_full_with_latency(monkeypatch):
    fitted = []
    real_fit = ov._fit

    def spy(d, text, fnt, width):
        out = real_fit(d, text, fnt, width)
        fitted.append(out)
        return out

    monkeypatch.setattr(ov, "_fit", spy)
    ov.render_layer(OverlayState(slow_model="ternary-bonsai-2-9b", last_latency_s=7.1), NOW)
    assert "ternary-bonsai-2-9b" in fitted


# -- animate (Unit E) ---------------------------------------------------------------------------

def _white():
    return np.full((ov.H, ov.W, 3), 255, np.uint8)


def _blank_layer(**kw):
    return ov.Layer(img=np.zeros((ov.H, ov.W, 3), np.uint8), **kw)


def test_animate_with_no_layer_or_no_effects_changes_nothing():
    out = _white()
    ov.animate(out, None, 0.0)
    ov.animate(out, _blank_layer(), 0.0)
    assert (out == 255).all()


def test_reveal_wipes_a_line_in_over_one_and_a_half_seconds():
    layer = _blank_layer(reveal_lines=[(100, 100, 300, 140)], reveal_bg=(1, 2, 3), reveal_t0=10.0)
    out = _white()
    ov.animate(out, layer, 10.0)
    assert (out[100:140, 100:300] == (1, 2, 3)).all()
    out = _white()
    ov.animate(out, layer, 11.5)
    assert (out == 255).all()
    out = _white()
    ov.animate(out, layer, 10.5)
    row = out[120, 100:300]
    assert (row == 255).any() and (row == (1, 2, 3)).all(axis=-1).any()
    outside = np.ones(out.shape[:2], bool)
    outside[100:140, 100:300] = False
    assert (out[outside] == 255).all()


def test_keys_light_in_turn_and_the_last_one_holds():
    lit = [np.full((10, 10, 3), 7, np.uint8), np.full((10, 10, 3), 7, np.uint8)]
    layer = _blank_layer(keys=[(10, 10, 20, 20), (30, 10, 40, 20)], keys_lit=lit, keys_t0=0.0)
    out = _white()
    ov.animate(out, layer, 0.1)
    assert (out[10:20, 10:20] == 7).all() and (out[10:20, 30:40] == 255).all()
    out = _white()
    ov.animate(out, layer, 0.3)
    assert (out[10:20, 30:40] == 7).all() and (out[10:20, 10:20] == 255).all()
    out = _white()
    ov.animate(out, layer, 0.95)
    assert (out[10:20, 10:40] == 255).all()


def test_sweep_bar_stays_inside_its_track():
    out = _white()
    ov.animate(out, _blank_layer(sweep=(100, 50, 600, 54)), 10000.8)  # phase 0.5: bar is mid-track
    painted = (out == np.array(ov._rgb(ov.VIOLET), np.uint8)).all(-1)
    assert painted[50:54, 100:600].any()
    assert painted.sum() == painted[50:54, 100:600].sum()


def test_banner_wipe_covers_the_box_then_stops():
    layer = _blank_layer(banner=(1224, 60, 1864, 152), banner_t0=5.0)
    out = _white()
    ov.animate(out, layer, 5.0)
    assert (out[60:152, 1224:1864] == np.array(ov._rgb(ov.SURFACE), np.uint8)).all()
    outside = np.ones(out.shape[:2], bool)
    outside[60:152, 1224:1864] = False
    assert (out[outside] == 255).all()
    out = _white()
    ov.animate(out, layer, 5.3)
    assert (out == 255).all()


def test_motion_never_covers_the_game_and_the_bezel_run_paints_the_edge():
    t0 = 100.0
    layer = _blank_layer(
        reveal_lines=[(1224, 300, 1500, 320)], reveal_t0=t0,
        keys=[(1300, 400, 1340, 440), (1350, 400, 1390, 440)],
        keys_lit=[np.full((40, 40, 3), 9, np.uint8)] * 2, keys_t0=t0,
        sweep=(1224, 500, 1864, 504), banner=(1224, 60, 1864, 152), banner_t0=t0,
        bezel_run_t0=t0)
    base = np.random.default_rng(1).integers(0, 256, (ov.H, ov.W, 3), dtype=np.uint8)
    for dt in np.arange(0.0, 1.55, 0.05):
        out = base.copy()
        ov.animate(out, layer, t0 + dt)
        assert np.array_equal(out[36:1044, 32:1152], base[36:1044, 32:1152]), dt
    out = _white()
    ov.animate(out, layer, t0 + 0.1)
    run = (out == np.array(ov._rgb(ov.RUN_COLOR), np.uint8)).all(-1)
    assert run[28:30].any()
    assert not run[36:1044, 32:1152].any()


def test_animate_on_a_composed_frame_leaves_the_cached_layer_alone():
    s = OverlayState(goal="Find the way out", thought="a fresh thought", buttons=["UP", "A"],
                     expect="a door", turn_t=NOW)
    layer = ov.render_layer(s, NOW)
    cached = layer.img.copy()
    frame = np.full((144, 160, 3), 100, np.uint8)
    out = ov.compose(layer.img, frame)
    before = out.copy()
    ov.animate(out, layer, NOW)
    assert not np.array_equal(out, before)
    assert np.array_equal(layer.img, cached)


# -- review fixes (Unit R): compose speed, long text, odd numbers --------------------------------

LONG_N = 20_000  # the planned size; the red run used 3 000 to show the stall without a long wait


def _time_mean(fn, calls):
    t0 = time.perf_counter()
    for _ in range(calls):
        fn()
    return (time.perf_counter() - t0) / calls


@pytest.mark.parametrize("fh, fw, k", [(144, 160, 7), (224, 256, 4)])
def test_compose_integer_scale_is_pixel_identical_to_repeat(fh, fw, k):
    frame = np.random.default_rng(fh).integers(0, 256, (fh, fw, 3), dtype=np.uint8)
    out = ov.compose(np.zeros((ov.H, ov.W, 3), np.uint8), frame)
    ref = np.repeat(np.repeat(frame, k, axis=0), k, axis=1)
    gh, gw = ref.shape[:2]
    x, y, w, h = ov.GAME_BOX
    ox, oy = x + (w - gw) // 2, y + (h - gh) // 2
    assert np.array_equal(out[oy:oy + gh, ox:ox + gw], ref)


def test_compose_160x144_is_fast():
    panels = np.zeros((ov.H, ov.W, 3), np.uint8)
    frame = np.random.default_rng(3).integers(0, 256, (144, 160, 3), dtype=np.uint8)
    ov.compose(panels, frame)
    best = min(_time_mean(lambda: ov.compose(panels, frame), 100) for _ in range(3))
    assert best < 0.0025, f"compose took {best * 1000:.2f} ms per call"


def _old_ellipsize(draw, text, font, width):
    """The character-at-a-time loop _ellipsize used to be: the reference for the bisection."""
    while text and draw.textlength(text + "…", font=font) > width:
        text = text[:-1]
    return text.rstrip() + "…"


def test_ellipsize_bisection_matches_the_old_loop():
    draw = ImageDraw.Draw(Image.new("RGB", (1, 1)))
    fnt = ov.font("regular", 24)
    rng = np.random.default_rng(7)
    alphabet = "abcdefghijklmnopqrstuvwxyz  ABCDEFG.,0123456789éW"
    for _ in range(200):
        text = "".join(alphabet[i] for i in rng.integers(0, len(alphabet), int(rng.integers(0, 80))))
        width = float(rng.uniform(0, 500))
        assert ov._ellipsize(draw, text, fnt, width) == _old_ellipsize(draw, text, fnt, width), (text, width)


def _unbroken(n):
    return ("abcdefgh" * (n // 8 + 1))[:n]


def test_unbroken_long_text_does_not_stall_poll_or_render(tmp_path):
    tok, model = _unbroken(LONG_N), "m" * 5000
    _ev(tmp_path / "events.jsonl",
        {"t": 10.0, "kind": "turn_start", "model": model, "escalated": False},
        {"t": 11.0, "kind": "turn", "thought": tok, "goal": tok, "expect": tok, "buttons": [tok],
         "notebook_ops": [tok, tok]},
        {"t": 12.0, "kind": "operator", "text": tok},
        {"t": 13.0, "kind": "reply", "text": tok},
        {"t": 14.0, "kind": "turn_failed", "error": tok})
    ov.render_layer(OverlayState(), 15.0)  # warm-up
    t0 = time.perf_counter()
    s = EventFollower(tmp_path).poll(now=15.0)
    ov.render_layer(s, 15.0)
    assert time.perf_counter() - t0 < 0.5
    assert len(s.thought) == ov.TEXT_CAP and len(s.goal) == ov.TEXT_CAP and len(s.expect) == ov.TEXT_CAP
    assert s.turn_error and s.toast.reply and s.toast.msg
    assert len(s.slow_model) == 200


def test_notebook_text_is_capped(tmp_path):
    tok = _unbroken(LONG_N)
    (tmp_path / "notebook.json").write_text(json.dumps(
        {"goal": tok, "fast": {"question": tok}, "entries": [{"kind": "lesson", "text": tok}]}))
    s = EventFollower(tmp_path).poll(now=1.0)
    assert len(s.goal) == ov.TEXT_CAP and len(s.fast_question) == ov.TEXT_CAP
    assert len(s.lessons[0]) == ov.TEXT_CAP


def test_turn_lists_are_capped_and_typed(tmp_path):
    _ev(tmp_path / "events.jsonl", {"t": 1.0, "kind": "turn", "buttons": ["B" * 100] * 40,
                                    "notebook_ops": ["n" * 1000] * 30})
    s = EventFollower(tmp_path).poll(now=2.0)
    assert len(s.buttons) == 30 and all(len(b) == 40 for b in s.buttons)
    assert len(s.notebook_ops) == 20 and all(len(o) == 500 for o in s.notebook_ops)


def test_wrong_types_never_raise(tmp_path):
    _ev(tmp_path / "events.jsonl",
        {"t": 1.0, "kind": "turn_start", "model": 11, "escalated": False},
        {"t": 2.0, "kind": "turn", "thought": "x", "goal": 5, "expect": 7, "latency_s": "x",
         "prompt_tokens": "y", "completion_tokens": 3, "buttons": [1, 2], "notebook_ops": ["a", 3],
         "problems": 4},
        {"t": 3.0, "kind": "operator", "text": 9},
        {"t": 4.0, "kind": "reply", "text": 10},
        {"t": 5.0, "kind": "fast", "probs": 3, "latency_ms": "z", "buttons": ["UP"]})
    s = EventFollower(tmp_path).poll(now=6.0)
    ov.render_layer(s, 6.0)
    assert s.slow_model == "11" and s.goal == "5" and s.expect == "7"
    assert s.last_latency_s is None and s.prompt_tokens is None and s.tok_per_s is None
    assert s.buttons == ["1", "2"] and s.notebook_ops == ["a"]  # non-string notebook ops are dropped
    assert s.toast.msg == "9" and s.toast.reply == "10"
    assert s.fast_probs == {} and s.fast_latency_ms == []


@pytest.mark.parametrize("doc", [
    _doc(wall_s=float("inf")),
    _doc(turns=float("nan")),
    _doc(presses=1e20),
    _doc(updated=-1e20),
    _doc(updated=1e20),
    _doc(milestones=[_ms("m1", "Odd", t=1100.0, wall_s=float("inf"))]),
    _doc(milestones=[_ms("m1", "Odd", t=float("nan"), wall_s=1.0)]),
], ids=["wall-inf", "turns-nan", "presses-huge", "updated-neg", "updated-huge", "reached-wall-inf",
        "reached-t-nan"])
def test_odd_progress_numbers_mean_no_progress(tmp_path, doc):
    _progress(tmp_path, doc)
    s = EventFollower(tmp_path).poll(now=1010.0)
    assert s.progress is None
    ov.render_layer(s, 1010.0)


def test_progress_display_is_capped_and_huge_label_renders_fast(tmp_path):
    display = [{"key": "k", "label": "L" * 100_000, "value": "v" * 100_000}]
    display += [{"key": str(i), "label": f"Label {i}", "value": "x"} for i in range(40)]
    _progress(tmp_path, _doc(display=display))
    ov.render_layer(OverlayState(), 1010.0)  # warm-up
    t0 = time.perf_counter()
    s = EventFollower(tmp_path).poll(now=1010.0)
    ov.render_layer(s, 1010.0)
    assert time.perf_counter() - t0 < 0.3
    assert len(s.progress.display) == 24
    assert all(len(lab) <= 80 and len(val) <= 200 for lab, val in s.progress.display)


def test_long_progress_label_never_draws_past_the_panel():
    s = OverlayState(progress=ProgressView(clock_s=10, as_of=None, splits=[],
                                           display=[("L" * 80, "v" * 300), ("Badges", "0/8")],
                                           turns=1, presses=2))
    img = ov.render_layer(s, now=100.0).img
    # stops at 1039: rows 1040..1050 hold the panel's rounded bottom corner, which is BG
    assert (img[ov.PROG_Y0:1039, 1866:1891] == np.array(ov._rgb(ov.SURFACE), np.uint8)).all()
