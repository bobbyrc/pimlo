import numpy as np
import pytest

from pimlo.motion import (
    MIN_PEAK,
    WINDOW,
    Move,
    MotionSummary,
    MotionTracker,
    FixedRegion,
    Odometer,
    _cells,
    cells_text,
    change_regions,
    fixed_cells,
    frame_shift,
    prompt_line,
)

TEXTS = {
    "turn_motion": "Your view moved over your last {turns}: {net}, {walked} walked.",
    "turn_motion_cut": "The screen changed completely {ago} ago. Since then your view moved: {net}, {walked} walked.",
    "turn_motion_goal": "Since you set your goal {ago} ago: {net}, {walked} walked.",
    "turn_motion_since_cut": "Since the screen last changed completely {ago} ago: {net}, {walked} walked.",
}
P = 16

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


def test_blank_frame_between_scenes_is_a_complete_change():
    t = MotionTracker()
    t.feed(crop(100, 100))
    t.feed(np.zeros((144, 160, 3), dtype=np.uint8))
    t.feed(crop(104, 100))
    assert t.take() == Move(0, 0, 0, True)


def test_blank_frame_waits_for_an_informative_frame():
    t = MotionTracker()
    t.feed(crop(100, 100))
    t.feed(np.zeros((144, 160, 3), dtype=np.uint8))
    assert t.take() == Move(0, 0, 0, False)
    t.feed(crop(102, 100))
    assert t.take() == Move(0, 0, 0, True)


def test_flat_frame_before_any_informative_frame_is_not_a_cut():
    t = MotionTracker()
    t.feed(np.zeros((144, 160, 3), dtype=np.uint8))
    t.feed(crop(100, 100))
    t.feed(crop(104, 100))
    assert t.take() == Move(4, 0, 4, False)


def test_repeated_frames_are_skipped_and_do_not_change_the_motion():
    t = MotionTracker()
    t.feed(crop(100, 100))
    for _ in range(10):
        t.feed(crop(100, 100))
    t.feed(crop(102, 100))
    assert t.take() == Move(2, 0, 2, False)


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


def test_prompt_line_goal_anchor_has_two_sentences():
    s = MotionSummary(10, -3 * P, -1 * P, 7 * P, None, 16, -6 * P, -2 * P, 9 * P, "goal")
    assert prompt_line(s, TEXTS, cell_px=16) == (
        "Your view moved over your last 10 turns: 3 left, 1 up net, 7 cells walked. "
        "Since you set your goal 16 turns ago: 6 left, 2 up net, 9 cells walked."
    )


def test_prompt_line_cut_sentence_when_cut_is_in_window():
    s = MotionSummary(3, P, 0, 2 * P, 3, 3, P, 0, 2 * P, "cut")
    assert prompt_line(s, TEXTS, cell_px=16) == (
        "The screen changed completely 3 turns ago. Since then your view moved: 1 right net, 2 cells walked."
    )


def test_prompt_line_no_net_movement_single_turn():
    s = MotionSummary(1, 0, 0, 0, None, 1, 0, 0, 0, None)
    assert prompt_line(s, TEXTS, cell_px=16) == "Your view moved over your last turn: no net movement, 0 cells walked."


def test_prompt_line_cut_one_turn_ago_is_singular():
    s = MotionSummary(1, 0, P, P, 1, 1, 0, P, P, None)
    assert prompt_line(s, TEXTS, cell_px=16) == (
        "The screen changed completely 1 turn ago. Since then your view moved: 1 down net, 1 cell walked."
    )


def test_prompt_line_cut_anchor_long_span_adds_second_sentence():
    s = MotionSummary(10, 0, 0, 0, None, 25, P, 0, 3 * P, "cut")
    assert prompt_line(s, TEXTS, cell_px=16) == (
        "Your view moved over your last 10 turns: no net movement, 0 cells walked. "
        "Since the screen last changed completely 25 turns ago: 1 right net, 3 cells walked."
    )


def test_prompt_line_goal_span_equal_to_window_has_no_second_sentence():
    s = MotionSummary(4, P, 0, P, None, 4, P, 0, P, "goal")
    assert prompt_line(s, TEXTS, cell_px=16) == "Your view moved over your last 4 turns: 1 right net, 1 cell walked."


def test_prompt_line_one_cell_is_singular():
    s = MotionSummary(2, P, 0, P, None, 2, P, 0, P, None)
    assert prompt_line(s, TEXTS, cell_px=16) == "Your view moved over your last 2 turns: 1 right net, 1 cell walked."


def test_cells_rounds_half_away_from_zero():
    assert _cells(8, 16) == 1
    assert _cells(24, 16) == 2
    assert _cells(-8, 16) == -1
    assert _cells(7, 16) == 0
    assert _cells(-24, 16) == -2


def test_odometer_summary_is_none_before_first_add():
    assert Odometer().summary() is None


def test_odometer_goal_set_before_restart_has_no_anchor():
    o = Odometer()
    o.add(Move(0, 0, 0, False), "find exit")
    assert o.summary().anchor is None
    o.add(Move(0, 0, 0, False), "find exit")
    assert o.summary().anchor is None


def test_odometer_goal_change_anchors_span():
    o = Odometer()
    o.add(Move(0, 0, 0, False), "find exit")
    o.add(Move(0, 0, 0, False), "find exit")
    o.add(Move(0, 0, 0, False), "go down")
    s = o.summary()
    assert (s.anchor, s.span_turns) == ("goal", 1)
    for _ in range(3):
        o.add(Move(0, 0, 0, False), "go down")
    assert o.summary().span_turns == 4


def test_odometer_normalises_goal_whitespace():
    o = Odometer()
    o.add(Move(0, 0, 0, False), "find exit")
    o.add(Move(0, 0, 0, False), "go down")
    o.add(Move(0, 0, 0, False), "go  down ")
    s = o.summary()
    assert (s.anchor, s.span_turns) == ("goal", 2)


def test_odometer_window_covers_last_ten_turns():
    o = Odometer()
    for _ in range(12):
        o.add(Move(16, 0, 16, False), None)
    s = o.summary()
    assert (s.turns, s.dx, s.walked, s.cut_ago) == (10, 160, 160, None)
    assert WINDOW == 10


def test_odometer_cut_within_window_then_ages_out():
    o = Odometer()
    for _ in range(5):
        o.add(Move(16, 0, 16, False), None)
    o.add(Move(0, 32, 32, True), None)
    for _ in range(2):
        o.add(Move(-16, 0, 16, False), None)
    s = o.summary()
    assert (s.turns, s.dx, s.dy, s.walked, s.cut_ago, s.anchor, s.span_turns) == (3, -32, 32, 64, 3, "cut", 3)
    for _ in range(9):
        o.add(Move(0, 0, 0, False), None)
    s = o.summary()
    assert (s.turns, s.cut_ago, s.anchor, s.span_turns) == (10, None, "cut", 12)


def test_odometer_goal_change_after_cut_anchors_to_goal():
    o = Odometer()
    o.add(Move(0, 0, 0, False), "find exit")
    o.add(Move(16, 0, 16, True), "find exit")
    assert o.summary().anchor == "cut"
    o.add(Move(16, 0, 16, False), "go down")
    s = o.summary()
    assert (s.anchor, s.span_turns, s.span_dx) == ("goal", 1, 16)


def test_odometer_goal_cleared_has_no_anchor():
    o = Odometer()
    o.add(Move(0, 0, 0, False), "go down")
    o.add(Move(0, 0, 0, False), "go down")
    o.add(Move(0, 0, 0, False), "")
    assert o.summary().anchor is None


def test_change_regions_identical_frames_change_nothing():
    a = np.zeros((80, 80, 3), dtype=np.uint8)
    assert change_regions(a, a.copy(), 16) == ((), False)


def test_change_regions_one_pixel_is_a_single_cell_box():
    a = np.zeros((80, 80, 3), dtype=np.uint8)
    b = a.copy()
    b[17, 33] = 255  # row 1, column 2
    assert change_regions(a, b, 16) == (((2, 1, 2, 1),), False)


def test_change_regions_two_areas_sorted_by_row_then_column():
    a = np.zeros((80, 80, 3), dtype=np.uint8)
    b = a.copy()
    b[0:16, 48:64] = 255  # column 3, row 0
    b[40:48, 0:32] = 255  # columns 0-1, row 2 (one box, two cells)
    assert change_regions(a, b, 16) == (((3, 0, 3, 0), (0, 2, 1, 2)), False)


def test_change_regions_large_change_is_most():
    a = np.zeros((80, 80, 3), dtype=np.uint8)
    assert change_regions(a, a + 1, 16) == ((), True)


def test_change_regions_too_many_regions_is_most():
    a = np.zeros((80, 80, 3), dtype=np.uint8)
    b = a.copy()
    b[0, 0] = 1
    b[0, 48] = 1
    assert change_regions(a, b, 16, max_regions=1) == ((), True)
    assert change_regions(a, b, 16, max_regions=2)[1] is False


def test_change_regions_shape_mismatch_is_most():
    a = np.zeros((80, 80, 3), dtype=np.uint8)
    assert change_regions(a, a[:40], 16) == ((), True)


def _scene():
    bg = np.random.default_rng(5).integers(0, 256, (144, 160, 3), dtype=np.uint8)
    sprite = np.random.default_rng(6).integers(0, 256, (32, 32, 3), dtype=np.uint8)
    moving = np.random.default_rng(7).integers(0, 256, (32, 32, 3), dtype=np.uint8)
    before = bg.copy()
    before[48:80, 64:96] = sprite  # cells cols 4-5, rows 3-4: fixed
    before[96:128, 96:128] = moving  # cells cols 6-7, rows 6-7: moves with the background
    after = np.roll(bg, -16, axis=1)  # background scrolled 16 px left
    after[48:80, 64:96] = sprite
    after[96:128, 80:112] = moving
    return before, after


def test_fixed_cells_finds_the_sprite_not_the_background():
    before, after = _scene()
    fixed = fixed_cells(before, after, 16)
    sprite_cells = {(4, 3), (5, 3), (4, 4), (5, 4)}
    assert fixed is not None
    assert sprite_cells <= fixed
    assert len(fixed - sprite_cells) <= 2
    assert not fixed & {(5, 6), (6, 6), (5, 7), (6, 7)}


def test_fixed_cells_identical_frames_is_none():
    before, _ = _scene()
    assert fixed_cells(before, before.copy(), 16) is None


def test_fixed_cells_flat_frame_is_none():
    before, _ = _scene()
    flat = np.full(before.shape, 7, dtype=np.uint8)
    assert fixed_cells(before, flat, 16) is None


def test_cells_text_shapes():
    assert cells_text(((5, 3, 5, 3),)) == "column 5, row 3"
    assert cells_text(((4, 3, 4, 4),)) == "column 4, rows 3–4"
    assert cells_text(((10, 2, 13, 2),)) == "columns 10–13, row 2"
    assert cells_text(((2, 4, 3, 5),)) == "columns 2–3, rows 4–5"
    assert cells_text(((5, 3, 5, 3), (2, 4, 3, 5))) == "column 5, row 3; columns 2–3, rows 4–5"
    assert cells_text(()) == ""


def test_fixed_region_three_scrolls_find_the_cell():
    fr = FixedRegion()
    for _ in range(3):
        fr.add(True, frozenset({(2, 1)}))
    assert fr.region() == (3, ((2, 1, 2, 1),))


def test_fixed_region_fewer_than_need_is_none():
    fr = FixedRegion()
    fr.add(True, frozenset({(2, 1)}))
    fr.add(True, frozenset({(2, 1)}))
    assert fr.region() is None


def test_fixed_region_non_scroll_change_clears():
    fr = FixedRegion()
    for _ in range(3):
        fr.add(True, frozenset({(2, 1)}))
    fr.add(True, None)
    assert fr.region() is None


def test_fixed_region_unchanged_press_keeps_it():
    fr = FixedRegion()
    for _ in range(3):
        fr.add(True, frozenset({(2, 1)}))
    fr.add(False, None)
    assert fr.region() == (3, ((2, 1, 2, 1),))


def test_fixed_region_drops_cell_fixed_in_only_two_of_five():
    fr = FixedRegion()
    fr.add(True, frozenset({(0, 0), (1, 1)}))
    fr.add(True, frozenset({(0, 0), (1, 1)}))
    for _ in range(3):
        fr.add(True, frozenset({(1, 1)}))
    assert fr.region() == (5, ((1, 1, 1, 1),))
