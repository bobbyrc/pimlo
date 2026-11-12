import io
import itertools
import json
import math
import os
import shutil
from dataclasses import replace
from pathlib import Path

import numpy as np
from PIL import Image, ImageDraw

from pimlo.overlay import (FONTS, GAME_BOX, H, SURFACE, W, X0, X1,
                           EventFollower, OverlayState, Toast, _rgb, _toast, _wrap, compose, render_panels)


def _ev(path, *events, mode="a"):
    with open(path, mode) as f:
        for e in events:
            f.write(json.dumps(e) + "\n")


def _notebook(run_dir, **data):
    base = {"goal": "", "entries": [], "named": {}, "fast": None}
    (run_dir / "notebook.json").write_text(json.dumps({**base, **data}))


def _png(w, h, color=(200, 30, 30)):
    buf = io.BytesIO()
    Image.new("RGB", (w, h), color).save(buf, format="PNG")
    return buf.getvalue()


def test_follower_computes_every_field(tmp_path):
    ev = tmp_path / "events.jsonl"
    _ev(
        ev,
        {"t": 1000.0, "kind": "start", "resumed": False, "fast": True},
        {"t": 1010.0, "kind": "turn_start", "model": "big-1", "escalated": True},
        {"t": 1015.0, "kind": "turn", "thought": "go left", "presses": 2, "ops": 1,
         "buttons": ["A", "B+UP"], "model": "big-1", "latency_s": 4.0, "prompt_tokens": 900,
         "completion_tokens": 200, "problems": [], "escalated": True, "goal": "reach the door"},
        {"t": 1016.0, "kind": "turn_start", "model": "big-1", "escalated": False},
        {"t": 1017.0, "kind": "fast", "buttons": ["UP"], "probs": {"UP": 0.8, "DOWN": 0.2}, "latency_ms": 12.0},
        {"t": 1018.0, "kind": "fast", "buttons": ["A", "B"], "probs": {"UP": 0.1}, "latency_ms": 20.0},
        {"t": 1019.0, "kind": "stuck"},
        {"t": 1020.0, "kind": "command", "name": "reset", "args": {}},
        {"t": 1025.0, "kind": "turn_failed", "error": "boom", "retry_in_s": 5},
    )
    _notebook(
        tmp_path,
        goal="nb goal",
        entries=[
            {"id": "b1", "kind": "belief", "text": "x"},
            {"id": "l1", "kind": "lesson", "text": "lesson one"},
            {"id": "l2", "kind": "lesson", "text": "lesson two"},
        ],
        named={"hp": 0xC0F3},
        fast={"question": "is it dark?", "options": {"UP": "a"}},
    )
    s = EventFollower(tmp_path).poll(now=1100.0)
    assert s.slow_model == "big-1"
    assert s.escalated is False
    assert s.goal == "reach the door"
    assert s.thought == "go left"
    assert s.thinking_since is None  # turn_failed at 1025 closed the open turn_start
    assert s.last_latency_s == 4.0 and s.prompt_tokens == 900
    assert s.tok_per_s == 50.0
    assert s.fast_question == "is it dark?"
    assert s.fast_probs == {"UP": 0.1}
    assert s.fast_latency_ms == [12.0, 20.0]
    assert s.fast_calls_per_min == 0  # both fast events are older than 60 s at now=1100
    assert s.actions == ["A (slow)", "B+UP (slow)", "UP (fast)", "A+B (fast)"]
    assert s.named == {"hp": 0xC0F3}
    assert s.lessons == ["lesson one", "lesson two"]
    assert s.uptime_s == 100.0
    assert s.decisions == 4  # 2 turn buttons + 2 fast events
    assert s.fast_share == 0.5
    assert s.notebook_entries == 3
    assert s.stuck_recent == 1
    assert s.status == ""


def test_status_paused_and_resetting(tmp_path):
    ev = tmp_path / "events.jsonl"
    _ev(ev, {"t": 100.0, "kind": "paused"})
    assert EventFollower(tmp_path).poll(now=101.0).status == "paused"
    _ev(ev, {"t": 102.0, "kind": "resumed_play"}, {"t": 103.0, "kind": "command", "name": "reset", "args": {}})
    f = EventFollower(tmp_path)
    assert f.poll(now=104.0).status == "resetting"
    assert f.poll(now=120.0).status == ""


def test_paused_turn_in_flight_clears_thinking(tmp_path):
    ev = tmp_path / "events.jsonl"
    _ev(ev, {"t": 100.0, "kind": "turn_start"}, {"t": 101.0, "kind": "paused"})
    s = EventFollower(tmp_path).poll(now=4900.0)
    assert s.status == "paused"
    assert s.thinking_since is None


def test_discarded_turn_after_resume_clears_thinking(tmp_path):
    ev = tmp_path / "events.jsonl"
    _ev(ev, {"t": 100.0, "kind": "turn_start"}, {"t": 101.0, "kind": "paused"},
        {"t": 200.0, "kind": "resumed_play"}, {"t": 201.0, "kind": "turn_discarded", "reason": "paused"})
    s = EventFollower(tmp_path).poll(now=202.0)
    assert s.thinking_since is None
    assert s.status == ""


def test_turn_start_with_press_outcomes_is_read_like_any_turn_start(tmp_path):
    ev = tmp_path / "events.jsonl"
    _ev(ev, {"t": 100.0, "kind": "turn_start", "model": "m", "escalated": False, "press_outcomes": [True, False]})
    assert EventFollower(tmp_path).poll(now=101.0).thinking_since == 100.0
    _ev(ev, {"t": 200.0, "kind": "turn_start", "model": "m", "escalated": False, "press_outcomes": None})
    assert EventFollower(tmp_path).poll(now=201.0).thinking_since == 200.0


def test_resume_without_pause_events_keeps_thinking(tmp_path):
    ev = tmp_path / "events.jsonl"
    _ev(ev, {"t": 100.0, "kind": "turn_start"}, {"t": 101.0, "kind": "resumed_play"})
    s = EventFollower(tmp_path).poll(now=102.0)
    assert s.thinking_since == 100.0


def test_fast_calls_and_stuck_windows(tmp_path):
    ev = tmp_path / "events.jsonl"
    _ev(
        ev,
        {"t": 0.0, "kind": "stuck"},
        {"t": 990.0, "kind": "stuck"},
        {"t": 900.0, "kind": "fast", "buttons": ["A"], "probs": {}, "latency_ms": 1.0},
        {"t": 970.0, "kind": "fast", "buttons": ["A"], "probs": {}, "latency_ms": 1.0},
    )
    s = EventFollower(tmp_path).poll(now=1000.0)
    assert s.fast_calls_per_min == 1
    assert s.stuck_recent == 1


def test_follower_tolerates_screen_and_stuck_reason_fields(tmp_path):
    # Same events with identical "t" values; only the new fields differ. The whole state must match.
    plain = [
        {"t": 10.0, "kind": "turn_start", "model": "big-1", "escalated": False},
        {"t": 11.0, "kind": "stuck"},
        {"t": 12.0, "kind": "turn_start", "model": "big-1", "escalated": False},
    ]
    with_new = [
        {"t": 10.0, "kind": "turn_start", "model": "big-1", "escalated": False,
         "screen_new": True, "screen_seen": 0},
        {"t": 11.0, "kind": "stuck", "reason": "goal"},
        {"t": 12.0, "kind": "turn_start", "model": "big-1", "escalated": False,
         "screen_new": False, "screen_seen": 37},
    ]
    states = []
    for name, events in (("plain", plain), ("new", with_new)):
        run_dir = tmp_path / name
        run_dir.mkdir()
        _ev(run_dir / "events.jsonl", *events)
        states.append(EventFollower(run_dir).poll(now=20.0))
    assert states[1].screens_found == 1  # the screen_new turn counts; everything else matches
    assert replace(states[1], screens_found=0) == states[0]
    assert states[1].stuck_recent == 1
    assert states[1].slow_model == "big-1"


def test_partial_line_is_held_and_bad_json_ignored(tmp_path):
    ev = tmp_path / "events.jsonl"
    good = json.dumps({"t": 1.0, "kind": "stuck"})
    ev.write_text("this is not json\n" + good + "\n" + '{"t": 2.0, "kind": "st')
    f = EventFollower(tmp_path)
    assert f.poll(now=3.0).stuck_recent == 1
    with open(ev, "a") as fh:
        fh.write('uck"}\n')
    assert f.poll(now=3.0).stuck_recent == 2


def test_rotation_by_rename_then_new_file(tmp_path):
    ev = tmp_path / "events.jsonl"
    _ev(ev, {"t": 1.0, "kind": "stuck"})
    f = EventFollower(tmp_path)
    assert f.poll(now=2.0).stuck_recent == 1
    os.replace(ev, tmp_path / "events.jsonl.1")
    _ev(ev, {"t": 3.0, "kind": "stuck"}, {"t": 4.0, "kind": "start"})
    s = f.poll(now=5.0)
    assert s.stuck_recent == 2  # the new file is read from its start
    assert s.uptime_s == 1.0


def test_shrink_reopens_from_start(tmp_path):
    ev = tmp_path / "events.jsonl"
    _ev(ev, {"t": 1.0, "kind": "stuck"}, {"t": 1.5, "kind": "stuck"})
    f = EventFollower(tmp_path)
    f.poll(now=2.0)
    ev.write_text(json.dumps({"t": 3.0, "kind": "stuck"}) + "\n")
    assert f.poll(now=4.0).stuck_recent == 3


def test_render_shape_and_empty_state_does_not_raise():
    panels = render_panels(OverlayState(), now=0.0, turn_png=None)
    assert panels.shape == (H, W, 3) and panels.dtype == np.uint8


def test_render_full_state_with_thumbnail():
    s = OverlayState(
        slow_model="m", goal="g " * 80, thought="t " * 400, thinking_since=10.0, escalated=True,
        fast_question="q " * 100, fast_probs={"UP": 0.81, "DOWN": 0.19},
        fast_latency_ms=[float(i) for i in range(40)], fast_calls_per_min=99,
        actions=[f"BTN{i} (slow)" for i in range(12)], named={f"n{i}": 0xC000 + i for i in range(9)},
        lessons=["x" * 300] * 3, uptime_s=90061.0, decisions=5, fast_share=0.5,
        notebook_entries=3, stuck_recent=1, status="paused",
    )
    panels = render_panels(s, now=30.0, turn_png=_png(160, 144))
    assert panels.shape == (H, W, 3)


def test_compose_scales_frame_x6_into_box():
    rng = np.random.default_rng(0)
    frame = rng.integers(0, 256, (144, 160, 3), dtype=np.uint8)
    panels = np.zeros((H, W, 3), np.uint8)
    out = compose(panels, frame)
    x, y, w, h = GAME_BOX
    assert np.array_equal(out[y + 6 * 3, x + 6 * 3], frame[3, 3])
    assert np.array_equal(out[y + h - 1, x + w - 1], frame[143, 159])  # 160x144 fills the box exactly
    assert np.array_equal(out[y + h // 2, x + w // 2], frame[72, 80])
    assert not panels.any()  # the input is not modified


def test_compose_without_frame_draws_waiting_box():
    out = compose(np.zeros((H, W, 3), np.uint8), None)
    x, y, w, h = GAME_BOX
    assert out.shape == (H, W, 3)
    assert tuple(out[y + 5, x + 5]) == _rgb(SURFACE)
    band = out[y + h // 2 - 20:y + h // 2 + 20, x:x + w]
    assert np.any(np.any(band != np.array(_rgb(SURFACE), np.uint8), axis=-1))  # the waiting text


def test_example_png_renders(tmp_path):
    frame = np.full((144, 160, 3), 90, np.uint8)
    out = tmp_path / "overlay.png"
    Image.fromarray(compose(render_panels(OverlayState(), 0.0, None), frame)).save(out)
    assert out.stat().st_size > 0


def test_compose_with_empty_frame_draws_waiting_box():
    out = compose(np.zeros((H, W, 3), np.uint8), np.zeros((0, 0, 3), np.uint8))
    assert out.shape == (1080, 1920, 3)
    x, y, w, h = GAME_BOX
    assert tuple(out[y + 5, x + 5]) == _rgb(SURFACE)
    band = out[y + h // 2 - 20:y + h // 2 + 20, x:x + w]
    assert np.any(np.any(band != np.array(_rgb(SURFACE), np.uint8), axis=-1))  # the waiting text


_RUN_WRITES = itertools.count(1)


def _run_json(run_dir, obj):
    path = run_dir / "run.json"
    path.write_text(obj if isinstance(obj, str) else json.dumps(obj))
    stamp = next(_RUN_WRITES) * 10**9  # a distinct mtime on every write, even same-length ones
    os.utime(path, ns=(stamp, stamp))


def test_run_name_read_from_run_json(tmp_path):
    assert EventFollower(tmp_path).poll(now=0.0).run_name is None
    _run_json(tmp_path, {"id": "r1", "name": "Red attempt 2", "game": "g", "created": 1.0})
    assert EventFollower(tmp_path).poll(now=0.0).run_name == "Red attempt 2"


def test_run_name_reloads_when_mtime_changes(tmp_path):
    f = EventFollower(tmp_path)
    _run_json(tmp_path, {"name": "one"})
    assert f.poll(now=0.0).run_name == "one"
    _run_json(tmp_path, {"name": "two"})
    assert f.poll(now=0.0).run_name == "two"


def test_run_json_missing_or_malformed_does_not_raise(tmp_path):
    f = EventFollower(tmp_path)
    _run_json(tmp_path, "{not json")
    assert f.poll(now=0.0).run_name is None
    _run_json(tmp_path, ["a", "list"])
    assert f.poll(now=0.0).run_name is None
    _run_json(tmp_path, {"name": "kept"})
    assert f.poll(now=0.0).run_name == "kept"
    _run_json(tmp_path, "{truncated")
    assert f.poll(now=0.0).run_name == "kept"  # malformed: keep the last good copy
    (tmp_path / "run.json").unlink()
    assert f.poll(now=0.0).run_name is None


def test_run_name_is_not_drawn_in_the_stream_layout():
    base = OverlayState(uptime_s=5.0, decisions=2)
    named = render_panels(OverlayState(**{**base.__dict__, "run_name": "Red"}), 0.0, None)
    plain = render_panels(base, 0.0, None)
    assert np.array_equal(named, plain)


def test_long_run_name_and_status_render_without_error():
    s = OverlayState(run_name="x" * 500, status="paused", uptime_s=1.0)
    assert render_panels(s, 0.0, None).shape == (H, W, 3)


def _ex(msg, op_t, reply=None, reply_t=None):
    return [msg, op_t, reply, reply_t]


def test_toast_none_before_a_message_and_thirty_seconds_after_it():
    assert _toast([], 0.0) is None


def test_toast_ignores_an_exchange_with_a_non_finite_time():
    assert _toast([["bad", math.inf, None, None], ["ok", 100.0, None, None]], 101.0).msg == "ok"
    ex = [_ex("go", 100.0)]
    assert _toast(ex, 99.0) is None
    assert _toast(ex, 100.0) == Toast("go", 100.0, None, 130.0, 0)
    assert _toast(ex, 129.9) is not None
    assert _toast(ex, 130.0) is None


def test_toast_reply_at_ten_seconds_extends_end_to_reply_plus_thirty():
    ex = [_ex("go", 100.0, "on it", 110.0)]
    assert _toast(ex, 130.0) == Toast("go", 100.0, "on it", 140.0, 0)
    assert _toast(ex, 140.0) is None


def test_toast_second_message_waits_then_shows_for_thirty_seconds():
    ex = [_ex("first", 0.0), _ex("second", 5.0)]
    assert _toast(ex, 10.0) == Toast("first", 0.0, None, 30.0, 1)
    assert _toast(ex, 35.0) == Toast("second", 5.0, None, 60.0, 0)
    assert _toast(ex, 60.0) is None


def test_toast_three_queued_messages_count_two_waiting():
    ex = [_ex("a", 0.0), _ex("b", 1.0), _ex("c", 2.0)]
    assert _toast(ex, 5.0).waiting == 2


def test_toast_from_long_ago_is_none():
    assert _toast([_ex("old", 1000.0 - 3600)], 1000.0) is None


def test_follower_toast_reply_is_attached_only_when_not_older_than_message(tmp_path):
    _ev(tmp_path / "events.jsonl", {"t": 95.0, "kind": "reply", "text": "old"},
        {"t": 100.0, "kind": "operator", "text": "go"})
    t = EventFollower(tmp_path).poll(now=110.0).toast
    assert t.msg == "go" and t.reply is None and t.op_t == 100.0


def test_follower_reply_without_any_message_changes_nothing(tmp_path):
    _ev(tmp_path / "events.jsonl", {"t": 95.0, "kind": "reply", "text": "orphan"})
    assert EventFollower(tmp_path).poll(now=110.0).toast is None


def test_follower_toast_reply_and_queue(tmp_path):
    _ev(tmp_path / "events.jsonl", {"t": 100.0, "kind": "operator", "text": "go"},
        {"t": 105.0, "kind": "operator", "text": "stop"}, {"t": 110.0, "kind": "reply", "text": "on it"})
    f = EventFollower(tmp_path)
    t = f.poll(now=111.0).toast
    assert t.msg == "go" and t.reply == "on it" and t.waiting == 1
    # "go" ends 30 s after its reply (140); "stop" starts then. The one reply answers both messages sent before it.
    t = f.poll(now=141.0).toast
    assert t.msg == "stop" and t.reply == "on it" and t.waiting == 0
    assert f.poll(now=170.0).toast is None


def test_reply_answers_only_messages_sent_before_the_turn_in_flight(tmp_path):
    _ev(tmp_path / "events.jsonl", {"t": 0.0, "kind": "operator", "text": "A"},
        {"t": 1.0, "kind": "turn_start"}, {"t": 5.0, "kind": "operator", "text": "B"},
        {"t": 10.0, "kind": "reply", "text": "ra"}, {"t": 11.0, "kind": "turn"},
        {"t": 12.0, "kind": "turn_start"}, {"t": 20.0, "kind": "reply", "text": "rb"})
    f = EventFollower(tmp_path)
    t = f.poll(now=21.0).toast
    assert t.msg == "A" and t.reply == "ra"  # B arrived while the turn was in flight: not answered by it
    t = f.poll(now=45.0).toast
    assert t.msg == "B" and t.reply == "rb"


def test_reply_with_no_message_before_its_turn_goes_to_oldest_unanswered(tmp_path):
    _ev(tmp_path / "events.jsonl", {"t": 0.0, "kind": "turn_start"}, {"t": 5.0, "kind": "operator", "text": "A"},
        {"t": 6.0, "kind": "reply", "text": "ra"})
    assert EventFollower(tmp_path).poll(now=7.0).toast.reply == "ra"


def test_operator_with_infinite_time_is_skipped(tmp_path):
    with open(tmp_path / "events.jsonl", "a") as f:
        f.write('{"t": 1e999, "kind": "operator", "text": "bad"}\n')
        f.write('{"t": 100.0, "kind": "operator", "text": "good"}\n')
    assert EventFollower(tmp_path).poll(now=101.0).toast.msg == "good"


def test_goal_history_merges_similar_topics_and_keeps_last_three(tmp_path):
    _ev(tmp_path / "events.jsonl", {"t": 1.0, "kind": "turn", "goal": "Find the exit"},
        {"t": 2.0, "kind": "turn", "goal": "Find the exit now"},
        {"t": 3.0, "kind": "turn", "goal": "Talk to the figure"})
    s = EventFollower(tmp_path).poll(now=4.0)
    assert s.goals == (("Find the exit now", 2), ("Talk to the figure", 1))
    assert s.goals_total == 2


def test_goal_history_keeps_last_three_topics_and_counts_all(tmp_path):
    _ev(tmp_path / "events.jsonl", *[{"t": float(i), "kind": "turn", "goal": g} for i, g in enumerate(
        ["Open the chest", "Swim across lake", "Buy bread", "Sing loudly"], 1)])
    s = EventFollower(tmp_path).poll(now=10.0)
    assert [g for g, _ in s.goals] == ["Swim across lake", "Buy bread", "Sing loudly"]
    assert s.goals_total == 4


def test_stuck_and_escalate_events_count_totals(tmp_path):
    _ev(tmp_path / "events.jsonl", {"t": 1.0, "kind": "stuck"}, {"t": 2.0, "kind": "stuck"},
        {"t": 3.0, "kind": "escalate", "reason": "stuck"}, {"t": 4.0, "kind": "escalate"})
    s = EventFollower(tmp_path).poll(now=5.0)
    assert s.stuck_total == 2 and s.escalations_total == 2


def test_notebook_named_that_is_not_a_dict_is_ignored(tmp_path):
    _notebook(tmp_path, named=["abc"])
    assert EventFollower(tmp_path).poll(now=1.0).named == {}


def test_notebook_notes_newest_first_with_int_votes_and_gone(tmp_path):
    _notebook(tmp_path, entries=[
        {"kind": "lesson", "text": "old lesson", "votes": 1, "created": 1.0},
        {"kind": "belief", "text": "door is north", "votes": 3.7, "created": 5.0},
        {"kind": "place", "text": "shop", "votes": 2, "created": 9.0},
        {"kind": "belief", "text": "bad fields", "votes": "x", "created": "soon"},
    ], tombstones=["junk", {"how": "voted_out"}, {"text": "first gone", "how": "voted out"},
                   {"text": "last gone", "how": "voted_out"}])
    s = EventFollower(tmp_path).poll(now=1.0)
    assert s.notes == (("place", "shop", 2), ("belief", "door is north", 3), ("lesson", "old lesson", 1))
    assert s.gone == ("last gone", "voted_out")


def test_notebook_without_tombstones_has_no_gone(tmp_path):
    _notebook(tmp_path, entries=[{"kind": "lesson", "text": "x", "votes": 1, "created": 1.0}])
    s = EventFollower(tmp_path).poll(now=1.0)
    assert s.gone is None and s.notes == (("lesson", "x", 1),)


def test_gone_how_defaults_to_removed(tmp_path):
    _notebook(tmp_path, tombstones=[{"text": "x"}])
    assert EventFollower(tmp_path).poll(now=1.0).gone == ("x", "removed")


def test_screens_found_from_screens_file(tmp_path):
    (tmp_path / "screens.json").write_text(json.dumps({"screens": [["a", 1, 0, 0], ["b", 1, 1, 1], ["c", 1, 2, 2]]}))
    assert EventFollower(tmp_path).poll(now=1.0).screens_found == 3


def test_screens_found_falls_back_to_new_screen_turns(tmp_path):
    _ev(tmp_path / "events.jsonl",
        {"t": 1.0, "kind": "turn_start", "model": "m", "escalated": False, "screen_new": True},
        {"t": 2.0, "kind": "turn_start", "model": "m", "escalated": False, "screen_new": False},
        {"t": 3.0, "kind": "turn_start", "model": "m", "escalated": False, "screen_new": True})
    assert EventFollower(tmp_path).poll(now=4.0).screens_found == 2


def test_wrap_caps_operator_line_at_two_lines_with_ellipsis():
    d = ImageDraw.Draw(Image.new("RGB", (10, 10)))
    lines = _wrap(d, "word " * 200, FONTS[20], 476, max_lines=2)
    assert len(lines) == 2 and lines[-1].endswith("…")


def test_prompt_edit_events_are_ignored(tmp_path):
    normal = [
        {"t": 1000.0, "kind": "start", "resumed": False, "fast": True},
        {"t": 1010.0, "kind": "turn_start", "model": "big-1", "escalated": True},
        {"t": 1015.0, "kind": "turn", "thought": "go left", "presses": 2, "ops": 1,
         "buttons": ["A", "B+UP"], "model": "big-1", "latency_s": 4.0, "prompt_tokens": 900,
         "completion_tokens": 200, "problems": [], "escalated": True, "goal": "reach the door"},
        {"t": 1019.0, "kind": "stuck"},
    ]
    edits = [{"t": 1012.0, "kind": "prompt_edit", "id": "player_brief", "action": "set"},
             {"t": 1018.0, "kind": "prompt_edit", "id": "player_brief", "action": "reset"}]
    plain, with_edits = tmp_path / "plain", tmp_path / "edits"
    plain.mkdir()
    with_edits.mkdir()
    _ev(plain / "events.jsonl", *normal)
    _ev(with_edits / "events.jsonl", normal[0], normal[1], edits[0], normal[2], normal[3], edits[1])
    assert EventFollower(with_edits).poll(now=1100.0) == EventFollower(plain).poll(now=1100.0)


def test_setting_events_are_ignored(tmp_path):
    normal = [
        {"t": 1000.0, "kind": "start", "resumed": False, "fast": True},
        {"t": 1010.0, "kind": "turn_start", "model": "big-1", "escalated": True},
        {"t": 1015.0, "kind": "turn", "thought": "go left", "presses": 2, "ops": 1,
         "buttons": ["A", "B+UP"], "model": "big-1", "latency_s": 4.0, "prompt_tokens": 900,
         "completion_tokens": 200, "problems": [], "escalated": True, "goal": "reach the door"},
        {"t": 1019.0, "kind": "stuck"},
    ]
    settings = [{"t": 1012.0, "kind": "setting", "name": "memory_diffs", "value": False},
                {"t": 1018.0, "kind": "setting", "name": "memory_diffs", "value": True}]
    plain, with_settings = tmp_path / "plain", tmp_path / "settings"
    plain.mkdir()
    with_settings.mkdir()
    _ev(plain / "events.jsonl", *normal)
    _ev(with_settings / "events.jsonl", normal[0], normal[1], settings[0], normal[2], normal[3],
        settings[1])
    assert EventFollower(with_settings).poll(now=1100.0) == EventFollower(plain).poll(now=1100.0)


MIXED =Path(__file__).parent / "data" / "events_mixed.jsonl"
PROGRESS_V1 = Path(__file__).parent / "data" / "progress_v1_live.json"


def test_follower_reads_mixed_old_and_new_kinds(tmp_path):
    shutil.copy(MIXED, tmp_path / "events.jsonl")
    s = EventFollower(tmp_path).poll(now=2010.0)
    assert s.turns == 3
    assert s.thought == "latest thought" and s.buttons == ["LEFT"]
    assert s.turn_error is None and s.thinking_since is None
    assert s.slow_model == "m-new" and s.last_latency_s == 3.0 and s.goal == "go left"


def test_follower_old_kinds_only(tmp_path):
    lines = MIXED.read_text().splitlines(keepends=True)[:7]
    (tmp_path / "events.jsonl").write_text("".join(lines))
    s = EventFollower(tmp_path).poll(now=1010.0)
    assert s.turns == 1 and s.turn_error == "old failure" and s.thought == "old thought"


def test_follower_old_then_new_appended(tmp_path):
    lines = MIXED.read_text().splitlines(keepends=True)
    ev = tmp_path / "events.jsonl"
    ev.write_text("".join(lines[:7]))
    f = EventFollower(tmp_path)
    f.poll(now=1010.0)
    _ev(ev, *[json.loads(line) for line in lines[7:]])
    s = f.poll(now=2010.0)
    assert s.turns == 3
    assert s.thought == "latest thought" and s.buttons == ["LEFT"]
    assert s.turn_error is None and s.thinking_since is None
    assert s.slow_model == "m-new" and s.last_latency_s == 3.0 and s.goal == "go left"


def test_progress_v1_doc_is_read(tmp_path):
    shutil.copy(PROGRESS_V1, tmp_path / "progress.json")
    old = json.loads(PROGRESS_V1.read_text())
    p = EventFollower(tmp_path).poll(now=old["updated"]).progress
    assert p.turns == old["totals"]["looks"] and p.presses == old["totals"]["presses"]
    labels = [label for label, _wall, _t in p.splits]
    assert "Chose a first Pokémon" in labels and "Fought the rival in Oak's lab" in labels


def test_progress_v2_doc_is_read(tmp_path):
    old = json.loads(PROGRESS_V1.read_text())
    text = json.dumps(old).replace('"looks"', '"turns"').replace('"look_failures"', '"turn_failures"')
    (tmp_path / "progress.json").write_text(json.dumps({**json.loads(text), "version": 2}))
    p = EventFollower(tmp_path).poll(now=old["updated"]).progress
    assert p.turns == old["totals"]["looks"] and p.presses == old["totals"]["presses"]
    labels = [label for label, _wall, _t in p.splits]
    assert "Chose a first Pokémon" in labels and "Fought the rival in Oak's lab" in labels


def test_progress_unknown_version_ignored(tmp_path):
    old = json.loads(PROGRESS_V1.read_text())
    (tmp_path / "progress.json").write_text(json.dumps({**old, "version": 3}))
    assert EventFollower(tmp_path).poll(now=old["updated"]).progress is None


def test_repeat_events_are_ignored(tmp_path):
    normal = [
        {"t": 1000.0, "kind": "start", "resumed": False, "fast": True},
        {"t": 1010.0, "kind": "turn_start", "model": "big-1", "escalated": False},
        {"t": 1015.0, "kind": "turn", "thought": "walk left", "presses": 1, "ops": 0,
         "buttons": ["LEFT x8"], "model": "big-1", "latency_s": 4.0, "prompt_tokens": 900,
         "completion_tokens": 200, "problems": [], "escalated": False, "goal": "reach the door"},
    ]
    repeat = {"t": 1017.0, "kind": "repeat", "buttons": "LEFT", "of": 8, "ran": 3, "stopped": "unchanged"}
    plain, with_repeat = tmp_path / "plain", tmp_path / "repeat"
    plain.mkdir()
    with_repeat.mkdir()
    _ev(plain / "events.jsonl", *normal)
    _ev(with_repeat / "events.jsonl", *normal, repeat)
    assert EventFollower(with_repeat).poll(now=1100.0) == EventFollower(plain).poll(now=1100.0)


def test_turn_ttft_and_finish_reason_do_not_change_the_view(tmp_path):
    normal = [
        {"t": 1000.0, "kind": "start", "resumed": False, "fast": True},
        {"t": 1010.0, "kind": "turn_start", "model": "big-1", "escalated": True},
        {"t": 1015.0, "kind": "turn", "thought": "go left", "presses": 2, "ops": 1,
         "buttons": ["A", "B+UP"], "model": "big-1", "latency_s": 4.0, "prompt_tokens": 900,
         "completion_tokens": 200, "problems": [], "escalated": True, "goal": "reach the door"},
    ]
    timed = [dict(e) for e in normal]
    timed[2].update(ttft_s=0.8, finish_reason="stop")
    plain, with_timing = tmp_path / "plain", tmp_path / "timed"
    plain.mkdir()
    with_timing.mkdir()
    _ev(plain / "events.jsonl", *normal)
    _ev(with_timing / "events.jsonl", *timed)
    s = EventFollower(with_timing).poll(now=1100.0)
    assert s == EventFollower(plain).poll(now=1100.0)
    assert s.last_latency_s == 4.0


def test_turn_early_shows_keys_and_thought_before_the_turn_event(tmp_path):
    _ev(tmp_path / "events.jsonl", {"t": 100.0, "kind": "turn_start"},
        {"t": 101.0, "kind": "turn_early", "thought": "T1", "buttons": ["UP", "UP"]})
    s = EventFollower(tmp_path).poll(now=102.0)
    assert s.thought == "T1" and s.buttons == ["UP", "UP"] and s.expect == ""
    assert s.turns == 0 and s.thinking_since == 100.0
    assert s.turn_t == 101.0


def test_turn_after_turn_early_counts_once_and_keeps_early_time(tmp_path):
    ev = tmp_path / "events.jsonl"
    _ev(ev, {"t": 100.0, "kind": "turn_start"},
        {"t": 101.0, "kind": "turn_early", "thought": "T1", "buttons": ["UP", "UP"]},
        {"t": 103.0, "kind": "turn", "thought": "T1", "buttons": ["UP", "UP"], "expect": "x"})
    s = EventFollower(tmp_path).poll(now=104.0)
    assert s.turns == 1 and s.expect == "x"
    assert s.turn_t == 101.0 and s.thinking_since is None


def test_turn_early_with_partial_thought_then_full_thought_moves_turn_time(tmp_path):
    _ev(tmp_path / "events.jsonl", {"t": 100.0, "kind": "turn_start"},
        {"t": 101.0, "kind": "turn_early", "thought": "partial", "buttons": ["A"]},
        {"t": 103.0, "kind": "turn", "thought": "full", "buttons": ["A"]})
    s = EventFollower(tmp_path).poll(now=104.0)
    assert s.thought == "full" and s.turn_t == 103.0


def test_turn_early_with_empty_thought_keeps_old_thought_and_time(tmp_path):
    _ev(tmp_path / "events.jsonl", {"t": 100.0, "kind": "turn", "thought": "old", "buttons": ["A"]},
        {"t": 110.0, "kind": "turn_start"},
        {"t": 111.0, "kind": "turn_early", "thought": "", "buttons": ["B"]})
    s = EventFollower(tmp_path).poll(now=112.0)
    assert s.thought == "old" and s.buttons == ["B"] and s.turn_t == 100.0
    assert s.turns == 1


def test_turn_early_clears_expect_and_turn_error(tmp_path):
    _ev(tmp_path / "events.jsonl", {"t": 100.0, "kind": "turn", "thought": "a", "expect": "e"},
        {"t": 101.0, "kind": "turn_failed", "error": "boom"},
        {"t": 102.0, "kind": "turn_early", "thought": "b", "buttons": []})
    s = EventFollower(tmp_path).poll(now=103.0)
    assert s.expect == "" and s.turn_error is None


def test_turn_early_then_failure_or_discard_does_not_count_a_turn(tmp_path):
    _ev(tmp_path / "events.jsonl", {"t": 100.0, "kind": "turn_start"},
        {"t": 101.0, "kind": "turn_early", "thought": "T1", "buttons": ["A"]},
        {"t": 102.0, "kind": "turn_failed", "error": "boom"})
    s = EventFollower(tmp_path).poll(now=103.0)
    assert s.turns == 0 and s.thinking_since is None and s.turn_error == "boom"
    _ev(tmp_path / "events.jsonl", {"t": 200.0, "kind": "turn_start"},
        {"t": 201.0, "kind": "turn_early", "thought": "T2", "buttons": ["B"]},
        {"t": 202.0, "kind": "turn_discarded", "reason": "paused"})
    s = EventFollower(tmp_path).poll(now=203.0)
    assert s.turns == 0 and s.thinking_since is None


def test_turn_early_then_failure_leaves_no_stale_pairing_for_the_next_turn(tmp_path):
    closings = [{"kind": "turn_failed", "error": "boom"}, {"kind": "turn_discarded", "reason": "paused"}]
    for closing in closings:
        run = tmp_path / closing["kind"]
        run.mkdir()
        _ev(run / "events.jsonl", {"t": 100.0, "kind": "turn_start"},
            {"t": 101.0, "kind": "turn_early", "thought": "T1", "buttons": ["A"]},
            {"t": 102.0, **closing},
            {"t": 110.0, "kind": "turn_start"},
            {"t": 115.0, "kind": "turn", "thought": "T1", "buttons": ["B"], "expect": "e"})
        s = EventFollower(run).poll(now=116.0)
        assert s.thought == "T1" and s.buttons == ["B"] and s.expect == "e"
        assert s.turns == 1 and s.turn_t == 115.0
        assert s.turn_error is None and s.thinking_since is None


def test_old_format_log_without_turn_early_is_unchanged(tmp_path):
    _ev(tmp_path / "events.jsonl", {"t": 100.0, "kind": "turn_start"},
        {"t": 105.0, "kind": "turn", "thought": "T", "buttons": ["A"], "expect": "e"})
    s = EventFollower(tmp_path).poll(now=106.0)
    assert s.turns == 1 and s.turn_t == 105.0 and s.thought == "T"
    assert s.buttons == ["A"] and s.expect == "e" and s.thinking_since is None


def test_malformed_turn_early_does_not_raise(tmp_path):
    _ev(tmp_path / "events.jsonl", {"t": 100.0, "kind": "turn_early", "thought": 5, "buttons": "x"},
        {"t": 101.0, "kind": "turn_early", "thought": {"a": 1}, "buttons": None})
    s = EventFollower(tmp_path).poll(now=102.0)
    assert s.buttons == [] and s.turns == 0


def test_turns_from_progress_doc_plus_turns_finished_after_it_was_written(tmp_path):
    doc = {"version": 2, "updated": 1000.0, "totals": {"wall_s": 50.0, "turns": 120, "presses": 9},
           "milestones": [], "display": []}
    (tmp_path / "progress.json").write_text(json.dumps(doc))
    _ev(tmp_path / "events.jsonl", {"t": 999.0, "kind": "turn"},
        {"t": 1001.0, "kind": "turn"}, {"t": 1002.0, "kind": "turn"})
    assert EventFollower(tmp_path).poll(now=1003.0).progress.turns == 122


def test_turns_from_progress_doc_unchanged_without_turn_events(tmp_path):
    doc = {"version": 2, "updated": 1000.0, "totals": {"wall_s": 50.0, "turns": 120, "presses": 9},
           "milestones": [], "display": []}
    (tmp_path / "progress.json").write_text(json.dumps(doc))
    assert EventFollower(tmp_path).poll(now=1001.0).progress.turns == 120


# -- the honest bubble: thinking vs decided, running press, screenshot, game tag (2026-11-thought-sync) ----------

from pimlo.overlay import (OverlayState, VIOLET, VIOLET_BG, AMBER, animate, compose,  # noqa: E402
                           render_layer, running_press, thinking_now)


def _turn_events(start=100.0, early=None, end=105.0, thought="T", buttons=("A", "B"), frames=None):
    evs = [{"t": start, "kind": "turn_start"}]
    if early is not None:
        e = {"t": early, "kind": "turn_early", "thought": thought, "buttons": list(buttons)}
        if frames is not None:
            e["frames"] = frames
        evs.append(e)
    evs.append({"t": end, "kind": "turn", "thought": thought, "buttons": list(buttons), "latency_s": end - start})
    return evs


def _fps_doc(path, fps=60.0):
    doc = {"version": 2, "updated": 0.0, "totals": {"wall_s": 1.0, "turns": 0, "presses": 0, "frames": 6000,
                                                    "emulated_s": 6000 / fps}, "milestones": [], "display": []}
    (path / "progress.json").write_text(json.dumps(doc))


def test_thinking_until_the_turn_decides_then_decided(tmp_path):
    _ev(tmp_path / "events.jsonl", *_turn_events(), {"t": 110.0, "kind": "turn_start"})
    f = EventFollower(tmp_path)
    s = f.poll(now=111.0)
    assert thinking_now(s) and s.decision_start == 100.0 and s.thought == "T"
    _ev(tmp_path / "events.jsonl", {"t": 112.0, "kind": "turn_early", "thought": "U", "buttons": ["UP"]})
    s = f.poll(now=112.5)
    assert not thinking_now(s) and s.decision_start == 110.0 and s.thought == "U"


def test_old_log_without_turn_early_decides_at_the_turn_event(tmp_path):
    _ev(tmp_path / "events.jsonl", *_turn_events())
    s = EventFollower(tmp_path).poll(now=106.0)
    assert not thinking_now(s) and s.decision_start == 100.0 and s.press_t0 is None and s.press_frames == ()
    assert running_press(s, 106.0) is None


def test_running_press_follows_turn_early_frames(tmp_path):
    _fps_doc(tmp_path, 60.0)
    _ev(tmp_path / "events.jsonl", *_turn_events(early=102.0, frames=[30, 60]))
    s = EventFollower(tmp_path).poll(now=106.0)
    assert s.press_frames == (30, 60) and s.fps == 60.0 and s.press_t0 == 102.0
    assert running_press(s, 102.2) == 0      # 12 frames in: the first press (30 frames)
    assert running_press(s, 102.9) == 1      # 54 frames in: the second
    assert running_press(s, 103.6) == 2      # 96 frames in: both done


def test_turn_early_without_or_with_bad_frames_has_no_running_press(tmp_path):
    _fps_doc(tmp_path)
    for i, frames in enumerate([None, [30], [30, "x"], [30, True], [30, -1], "30,60"]):
        d = tmp_path / str(i)
        d.mkdir()
        shutil.copy(tmp_path / "progress.json", d / "progress.json")
        _ev(d / "events.jsonl", *_turn_events(early=102.0, frames=frames))
        s = EventFollower(d).poll(now=103.0)
        assert s.press_frames == () and running_press(s, 102.5) is None, frames


def test_no_fps_means_no_running_press(tmp_path):
    _ev(tmp_path / "events.jsonl", *_turn_events(early=102.0, frames=[30, 60]))
    s = EventFollower(tmp_path).poll(now=106.0)
    assert s.fps is None and running_press(s, 102.2) is None


def test_screenshot_kept_at_turn_start_for_its_decision(tmp_path):
    _ev(tmp_path / "events.jsonl", {"t": 100.0, "kind": "turn_start"})
    f = EventFollower(tmp_path)
    frame = np.full((144, 160, 3), 77, np.uint8)
    f.poll(now=100.2, frame=frame)
    _ev(tmp_path / "events.jsonl", {"t": 104.0, "kind": "turn", "thought": "T", "buttons": ["A"]})
    s = f.poll(now=104.5, frame=np.zeros((144, 160, 3), np.uint8))
    w, h, raw = s.decision_shot
    assert (w, h) == (160, 144) and raw[:3] == bytes([77, 77, 77])


def test_old_turn_start_replayed_at_startup_keeps_no_screenshot(tmp_path):
    _ev(tmp_path / "events.jsonl", *_turn_events())
    s = EventFollower(tmp_path).poll(now=500.0, frame=np.zeros((144, 160, 3), np.uint8))
    assert s.decision_shot is None


def test_usual_latency_needs_five_turns(tmp_path):
    evs = []
    for k, lat in enumerate([4.0, 6.0, 6.0, 8.0]):
        evs += _turn_events(start=100.0 + 20 * k, end=100.0 + 20 * k + lat)
    _ev(tmp_path / "events.jsonl", *evs)
    f = EventFollower(tmp_path)
    assert f.poll(now=200.0).usual_s is None
    _ev(tmp_path / "events.jsonl", *_turn_events(start=200.0, end=230.0))
    assert f.poll(now=231.0).usual_s == (6, 30)


def _bezel_pixel(img):
    return tuple(img[28 + 1, 500])


def test_render_thinking_draws_tag_and_violet_edge_but_stuck_amber_wins():
    s = OverlayState(thought="T", turn_t=100.0, buttons=["A"], decision_start=95.0, thinking_since=110.0)
    layer = render_layer(s, 113.0)
    assert layer.tag is not None and _bezel_pixel(layer.img) == tuple(int(VIOLET[i:i + 2], 16) for i in (1, 3, 5))
    out = compose(layer.img, np.zeros((144, 160, 3), np.uint8))
    x, y, rgb, mask = layer.tag
    animate(out, layer, 113.0)
    assert (out[y:y + rgb.shape[0], x:x + rgb.shape[1]][mask] == rgb[mask]).all()
    stuck = render_layer(replace(s, stuck_since=112.0), 113.0)
    assert _bezel_pixel(stuck.img) == tuple(int(AMBER[i:i + 2], 16) for i in (1, 3, 5))


def test_render_decided_has_no_tag_and_survives_every_state():
    base = OverlayState(thought="T " * 80, turn_t=100.0, buttons=["A", "DOWN", "DOWN", "LEFT"] * 4,
                        decision_start=95.0, press_t0=100.0, press_frames=(16,) * 16, fps=60.0,
                        decision_shot=(160, 144, bytes(160 * 144 * 3)), usual_s=(6, 14), expect="something")
    for s in (base, replace(base, press_frames=()), replace(base, decision_shot=None), replace(base, turn_error="x"),
              replace(base, thought="", buttons=[]), replace(base, thinking_since=120.0, escalate_reason="stuck"),
              OverlayState()):
        for now in (100.1, 101.0, 130.0):
            layer = render_layer(s, now)
            assert (layer.tag is not None) == thinking_now(s)


def test_zero_size_frame_and_bad_shot_never_raise(tmp_path):
    from pimlo.overlay import _paste_shot, _shot
    assert _shot(np.zeros((0, 160, 3), np.uint8)) is None and _shot(np.zeros((144, 0, 3), np.uint8)) is None
    _ev(tmp_path / "events.jsonl", {"t": 100.0, "kind": "turn_start"})
    f = EventFollower(tmp_path)
    f.poll(now=100.1, frame=np.zeros((0, 0, 3), np.uint8))
    _ev(tmp_path / "events.jsonl", {"t": 101.0, "kind": "turn", "thought": "T", "buttons": ["A"]})
    assert f.poll(now=101.5).decision_shot is None
    img = Image.new("RGB", (100, 100))
    assert _paste_shot(img, (0, 0, b""), 0, 0, 50) == 0 and _paste_shot(img, (4, 4, b"x"), 0, 0, 50) == 0
    for shot in ((0, 0, b""), (160, 0, b""), (4, 4, b"short")):
        render_layer(OverlayState(thought="T", turn_t=100.0, decision_start=99.0, decision_shot=shot), 101.0)
        render_layer(OverlayState(thought="T", turn_t=100.0, decision_start=99.0, decision_shot=shot,
                                  thinking_since=100.5), 101.0)


def test_turn_with_other_buttons_drops_early_frames(tmp_path):
    _fps_doc(tmp_path)
    _ev(tmp_path / "events.jsonl", {"t": 100.0, "kind": "turn_start"},
        {"t": 102.0, "kind": "turn_early", "thought": "T", "buttons": ["A", "B"], "frames": [30, 30]},
        {"t": 105.0, "kind": "turn", "thought": "T", "buttons": ["B", "A"]})
    s = EventFollower(tmp_path).poll(now=106.0)
    assert s.press_frames == () and running_press(s, 102.2) is None


def test_pause_mid_presses_shows_no_press_state_then_none_after_resume(tmp_path):
    _fps_doc(tmp_path, 60.0)
    _ev(tmp_path / "events.jsonl", *_turn_events(early=102.0, end=105.0, frames=[60, 60]),
        {"t": 102.1, "kind": "paused"})
    f = EventFollower(tmp_path)
    s = f.poll(now=104.0)
    assert s.status == "paused" and running_press(s, 104.0) is None
    _ev(tmp_path / "events.jsonl", {"t": 110.0, "kind": "resumed_play"})
    s = f.poll(now=110.5)  # the bot cleared the queue at the pause: those presses never ran
    assert s.status == "" and s.press_frames == () and running_press(s, 110.5) is None


def test_pause_after_presses_finished_keeps_them_done(tmp_path):
    _fps_doc(tmp_path, 60.0)
    _ev(tmp_path / "events.jsonl", *_turn_events(early=102.0, end=105.0, frames=[30, 30]),
        {"t": 106.0, "kind": "paused"})
    f = EventFollower(tmp_path)
    assert running_press(f.poll(now=107.0), 107.0) is None  # paused: no press state at all
    _ev(tmp_path / "events.jsonl", {"t": 110.0, "kind": "resumed_play"})
    assert running_press(f.poll(now=110.5), 110.5) == 2  # done before the pause: still done


def test_hour_bins_count_turns_stuck_and_escalations_per_five_minutes(tmp_path):
    now = 10_000.0
    _ev(tmp_path / "events.jsonl", {"t": now - 4000, "kind": "turn"}, {"t": now - 3500, "kind": "turn"},
        {"t": now - 10, "kind": "turn"}, {"t": now - 20, "kind": "turn"}, {"t": now - 400, "kind": "stuck"},
        {"t": now - 3590, "kind": "escalate"})
    turns, stuck, esc = EventFollower(tmp_path).poll(now=now).hour_bins
    assert len(turns) == 12 and turns[-1] == 2 and turns[0] == 1 and sum(turns) == 3  # the 4000 s old one is out
    assert stuck[-2] == 1 and sum(stuck) == 1 and esc[0] == 1


def test_the_player_lane_draws_the_bubble_and_returns_its_bottom():
    from pimlo.overlay import LANES, Layer
    img = Image.new("RGB", (1920, 1080))
    s = OverlayState(thought="T", turn_t=100.0, buttons=["A"], decision_start=95.0, thinking_since=110.0)
    bottoms = [lane(img, s, 113.0, Layer(img=None), 136) for lane in LANES]
    assert bottoms == [448]  # one lane today; the goal starts 30 px below it
    assert np.array(img)[150, 1500].tolist() == [int(VIOLET_BG[i:i + 2], 16) for i in (1, 3, 5)]  # thinking bubble


def test_old_bar_events_are_dropped_as_the_hour_moves_on(tmp_path):
    now = 100_000.0
    _ev(tmp_path / "events.jsonl", *[{"t": now - 7200 + k, "kind": "turn"} for k in range(300)],
        {"t": now - 60, "kind": "turn"}, {"t": now - 30, "kind": "stuck"})
    f = EventFollower(tmp_path)
    s = f.poll(now=now)
    assert sum(s.hour_bins[0]) == 1 and len(f._hour["turn"]) == 1 and len(f._hour["stuck"]) == 1
    assert sum(f.poll(now=now + 3600).hour_bins[0]) == 0 and len(f._hour["turn"]) == 0


def test_bars_survive_a_rotation_of_the_events_file(tmp_path):
    now = 100_000.0
    _ev(tmp_path / "events.jsonl.1", {"t": now - 5000, "kind": "turn"}, {"t": now - 600, "kind": "turn"},
        {"t": now - 300, "kind": "escalate"}, {"t": now - 200, "kind": "look"})  # "look" is the old name of turn
    (tmp_path / "events.jsonl.1").open("a").write("not json\n")
    _ev(tmp_path / "events.jsonl", {"t": now - 10, "kind": "turn"})
    turns, _stuck, esc = EventFollower(tmp_path).poll(now=now).hour_bins
    assert sum(turns) == 3 and sum(esc) == 1


def test_counter_strip_returns_when_the_toast_ends(tmp_path, monkeypatch):
    import pimlo.overlay as ov
    _ev(tmp_path / "events.jsonl", {"t": 1000.0, "kind": "operator", "text": "go up"})
    f = EventFollower(tmp_path)
    labels = []
    real = ov._spaced
    monkeypatch.setattr(ov, "_spaced", lambda d, xy, text, *a, **k: labels.append(text) or real(d, xy, text, *a, **k))
    render_layer(f.poll(now=1005.0), 1005.0)
    assert "PLAY TIME" not in labels  # the toast holds the strip
    labels.clear()
    s = f.poll(now=1000.0 + 31)
    assert s.toast is None
    render_layer(s, 1031.0)
    assert "PLAY TIME" in labels
