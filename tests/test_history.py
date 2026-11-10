import base64
import calendar
import gzip
import hashlib
import io
import json
import os
import shutil
import time
from pathlib import Path

import numpy as np
from PIL import Image

from pimlo import history
from pimlo.history import HistoryArchive, frame_png, frame_sha, prune, thumbnail

T0 = calendar.timegm((2026, 11, 9, 10, 20, 0))  # 10:20 UTC
HOUR = 3600
DAY = 86400
KEYS = ["v", "t", "model", "escalated", "system", "user", "frame", "answer",
        "latency_s", "prompt_tokens", "completion_tokens", "error"]


def seg(t):
    return f"turns-{time.strftime('%Y%m%d-%H', time.gmtime(t))}.jsonl"


def sys_sha(text):
    return hashlib.sha256(text.encode("utf-8", "surrogatepass")).hexdigest()[:16]


def rgb_frame(seed=0, h=160, w=144):
    return np.random.default_rng(seed).integers(0, 256, (h, w, 3), dtype=np.uint8)


def few_colour_frame():
    colours = np.array([[0, 0, 0], [255, 0, 0], [0, 255, 0], [10, 20, 30]], dtype=np.uint8)
    return colours[np.random.default_rng(1).integers(0, 4, (160, 144))]


def turn(archive, t=T0, system="sys", user="hi", frame=None, answer=None):
    return archive.append_turn(t=t, model="m", escalated=False, system=system, user=user,
                               frame=frame, answer=answer, latency_s=None, prompt_tokens=None,
                               completion_tokens=None, error=None)


# --- frames ---

def test_thumbnail_keeps_rgb_of_rgba_and_small_frames_unchanged():
    rgba = np.zeros((160, 144, 4), dtype=np.uint8)
    rgba[..., 3] = 9
    t = thumbnail(rgba)
    assert t.shape == (160, 144, 3) and t.dtype == np.uint8


def test_png_few_colours_is_palette_and_lossless():
    f = few_colour_frame()
    im = Image.open(io.BytesIO(frame_png(f)))
    assert im.mode == "P"
    assert np.array_equal(np.asarray(im.convert("RGB")), f)


def test_png_many_colours_is_rgb_and_lossless():
    f = rgb_frame()
    im = Image.open(io.BytesIO(frame_png(f)))
    assert im.mode == "RGB"
    assert np.array_equal(np.asarray(im.convert("RGB")), f)


def test_big_frame_is_thumbnailed_by_step_three():
    f = rgb_frame(2, h=480, w=640)
    im = Image.open(io.BytesIO(frame_png(f)))
    assert im.size == (214, 160)
    assert np.array_equal(np.asarray(im.convert("RGB")), f[::3, ::3])


def test_frame_sha_is_stable_hex_and_content_based():
    a, b = rgb_frame(0), rgb_frame(1)
    s = frame_sha(a)
    assert len(s) == 16 and all(c in "0123456789abcdef" for c in s)
    assert s == frame_sha(a)
    assert s != frame_sha(b)
    assert s == hashlib.sha256(thumbnail(a).tobytes()).hexdigest()[:16]


# --- turn records ---

def test_two_turns_same_hour_store_system_and_frame_once(tmp_path):
    run = tmp_path / "run"
    run.mkdir()
    a = HistoryArchive(run)
    f = few_colour_frame()
    assert turn(a, frame=f, answer={"buttons": ["A"]}) is None
    assert turn(a, t=T0 + 60, frame=f, answer={"buttons": ["B"]}) is None

    path = run / "history" / seg(T0)
    lines = path.read_bytes().splitlines()
    assert len(lines) == 2
    r1, r2 = json.loads(lines[0]), json.loads(lines[1])
    assert list(r1) == KEYS and list(r2) == KEYS
    assert r1["v"] == 1 and r1["t"] == T0 and r1["model"] == "m" and r1["escalated"] is False
    assert r1["system"] == {"sha": sys_sha("sys"), "text": "sys"}
    assert list(r1["frame"]) == ["sha", "w", "h", "png"]
    assert r1["frame"]["sha"] == frame_sha(f)
    assert (r1["frame"]["w"], r1["frame"]["h"]) == (144, 160)
    png = Image.open(io.BytesIO(base64.b64decode(r1["frame"]["png"])))
    assert np.array_equal(np.asarray(png.convert("RGB")), f)
    assert r1["user"] == "hi" and r1["answer"] == {"buttons": ["A"]}
    assert r1["latency_s"] is None and r1["error"] is None
    assert r1["prompt_tokens"] is None and r1["completion_tokens"] is None

    assert r2["system"] == {"sha": sys_sha("sys")}
    assert r2["frame"] == {"sha": frame_sha(f), "w": 144, "h": 160}
    assert r2["answer"] == {"buttons": ["B"]}

    g = rgb_frame(3)
    assert turn(a, t=T0 + 120, frame=g) is None
    r3 = json.loads(path.read_bytes().splitlines()[2])
    assert "png" in r3["frame"] and r3["frame"]["sha"] == frame_sha(g)
    assert "text" not in r3["system"]


def test_hour_change_closes_previous_segment(tmp_path):
    run = tmp_path / "run"
    run.mkdir()
    hist = run / "history"
    a = HistoryArchive(run)
    turn(a, t=T0)
    raw1 = (hist / seg(T0)).read_bytes()
    turn(a, t=T0 + HOUR)
    assert not (hist / seg(T0)).exists()
    assert gzip.decompress((hist / (seg(T0) + ".gz")).read_bytes()) == raw1
    assert (hist / seg(T0 + HOUR)).exists()
    assert not (hist / (seg(T0 + HOUR) + ".gz")).exists()
    assert not list(hist.glob("*.tmp"))


def test_startup_closes_stale_segments_and_terminates_partial_line(tmp_path):
    run = tmp_path / "run"
    hist = run / "history"
    hist.mkdir(parents=True)
    old1, old2, old3 = T0 - 2 * DAY, T0 - 3 * DAY, T0 - 4 * DAY
    (hist / seg(old1)).write_bytes(b'{"t": 1}\n')
    (hist / seg(old2)).write_bytes(b'{"t": 2}\n')
    (hist / seg(old3)).write_bytes(b'{"t": 3}\n')
    gz3 = gzip.compress(b"keep me")
    (hist / (seg(old3) + ".gz")).write_bytes(gz3)
    cur = hist / seg(T0)
    cur.write_bytes(b'{"old": true}\n{"partial": ')

    turn(HistoryArchive(run), t=T0, user="new")

    for old in (old1, old2):
        assert not (hist / seg(old)).exists()
        assert (hist / (seg(old) + ".gz")).exists()
    assert gzip.decompress((hist / (seg(old1) + ".gz")).read_bytes()) == b'{"t": 1}\n'
    assert not (hist / seg(old3)).exists()
    assert (hist / (seg(old3) + ".gz")).read_bytes() == gz3

    lines = cur.read_bytes().split(b"\n")
    assert lines[0] == b'{"old": true}'
    assert lines[1] == b'{"partial": '
    assert json.loads(lines[2])["user"] == "new"
    assert lines[3] == b""


# --- prune ---

def test_prune_deletes_only_old_turn_gz_files(tmp_path):
    run = tmp_path / "run"
    hist = run / "history"
    hist.mkdir(parents=True)
    now = calendar.timegm((2026, 11, 9, 12, 0, 0))
    old91 = seg(now - 91 * DAY) + ".gz"
    old89 = seg(now - 89 * DAY) + ".gz"
    cur = seg(now) + ".gz"
    for name in (old91, old89, cur, "events-1.jsonl.gz", "notes.txt", seg(now - 91 * DAY)):
        (hist / name).write_bytes(b"x")
    (run / old91).write_bytes(b"outside")

    assert prune(hist, now, 90, current=seg(now)) == [old91]
    assert not (hist / old91).exists()
    assert (hist / old89).exists() and (hist / cur).exists()
    assert (hist / "events-1.jsonl.gz").exists() and (hist / "notes.txt").exists()
    assert (hist / seg(now - 91 * DAY)).exists()
    assert (run / old91).exists()

    # Retention 0 would delete the current hour's file, but `current` protects it.
    assert prune(hist, now + DAY, 0, current=seg(now)) == [old89]
    assert (hist / cur).exists()
    assert (hist / "events-1.jsonl.gz").exists() and (hist / "notes.txt").exists()


# --- events archive ---

def test_archive_events_none_without_rotated_file(tmp_path):
    run = tmp_path / "run"
    run.mkdir()
    assert HistoryArchive(run).archive_events() is None
    assert not (run / "history").exists()


def test_archive_events_gzips_rotated_file_once(tmp_path):
    run = tmp_path / "run"
    run.mkdir()
    src = run / "events.jsonl.1"
    body = b'{"t": 1794200000.7, "kind": "start"}\n{"t": 1794200001, "kind": "turn"}\n'
    src.write_bytes(body)
    a = HistoryArchive(run)
    assert a.archive_events() is None
    dest = run / "history" / "events-1794200000.jsonl.gz"
    assert gzip.decompress(dest.read_bytes()) == body
    assert src.read_bytes() == body
    mtime = dest.stat().st_mtime_ns
    assert a.archive_events() is None
    assert dest.stat().st_mtime_ns == mtime


def test_archive_events_named_from_mtime_when_first_line_is_bad(tmp_path):
    run = tmp_path / "run"
    run.mkdir()
    src = run / "events.jsonl.1"
    src.write_bytes(b"not json\n")
    os.utime(src, (1794300000, 1794300000))
    assert HistoryArchive(run).archive_events() is None
    assert (run / "history" / "events-1794300000.jsonl.gz").exists()


# --- root and mount points (drives under /Volumes) ---

def _drive(tmp_path, monkeypatch):
    """Fake mount table: the Data drive counts as mounted only while state["on"] is True."""
    volumes = tmp_path / "Volumes"
    drive = volumes / "Data"
    state = {"on": False}
    monkeypatch.setattr("pimlo.history.VOLUMES", volumes)
    monkeypatch.setattr(history.os.path, "ismount", lambda p: state["on"] and Path(p) == drive)
    return drive, state


def test_mounted_drive_creates_missing_history_dirs(tmp_path, monkeypatch):
    drive, state = _drive(tmp_path, monkeypatch)
    (drive / "pimlo").mkdir(parents=True)
    root = drive / "pimlo" / "history"
    run = tmp_path / "run-1"
    run.mkdir()
    state["on"] = True
    assert turn(HistoryArchive(run, root=root)) is None
    assert (root / "run-1" / seg(T0)).exists()


def test_second_run_gets_its_own_subdir_under_same_root(tmp_path, monkeypatch):
    drive, state = _drive(tmp_path, monkeypatch)
    root = drive / "pimlo" / "history"
    state["on"] = True
    run2 = tmp_path / "run-2"
    run2.mkdir()
    assert turn(HistoryArchive(run2, root=root)) is None
    assert (root / "run-2" / seg(T0)).exists()


def test_unmounted_drive_reports_once_creates_nothing_and_recovers(tmp_path, monkeypatch):
    drive, state = _drive(tmp_path, monkeypatch)
    drive.mkdir(parents=True)  # stale plain folder where the mount point should be
    root = drive / "pimlo" / "history"
    run = tmp_path / "run-1"
    run.mkdir()
    (run / "events.jsonl.1").write_bytes(b'{"t": 1}\n')
    a = HistoryArchive(run, root=root)

    msg = turn(a)
    assert isinstance(msg, str) and "not mounted" in msg
    assert turn(a) is None
    assert list(drive.iterdir()) == []
    assert a.archive_events() is None  # already failing: silent
    assert (run / "events.jsonl.1").read_bytes() == b'{"t": 1}\n'

    state["on"] = True  # drive comes back
    assert turn(a) is None
    assert (root / "run-1" / seg(T0)).exists()

    state["on"] = False  # and goes away again: one message
    assert isinstance(turn(a), str)
    assert turn(a) is None


def test_root_outside_volumes_is_created_with_parents(tmp_path, monkeypatch):
    monkeypatch.setattr("pimlo.history.VOLUMES", tmp_path / "Volumes")

    def no_check(p):
        raise AssertionError("ismount must not be consulted outside /Volumes")

    monkeypatch.setattr(history.os.path, "ismount", no_check)
    root = tmp_path / "plain" / "a" / "b"
    run = tmp_path / "run-1"
    run.mkdir()
    assert turn(HistoryArchive(run, root=root)) is None
    assert (root / "run-1" / seg(T0)).exists()


# --- never raise ---

def test_history_path_as_file_returns_message_never_raises(tmp_path):
    run = tmp_path / "run"
    run.mkdir()
    (run / "history").write_text("x")
    msg = turn(HistoryArchive(run))
    assert isinstance(msg, str)

    (run / "events.jsonl.1").write_bytes(b'{"t": 1}\n')
    assert isinstance(HistoryArchive(run).archive_events(), str)


def test_failed_write_mid_line_does_not_glue_next_record(tmp_path):
    run = tmp_path / "run"
    run.mkdir()
    a = HistoryArchive(run)
    turn(a, user="first")
    path = run / "history" / seg(T0)
    with open(path, "ab") as f:  # a write that died partway through a line
        f.write(b'{"v": 1, "t": 12')
    a._failing = True
    assert turn(a, user="second") is None
    last = path.read_bytes().splitlines()[-1]
    assert json.loads(last)["user"] == "second"


def test_lone_surrogate_in_user_text_round_trips(tmp_path):
    run = tmp_path / "run"
    run.mkdir()
    assert turn(HistoryArchive(run), user="bad \ud800 text") is None
    line = (run / "history" / seg(T0)).read_bytes().splitlines()[0]
    assert json.loads(line)["user"] == "bad \ud800 text"
