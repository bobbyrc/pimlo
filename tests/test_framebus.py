import multiprocessing as mp
import time

import numpy as np
import pytest

from pimlo.framebus import FrameBus

H, W = 144, 160
N_FRAMES = 200


def _writer_proc(path, n, ready):
    bus = FrameBus(path, create=True)
    ready.set()
    for i in range(n):
        bus.write(np.full((H, W, 3), i + 1, dtype=np.uint8))
    bus.close()


def test_round_trip(tmp_path):
    path = tmp_path / "bus.bin"
    writer = FrameBus(path, create=True)
    frame = np.random.default_rng(0).integers(0, 256, (H, W, 3), dtype=np.uint8)
    writer.write(frame)
    seq, got = writer.read()
    assert seq == 2
    assert got.shape == (H, W, 3)
    assert np.array_equal(got, frame)
    writer.close()


def test_read_before_write_returns_none(tmp_path):
    bus = FrameBus(tmp_path / "bus.bin", create=True)
    assert bus.read() == (0, None)
    bus.close()


def test_frame_too_big_raises(tmp_path):
    bus = FrameBus(tmp_path / "bus.bin", create=True)
    with pytest.raises(ValueError):
        bus.write(np.zeros((FrameBus.MAX_H + 1, 10, 3), dtype=np.uint8))
    with pytest.raises(ValueError):
        bus.write(np.zeros((10, FrameBus.MAX_W + 1, 3), dtype=np.uint8))
    bus.close()


def test_reader_sees_writer_frames(tmp_path):
    path = tmp_path / "bus.bin"
    writer = FrameBus(path, create=True)
    reader = FrameBus(path, create=False)
    a = np.full((H, W, 3), 7, dtype=np.uint8)
    b = np.full((H, W, 3), 9, dtype=np.uint8)
    writer.write(a)
    seq1, got1 = reader.read()
    writer.write(b)
    seq2, got2 = reader.read()
    assert seq1 == 2 and np.array_equal(got1, a)
    assert seq2 == 4 and seq2 > seq1 and np.array_equal(got2, b)
    # read() returns a copy, so mutating it must not change the bus
    got2[:] = 0
    assert np.array_equal(reader.read()[1], b)
    reader.close()
    writer.close()


def test_concurrent_writer_process_never_tears(tmp_path):
    path = tmp_path / "bus.bin"
    ctx = mp.get_context("spawn")
    ready = ctx.Event()
    proc = ctx.Process(target=_writer_proc, args=(path, N_FRAMES, ready))
    proc.start()
    try:
        assert ready.wait(timeout=5), "writer process did not create the bus"
        reader = FrameBus(path, create=False)
        deadline = time.monotonic() + 8
        last_seq = 0
        seen = 0
        while time.monotonic() < deadline:
            seq, frame = reader.read()
            assert seq >= last_seq
            last_seq = seq
            if frame is not None:
                seen += 1
                assert frame.shape == (H, W, 3)
                assert frame.min() == frame.max(), "torn frame: two values in one frame"
            if seq == 2 * N_FRAMES:
                break
        assert last_seq == 2 * N_FRAMES
        assert seen > 0
        reader.close()
        proc.join(timeout=5)
        assert proc.exitcode == 0
    finally:
        if proc.is_alive():
            proc.terminate()
            proc.join()


def test_second_writer_does_not_truncate_under_reader(tmp_path, monkeypatch):
    from pimlo import framebus

    path = tmp_path / "bus.bin"
    first = FrameBus(path, create=True)
    first.write(np.full((H, W, 3), 5, dtype=np.uint8))
    reader = FrameBus(path, create=False)
    assert reader.read()[0] == 2

    truncs = []
    real = framebus.os.ftruncate
    monkeypatch.setattr(framebus.os, "ftruncate", lambda fd, n: truncs.append(n) or real(fd, n))
    second = FrameBus(path, create=True)
    assert truncs == [] and path.stat().st_size == FrameBus._SIZE

    # the existing mapping stays valid and sees the reset header, never a stale frame
    seq, frame = reader.read()
    assert (seq, frame) == (0, None)
    second.write(np.full((H, W, 3), 9, dtype=np.uint8))
    assert reader.read()[0] == 2
    reader.close()
    second.close()
    first.close()


def test_empty_frame_is_not_published(tmp_path):
    bus = FrameBus(tmp_path / "bus.bin", create=True)
    frame = np.full((H, W, 3), 5, dtype=np.uint8)
    bus.write(frame)
    bus.write(np.zeros((0, 0, 3), dtype=np.uint8))
    seq, got = bus.read()
    assert seq == 2
    assert np.array_equal(got, frame)
    bus.close()


def test_seq_counts_writes_and_is_zero_before_any_write(tmp_path):
    path = tmp_path / "bus.bin"
    writer = FrameBus(path, create=True)
    reader = FrameBus(path, create=False)
    assert writer.seq() == 0 and reader.seq() == 0
    writer.write(np.full((H, W, 3), 1, dtype=np.uint8))
    assert reader.seq() == 2
    writer.write(np.full((H, W, 3), 2, dtype=np.uint8))
    assert reader.seq() == 4
    reader.close()
    writer.close()
