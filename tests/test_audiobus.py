import os

import numpy as np

from pimlo.audiobus import CAP, MAX_LAG_S, TARGET_LAG_S, AudioBus

RATE = 32768
TARGET = int(TARGET_LAG_S * RATE)  # 1638 frames
SIZE = 16 + CAP * 4


def frames(start: int, n: int) -> np.ndarray:
    """Stereo frames numbered start..start+n-1 (left = number, right = -number), mod 32000."""
    idx = (np.arange(start, start + n) % 32000).astype(np.int16)
    return np.stack([idx, -idx], axis=1)


def test_reader_starts_target_lag_behind_writer(tmp_path):
    path = tmp_path / "audio.bin"
    w = AudioBus(path, create=True, rate=RATE)
    r = AudioBus(path, create=False)
    w.write(frames(0, 3000))
    got = r.read(500)
    assert got.dtype == np.int16 and got.shape == (500, 2)
    assert np.array_equal(got, frames(3000 - TARGET, 500))
    assert r.rate == RATE


def test_underrun_pads_with_silence_then_plays_new_frames(tmp_path):
    path = tmp_path / "audio.bin"
    w = AudioBus(path, create=True, rate=RATE)
    r = AudioBus(path, create=False)
    w.write(frames(0, 3000))
    r.read(500)
    r.read(1138)  # consume up to frame 3000
    silence = r.read(100)
    assert silence.shape == (100, 2) and silence.dtype == np.int16 and not silence.any()
    w.write(frames(3000, 50))
    got = r.read(100)
    assert np.array_equal(got[:50], frames(3000, 50))
    assert not got[50:].any()


def test_reader_far_behind_skips_to_target_lag(tmp_path):
    path = tmp_path / "audio.bin"
    w = AudioBus(path, create=True, rate=RATE)
    r = AudioBus(path, create=False)
    w.write(frames(0, 3000))
    r.read(500)  # reader now at 1862
    w.write(frames(3000, 10000))  # more than MAX_LAG_S of audio behind the reader
    got = r.read(500)
    assert np.array_equal(got, frames(13000 - TARGET, 500))
    assert int(MAX_LAG_S * RATE) < 13000 - 1862


def test_data_across_ring_end_is_exact(tmp_path):
    path = tmp_path / "audio.bin"
    w = AudioBus(path, create=True, rate=RATE)
    r = AudioBus(path, create=False)
    r.read(1)  # empty ring: reader starts at 0
    written = 0
    while written < CAP - 10:  # keep the reader up to date so it never skips
        n = min(1000, CAP - 10 - written)
        w.write(frames(written, n))
        assert np.array_equal(r.read(n), frames(written, n))
        written += n
    w.write(frames(written, 30))  # this write and read cross the end of the ring
    assert np.array_equal(r.read(30), frames(CAP - 10, 30))


def test_writer_restart_resyncs_to_new_data(tmp_path):
    path = tmp_path / "audio.bin"
    w1 = AudioBus(path, create=True, rate=RATE)
    r = AudioBus(path, create=False)
    w1.write(frames(0, 3000))
    r.read(500)
    w1.close()
    w2 = AudioBus(path, create=True, rate=RATE)  # zeroes the header, keeps the file size
    assert os.path.getsize(path) == SIZE
    w2.write(frames(10000, 100))
    assert np.array_equal(r.read(100), frames(10000, 100))


def test_no_rate_reads_silence(tmp_path):
    path = tmp_path / "audio.bin"
    w = AudioBus(path, create=True)  # rate defaults to 0: no writer has set it
    w.write(frames(0, 1000))
    r = AudioBus(path, create=False)
    assert r.rate == 0
    got = r.read(100)
    assert got.shape == (100, 2) and got.dtype == np.int16 and not got.any()


def test_write_larger_than_ring_keeps_newest(tmp_path):
    path = tmp_path / "audio.bin"
    w = AudioBus(path, create=True, rate=RATE)
    w.write(frames(0, 5))  # offset the ring so the big write wraps
    w.write(frames(5, CAP + 100))
    r = AudioBus(path, create=False)
    assert np.array_equal(r.read(100), frames(CAP + 105 - TARGET, 100))
