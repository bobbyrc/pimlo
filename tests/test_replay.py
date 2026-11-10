"""pimlo.replay: reading the run's events and the turn archive, and the CLI output.

Fixture files are written by hand with json and gzip; everything lives under tmp_path."""

import base64
import calendar
import gzip
import json
import os
from datetime import datetime

from pimlo.replay import (Turn, build_turns, history_dirs, iter_events, iter_records,
                          iter_turns, link, main, parse_time)

T0 = calendar.timegm((2026, 11, 9, 3, 0, 0))  # 03:00:00 UTC, the start of segment hour 03
PNG = b"\x89PNG\r\n\x1a\n fake frame bytes"


def ev(t, kind, **fields):
    return {"t": t, "kind": kind, **fields}


def write_jsonl(path, objs):
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text("".join(json.dumps(o) + "\n" for o in objs), encoding="utf-8")


def write_gz(path, objs):
    path.parent.mkdir(parents=True, exist_ok=True)
    with gzip.open(path, "wt", encoding="utf-8") as f:
        for o in objs:
            f.write(json.dumps(o) + "\n")


def local(t):
    return datetime.fromtimestamp(t).strftime("%Y-%m-%d %H:%M:%S")


def hms(t):
    return datetime.fromtimestamp(t).strftime("%H:%M:%S.%f")[:-4]


def b64(data):
    return base64.b64encode(data).decode("ascii")


def record(t, user="user text", sha="sys1", text="SYSTEM TEXT", frame_png=None, answer=None,
           error=None, frame_sha="fr1"):
    frame = {"sha": frame_sha, "w": 4, "h": 2}
    if frame_png is not None:
        frame["png"] = b64(frame_png)
    return {"v": 1, "t": t, "model": "m1", "escalated": False,
            "system": {"sha": sha, "text": text}, "user": user, "frame": frame,
            "answer": answer, "latency_s": 1.5, "prompt_tokens": 10, "completion_tokens": 5,
            "error": error}


# iter_events

def test_iter_events_orders_and_skips_bad_lines(tmp_path):
    run = tmp_path / "run"
    hist = run / "history"
    write_gz(hist / "events-10.jsonl.gz", [ev(30.0, "turn")])
    write_gz(hist / "events-9.jsonl.gz", [ev(10.0, "turn_start"), ev(20.0, "turn")])
    write_jsonl(run / "events.jsonl.1", [ev(40.0, "stuck")])
    (run / "events.jsonl").write_text(
        "not json\n" + json.dumps([1, 2]) + "\n" + json.dumps({"t": "5", "kind": "x"}) + "\n"
        + json.dumps({"t": True, "kind": "x"}) + "\n" + json.dumps({"kind": "x"}) + "\n"
        + json.dumps(ev(50.0, "look_start")) + "\n" + json.dumps(ev(51.0, "look")) + "\n"
        + json.dumps(ev(52.0, "look_failed")) + "\n" + json.dumps(ev(53.0, "look_discarded"))
        + "\n", encoding="utf-8")

    got = [(e["t"], e["kind"]) for e in iter_events(run, [hist])]

    assert got == [(10.0, "turn_start"), (20.0, "turn"), (30.0, "turn"), (40.0, "stuck"),
                   (50.0, "turn_start"), (51.0, "turn"), (52.0, "turn_failed"),
                   (53.0, "turn_discarded")]


def test_iter_events_drops_archive_copy_of_rotated_file(tmp_path):
    # A crash after gzipping .1 into events-100 but before .1 was removed leaves both.
    run = tmp_path / "run"
    hist = run / "history"
    rotated = [ev(100.3, "turn_start"), ev(100.9, "turn"), ev(101.5, "stuck")]
    write_gz(hist / "events-100.jsonl.gz", rotated)
    write_jsonl(run / "events.jsonl.1", rotated)
    write_jsonl(run / "events.jsonl", [ev(102.0, "turn_start")])

    got = [e["t"] for e in iter_events(run, [hist])]

    assert got == [100.3, 100.9, 101.5, 102.0]


def test_iter_events_keeps_older_archives(tmp_path):
    run = tmp_path / "run"
    hist = run / "history"
    write_gz(hist / "events-50.jsonl.gz", [ev(50.2, "turn_start")])
    rotated = [ev(100.3, "turn_start"), ev(100.9, "turn")]
    write_gz(hist / "events-100.jsonl.gz", rotated)
    write_jsonl(run / "events.jsonl.1", rotated)

    got = [e["t"] for e in iter_events(run, [hist])]

    assert got == [50.2, 100.3, 100.9]


def test_iter_events_never_drops_live_events_out_of_order(tmp_path):
    # The clock stepped back: the live log's first event is older than .1's last one.
    run = tmp_path / "run"
    write_jsonl(run / "events.jsonl.1", [ev(200.0, "turn_start"), ev(210.0, "turn")])
    write_jsonl(run / "events.jsonl", [ev(205.0, "stuck"), ev(215.0, "turn_start")])

    assert [e["t"] for e in iter_events(run, [])] == [200.0, 210.0, 205.0, 215.0]


def test_iter_events_truncated_gzip_ends_that_file_quietly(tmp_path):
    run = tmp_path / "run"
    hist = run / "history"
    raw = gzip.compress("".join(json.dumps(ev(float(i), "stuck")) + "\n"
                                for i in range(1, 500)).encode())
    hist.mkdir(parents=True)
    (hist / "events-1.jsonl.gz").write_bytes(raw[: len(raw) // 2])
    write_jsonl(run / "events.jsonl", [ev(1000.0, "turn_start")])

    events = list(iter_events(run, [hist]))

    assert events[-1]["kind"] == "turn_start"


def test_history_dirs(tmp_path):
    run = tmp_path / "pimlo-run"
    run.mkdir()
    root = tmp_path / "archive"
    assert history_dirs(run, None) == []
    (run / "history").mkdir()
    assert history_dirs(run, None) == [run / "history"]
    (root / "pimlo-run").mkdir(parents=True)
    assert history_dirs(run, root) == [run / "history", root / "pimlo-run"]
    assert history_dirs(run, tmp_path / "missing") == [run / "history"]


def test_history_dirs_drops_duplicates(tmp_path):
    run = tmp_path / "pimlo-run"
    (run / "history").mkdir(parents=True)
    root = tmp_path / "archive"
    root.mkdir()
    os.symlink(run / "history", root / "pimlo-run")
    assert history_dirs(run, root) == [run / "history"]


def test_iter_events_reads_archive_under_root(tmp_path):
    run = tmp_path / "pimlo-run"
    run.mkdir()
    root = tmp_path / "archive"
    write_gz(root / "pimlo-run" / "events-3.jsonl.gz", [ev(5.0, "turn_start")])
    dirs = history_dirs(run, root)
    assert [e["kind"] for e in iter_events(run, dirs)] == ["turn_start"]


# build_turns

def test_build_turns_attaches_pending_events_and_numbers_turns():
    events = [
        ev(1, "stuck"), ev(2, "escalate", reason="stuck"),
        ev(3, "turn_start", model="m1", escalated=True),
        ev(4, "turn", buttons=["A"], thought="a"),
        ev(5, "fast"),  # after the end: waits for the next turn
        ev(6, "turn_start", model="m2", escalated=False),
        ev(7, "fast"),
        ev(8, "turn_failed", error="boom"),
        ev(9, "reply"),
        ev(10, "turn_start", model="m3", escalated=False),
        ev(11, "handback"),  # a turn with no end keeps collecting
    ]

    turns = build_turns(events)

    assert [tu.n for tu in turns] == [1, 2, 3]
    assert [e["kind"] for e in turns[0].events] == ["stuck", "escalate", "turn_start", "turn"]
    assert turns[0].end["kind"] == "turn"
    assert [e["t"] for e in turns[1].events] == [5, 6, 7, 8]
    assert turns[1].end["kind"] == "turn_failed"
    assert [e["t"] for e in turns[2].events] == [9, 10, 11]
    assert turns[2].end is None
    assert turns[2].t == 10 and turns[2].start["model"] == "m3"


# iter_records and link

def test_iter_records_fills_repeated_system_text_and_frame_png(tmp_path):
    d = tmp_path / "history"
    write_jsonl(d / "turns-20261109-03.jsonl", [
        record(T0 + 11, user="first", frame_png=PNG),
        {**record(T0 + 12, user="second"), "system": {"sha": "sys1"},
         "frame": {"sha": "fr1", "w": 4, "h": 2}},
    ])
    with open(d / "turns-20261109-03.jsonl", "a", encoding="utf-8") as f:
        f.write("{broken\n")

    first, second = list(iter_records([d]))

    assert first["system"]["text"] == "SYSTEM TEXT"
    assert second["system"] == {"sha": "sys1", "text": "SYSTEM TEXT"}
    assert second["frame"]["png"] == b64(PNG)


def test_iter_records_prefers_gz_segment(tmp_path):
    d1 = tmp_path / "one"
    d2 = tmp_path / "two"
    write_jsonl(d1 / "turns-20261109-04.jsonl", [record(T0 + 3601, user="raw")])
    write_gz(d2 / "turns-20261109-04.jsonl.gz", [record(T0 + 3601, user="gz")])
    assert [r["user"] for r in iter_records([d1, d2])] == ["gz"]


def test_link_matches_each_record_to_latest_turn_start_at_or_before_it():
    turns = [Turn(n=1, t=10.0, start={}, events=[], end=None),
             Turn(n=2, t=100.0, start={}, events=[], end=None)]
    recs = [{"t": 5.0, "user": "before"}, {"t": 11.0, "user": "first"},
            {"t": 12.0, "user": "second"}, {"t": 101.0, "user": "third"}]
    assert link(turns, recs) == {1: recs[1], 2: recs[3]}


def test_iter_records_reads_run_and_root_dirs(tmp_path):
    run = tmp_path / "pimlo-run"
    run.mkdir()
    root = tmp_path / "archive"
    write_jsonl(run / "history" / "turns-20261109-03.jsonl", [record(T0 + 11, user="in run")])
    write_jsonl(root / "pimlo-run" / "turns-20261109-04.jsonl",
                [record(T0 + 3611, user="under root")])
    turns = build_turns([ev(T0 + 10, "turn_start"), ev(T0 + 3610, "turn_start")])

    linked = link(turns, iter_records(history_dirs(run, root)))

    assert linked[1]["user"] == "in run"
    assert linked[2]["user"] == "under root"


# main

def setup_run(tmp_path):
    """Four turns in hour 03 UTC. Turns 1-3 have records; turn 4 never finished."""
    run = tmp_path / "pimlo-run"
    root = tmp_path / "archive"
    write_jsonl(run / "events.jsonl", [
        ev(T0 + 10, "turn_start", model="m1", escalated=False),
        ev(T0 + 20, "turn", buttons=["A"], thought="press A", model="m1", expect="",
           notebook_ops=[], goal="", latency_s=1.0, problems=[]),
        ev(T0 + 99, "stuck", reason="no change"),
        ev(T0 + 100, "turn_start", model="m2", escalated=True),
        ev(T0 + 110, "turn", buttons=["DOWN", "A"], thought="go down\nnow", model="m2",
           expect="", notebook_ops=[], goal="", latency_s=2.0, problems=[]),
        ev(T0 + 200, "turn_start", model="m1", escalated=False),
        ev(T0 + 210, "turn_failed", error="boom"),
        ev(T0 + 300, "turn_start", model="m1", escalated=False),
    ])
    write_jsonl(root / "pimlo-run" / "turns-20261109-03.jsonl", [
        record(T0 + 11, user="prompt one", answer={"thought": "press A"}, frame_png=PNG),
        record(T0 + 101, user="prompt two", answer={"thought": "go down", "buttons": ["DOWN", "A"]},
               frame_png=PNG),
        record(T0 + 201, user="prompt three", error="boom", frame_sha="fr3"),
    ])
    return run, root


def test_turn_shows_prompt_answer_and_events(tmp_path, capsys):
    run, root = setup_run(tmp_path)

    assert main([str(run), "--history-dir", str(root), "--turn", "2"]) == 0

    out = capsys.readouterr().out
    lines = out.splitlines()
    assert lines[0] == f"turn 2 at {local(T0 + 100)}  model m2  escalated yes"
    assert lines[1] == "events:"
    assert f"  {hms(T0 + 99)} stuck " + json.dumps({"reason": "no change"}) in lines
    assert f"  {hms(T0 + 100)} turn_start " + json.dumps(
        {"model": "m2", "escalated": True}) in lines
    assert lines[lines.index("user prompt:") + 1] == "prompt two"
    assert '"thought": "go down"' in out
    assert "system prompt: sha sys1, 11 characters" in lines
    assert "frame: 4x2 sha fr1" in lines
    assert "SYSTEM TEXT" not in out


def test_system_flag_prints_system_text(tmp_path, capsys):
    run, root = setup_run(tmp_path)
    assert main([str(run), "--history-dir", str(root), "--turn", "2", "--system"]) == 0
    assert "\nSYSTEM TEXT\n" in capsys.readouterr().out


def test_at_picks_last_turn_started_before_time(tmp_path, capsys):
    run, root = setup_run(tmp_path)
    at = datetime.fromtimestamp(T0 + 101).isoformat()

    assert main([str(run), "--history-dir", str(root), "--at", at]) == 0

    assert capsys.readouterr().out.startswith(f"turn 2 at {local(T0 + 100)}")


def test_at_before_first_turn_returns_1(tmp_path, capsys):
    run, root = setup_run(tmp_path)
    at = datetime.fromtimestamp(T0 + 1).isoformat()
    assert main([str(run), "--history-dir", str(root), "--at", at]) == 1
    assert "no turn" in capsys.readouterr().err


def test_list_prints_one_line_per_turn(tmp_path, capsys):
    run, root = setup_run(tmp_path)

    assert main([str(run), "--history-dir", str(root), "--list"]) == 0

    assert capsys.readouterr().out.splitlines() == [
        f"{1:>6}  {local(T0 + 10)}  A  press A",
        f"{2:>6}  {local(T0 + 100)}  DOWN A  go down now",
        f"{3:>6}  {local(T0 + 200)}  failed: boom",
        f"{4:>6}  {local(T0 + 300)}  unfinished",
    ]


def test_list_from_to_filters(tmp_path, capsys):
    run, root = setup_run(tmp_path)
    argv = [str(run), "--history-dir", str(root), "--list",
            "--from", datetime.fromtimestamp(T0 + 50).isoformat(),
            "--to", datetime.fromtimestamp(T0 + 150).isoformat()]

    assert main(argv) == 0

    assert capsys.readouterr().out.splitlines() == [
        f"{2:>6}  {local(T0 + 100)}  DOWN A  go down now"]


def test_png_writes_exact_decoded_bytes(tmp_path, capsys):
    run, root = setup_run(tmp_path)
    out_png = tmp_path / "out.png"

    assert main([str(run), "--history-dir", str(root), "--turn", "2",
                 "--png", str(out_png)]) == 0

    assert out_png.read_bytes() == PNG
    assert f"frame written to {out_png}" in capsys.readouterr().out


def test_png_without_frame_returns_1(tmp_path, capsys):
    run, root = setup_run(tmp_path)
    out_png = tmp_path / "x.png"

    assert main([str(run), "--history-dir", str(root), "--turn", "3",
                 "--png", str(out_png)]) == 1

    assert "no frame for turn 3" in capsys.readouterr().err
    assert not out_png.exists()


def test_turn_without_record_did_not_finish(tmp_path, capsys):
    run, root = setup_run(tmp_path)

    assert main([str(run), "--history-dir", str(root), "--turn", "4"]) == 0

    assert ("no record: the turn's call did not finish, or the archive was unavailable"
            in capsys.readouterr().out)


def test_turn_older_than_oldest_segment_is_pruned(tmp_path, capsys):
    run = tmp_path / "pimlo-run"
    root = tmp_path / "archive"
    write_jsonl(run / "events.jsonl", [
        ev(T0 + 10, "turn_start", model="m1", escalated=False),
        ev(T0 + 7210, "turn_start", model="m1", escalated=False),
    ])
    write_jsonl(root / "pimlo-run" / "turns-20261109-05.jsonl", [record(T0 + 7211)])

    assert main([str(run), "--history-dir", str(root), "--turn", "1"]) == 0

    assert ("no record: pruned (older than the archive's oldest hour)"
            in capsys.readouterr().out)


def test_no_archive_at_all(tmp_path, capsys):
    run = tmp_path / "pimlo-run"
    write_jsonl(run / "events.jsonl", [ev(T0 + 10, "turn_start", model="m1", escalated=False)])

    assert main([str(run), "--history-dir", str(tmp_path / "none"), "--turn", "1"]) == 0

    assert "no record: no turn archive found" in capsys.readouterr().out


def test_turn_out_of_range_returns_1(tmp_path, capsys):
    run, root = setup_run(tmp_path)

    assert main([str(run), "--history-dir", str(root), "--turn", "99"]) == 1

    assert "no turn 99 (the run has 4 turns)" in capsys.readouterr().err


def test_run_dir_must_be_a_directory(tmp_path, capsys):
    assert main([str(tmp_path / "nope"), "--list"]) == 1
    assert "not a directory" in capsys.readouterr().err


def test_default_root_comes_from_env(tmp_path, capsys, monkeypatch):
    run = tmp_path / "pimlo-run"
    root = tmp_path / "env-archive"
    write_jsonl(run / "events.jsonl", [ev(T0 + 10, "turn_start", model="m1", escalated=False)])
    write_jsonl(root / "pimlo-run" / "turns-20261109-03.jsonl",
                [record(T0 + 11, user="from env")])
    monkeypatch.setenv("PIMLO_HISTORY_DIR", str(root))

    assert main([str(run), "--turn", "1"]) == 0

    assert "from env" in capsys.readouterr().out


def test_parse_time_reads_naive_iso_as_local(tmp_path):
    assert parse_time("2026-11-09T03:01:40") == datetime(2026, 11, 9, 3, 1, 40).timestamp()


def test_iter_turns_is_lazy():
    consumed = []

    def feed():
        for e in [ev(1, "turn_start"), ev(2, "turn"), ev(3, "turn_start"), ev(4, "turn"),
                  ev(5, "turn_start")]:
            consumed.append(e["t"])
            yield e

    gen = iter_turns(feed())
    first = next(gen)

    assert first.n == 1 and first.end["t"] == 2
    assert consumed == [1, 2, 3]  # turn 1 is yielded once turn 2's start arrives, not later
    assert [tu.n for tu in gen] == [2, 3]
    assert consumed == [1, 2, 3, 4, 5]


def test_iter_records_reads_only_the_named_segments(tmp_path):
    d = tmp_path / "history"
    write_jsonl(d / "turns-20261109-03.jsonl", [record(T0 + 11, user="hour three")])
    write_jsonl(d / "turns-20261109-04.jsonl", [record(T0 + 3611, user="hour four")])

    assert [r["user"] for r in iter_records([d], {"turns-20261109-04.jsonl"})] == ["hour four"]


def test_turn_record_found_in_next_hours_segment(tmp_path, capsys):
    run = tmp_path / "pimlo-run"
    root = tmp_path / "archive"
    start = calendar.timegm((2026, 11, 9, 3, 59, 59)) + 0.5  # 03:59:59.5 UTC
    write_jsonl(run / "events.jsonl", [ev(start, "turn_start", model="m1", escalated=False)])
    write_jsonl(root / "pimlo-run" / "turns-20261109-04.jsonl",
                [record(calendar.timegm((2026, 11, 9, 4, 0, 0)) + 0.2, user="next hour")])

    assert main([str(run), "--history-dir", str(root), "--turn", "1"]) == 0

    assert "user prompt:\nnext hour" in capsys.readouterr().out


def test_record_after_the_next_turn_start_is_not_shown(tmp_path, capsys):
    run, root = setup_run(tmp_path)  # turn 2's record (T0+101) lies after turn 1's successor
    write_jsonl(run / "events.jsonl", [
        ev(T0 + 10, "turn_start", model="m1", escalated=False),
        ev(T0 + 100, "turn_start", model="m2", escalated=False),
    ])
    write_jsonl(root / "pimlo-run" / "turns-20261109-03.jsonl",
                [record(T0 + 101, user="prompt two")])

    assert main([str(run), "--history-dir", str(root), "--turn", "1"]) == 0

    out = capsys.readouterr().out
    assert "prompt two" not in out
    assert "no record: the turn's call did not finish" in out


def test_turn_round_trip_through_real_writer(tmp_path, capsys, monkeypatch):
    import numpy as np
    from PIL import Image

    from pimlo.history import HistoryArchive

    monkeypatch.delenv("PIMLO_HISTORY_DIR", raising=False)
    run = tmp_path / "pimlo-run"
    write_jsonl(run / "events.jsonl", [
        ev(T0 + 10, "turn_start", model="m1", escalated=False),
        ev(T0 + 20, "turn", buttons=["A"], thought="press A", model="m1", expect="",
           notebook_ops=[], goal="", latency_s=1.0, problems=[]),
        ev(T0 + 100, "turn_start", model="m1", escalated=False),
        ev(T0 + 110, "turn", buttons=["B"], thought="press B", model="m1", expect="",
           notebook_ops=[], goal="", latency_s=1.0, problems=[]),
    ])
    frame = (np.arange(160 * 144 * 3) % 251).astype(np.uint8).reshape(160, 144, 3)
    archive = HistoryArchive(run)
    for t, user, thought in [(T0 + 10.5, "prompt one", "press A"),
                             (T0 + 100.5, "prompt two", "press B")]:
        assert archive.append_turn(t=t, model="m1", escalated=False, system="SYS", user=user,
                                   frame=frame, answer={"thought": thought}, latency_s=1.0,
                                   prompt_tokens=1, completion_tokens=1, error=None) is None
    assert archive.flush()  # records are written on the archive's worker thread
    out_png = tmp_path / "out.png"

    assert main([str(run), "--turn", "2", "--png", str(out_png)]) == 0

    out = capsys.readouterr().out
    assert "user prompt:\nprompt two" in out
    assert '"thought": "press B"' in out
    assert "prompt one" not in out
    decoded = np.array(Image.open(out_png).convert("RGB"))
    assert np.array_equal(decoded, frame)
