import numpy as np
import pytest

from pimlo.motion import CELL_PX, MIN_PEAK, Move, MotionTracker, frame_shift

rng = np.random.default_rng(0)
big = rng.integers(0, 256, (400, 400, 3), dtype=np.uint8)
other = np.random.default_rng(1).integers(0, 256, (400, 400, 3), dtype=np.uint8)


def crop(x, y, img=big):
    return img[y : y + 144, x : x + 160]


@pytest.mark.parametrize("dx, dy", [(3, 0), (-2, 0), (0, 4), (0, -1), (5, -3), (16, 0), (0, -16)])
def test_frame_shift_recovers_motion(dx, dy):
    got = frame_shift(crop(100, 100), crop(100 + dx, 100 + dy))
    assert got is not None
    assert got[:2] == (dx, dy)
    assert got[2] > 0.3


def test_identical_frames_are_zero_motion_with_full_peak():
    assert frame_shift(crop(100, 100), crop(100, 100)) == (0, 0, 1.0)


@pytest.mark.parametrize("value", [0, 255])
def test_flat_frame_has_no_position(value):
    flat = np.full((144, 160, 3), value, dtype=np.uint8)
    assert frame_shift(flat, crop(100, 100)) is None
    assert frame_shift(crop(100, 100), flat) is None


def test_unrelated_textures_have_low_peak():
    unrelated = crop(100, 100, other)
    _, _, peak = frame_shift(crop(100, 100), unrelated)
    assert peak < MIN_PEAK


def test_static_overlay_does_not_change_the_shift():
    a = crop(100, 100).copy()
    b = crop(102, 100).copy()
    a[64:80, 72:88] = 255
    b[64:80, 72:88] = 255
    dx, dy, _ = frame_shift(a, b)
    assert (dx, dy) == (2, 0)


def test_different_shapes_give_zero_peak():
    a = crop(100, 100)
    assert frame_shift(a, a[:100]) == (0, 0, 0.0)


def test_cell_px_is_grid_cell_size():
    assert CELL_PX == 16


def test_tracker_accumulates_rightward_walk():
    t = MotionTracker()
    t.feed(crop(100, 100))
    for x in range(102, 117, 2):
        t.feed(crop(x, 100))
    assert t.take() == Move(16, 0, 16, False)
    assert t.take() == Move(0, 0, 0, False)


def test_tracker_back_and_forth_walks_but_nets_zero():
    t = MotionTracker()
    t.feed(crop(100, 100))
    for x in range(102, 117, 2):
        t.feed(crop(x, 100))
    for x in range(114, 99, -2):
        t.feed(crop(x, 100))
    assert t.take() == Move(0, 0, 32, False)


def test_tracker_cut_resets_and_flags():
    t = MotionTracker(stride=4)
    t.feed(crop(100, 100))
    for x in (102, 104, 106, 108):
        t.feed(crop(x, 100))
    for y in (100, 102, 104, 106):
        t.feed(crop(100, y, other))
    for y in (108, 110, 112, 114):
        t.feed(crop(100, y, other))
    assert t.take() == Move(0, 8, 8, True)


def test_tracker_stride_counts_one_pixel_steps():
    t = MotionTracker(stride=4)
    t.feed(crop(100, 100))
    for x in (101, 102, 103, 104):
        t.feed(crop(x, 100))
    assert t.take() == Move(4, 0, 4, False)


def test_tracker_take_flushes_partial_stride():
    t = MotionTracker(stride=4)
    t.feed(crop(100, 100))
    t.feed(crop(106, 100))
    assert t.take() == Move(6, 0, 6, False)
    assert t.take() == Move(0, 0, 0, False)


def test_tracker_stride_one_compares_every_frame():
    t = MotionTracker(stride=1)
    t.feed(crop(100, 100))
    for x in range(102, 117, 2):
        t.feed(crop(x, 100))
    assert t.take() == Move(16, 0, 16, False)


def test_tracker_skips_flat_frames():
    t = MotionTracker()
    t.feed(crop(100, 100))
    t.feed(np.zeros((144, 160, 3), dtype=np.uint8))
    t.feed(crop(104, 100))
    assert t.take() == Move(4, 0, 4, False)


def test_tracker_with_one_frame_has_no_movement():
    t = MotionTracker()
    t.feed(crop(100, 100))
    assert t.take() == Move(0, 0, 0, False)


def test_tracker_copies_frames():
    t = MotionTracker()
    a = crop(100, 100).copy()
    t.feed(a)
    a[:] = 0
    t.feed(crop(102, 100))
    assert t.take() == Move(2, 0, 2, False)
