import json
import re
from pathlib import Path

import numpy as np
import pytest

from pimlo import prompts
from pimlo.screens import FUZZY_BITS, RECENT_TURNS, ScreenMemory, Visit, fingerprint, nearest, prompt_line


def _textured(seed: int = 1) -> np.ndarray:
    rng = np.random.default_rng(seed)
    levels = rng.integers(0, 4, size=(18, 20)) * 85  # 18 x 20 blocks of 8x8 pixels, 4 grey levels
    grey = np.kron(levels, np.ones((8, 8), dtype=np.int64)).astype(np.uint8)
    return np.repeat(grey[:, :, None], 3, axis=2)


def _fp(i: int) -> int:
    """Fingerprints at least 8 bits apart from each other."""
    return i * 0x0101010101010101


def test_fingerprint_of_blank_frame_is_zero():
    assert fingerprint(np.zeros((144, 160, 3), np.uint8)) == 0


def test_fingerprint_of_left_to_right_brightening_sets_every_bit():
    row = np.linspace(0, 255, 160).astype(np.uint8)
    frame = np.repeat(np.tile(row, (144, 1))[:, :, None], 3, axis=2)
    fp = fingerprint(frame)
    assert isinstance(fp, int)
    assert fp == 2**64 - 1


def test_fingerprint_is_deterministic():
    frame = _textured()
    assert fingerprint(frame) == fingerprint(frame.copy())


def test_small_sprite_change_stays_within_fuzzy_bits():
    frame = _textured()
    changed = frame.copy()
    changed[40:48, 40:48] = 255 - changed[40:48, 40:48]  # an 8x8 sprite-sized change
    distance = (fingerprint(frame) ^ fingerprint(changed)).bit_count()
    assert distance <= FUZZY_BITS


def test_first_visit_is_new():
    sm = ScreenMemory()
    assert sm.visit(_fp(1)) == Visit(new=True, seen_before=0, turns_ago=None, new_recent=1)


def test_same_screen_again_is_seen_one_turn_ago():
    sm = ScreenMemory()
    sm.visit(_fp(1))
    v = sm.visit(_fp(1))
    assert v == Visit(new=False, seen_before=1, turns_ago=1, new_recent=1)


def test_four_bits_different_matches():
    sm = ScreenMemory()
    fp = _fp(1)
    sm.visit(fp)
    assert sm.visit(fp ^ 0b1111).new is False


def test_five_bits_different_is_new():
    sm = ScreenMemory()
    fp = _fp(1)
    sm.visit(fp)
    assert sm.visit(fp ^ 0b11111).new is True


def test_match_picks_the_closest_stored_screen():
    sm = ScreenMemory()
    a, b = 0x00FF, 0x1FFF  # 5 bits apart, both more than FUZZY_BITS set: stored as separate screens
    sm.visit(a)
    sm.visit(a)  # a: seen twice, last at turn 2
    assert sm.visit(b).new is True  # b: turn 3
    v = sm.visit(0x1EFF)  # 1 bit from b, 4 bits from a: must match b
    assert v.new is False
    assert v.seen_before == 1
    assert v.turns_ago == 1


def test_new_recent_counts_only_screens_in_the_window():
    sm = ScreenMemory()
    for i in range(1, 11):
        assert sm.visit(_fp(i)).new_recent == i
    for _ in range(50):  # turns 11..60: the same old screen over and over
        last = sm.visit(_fp(1))
    assert sm.turn == 60
    assert last.new_recent == 0
    assert RECENT_TURNS == 50


def test_cap_forgets_the_least_recently_seen_screen():
    sm = ScreenMemory(max_screens=3)
    for i in range(1, 5):
        sm.visit(_fp(i))
    assert len(sm) == 3
    assert sm.visit(_fp(1)).new is True  # screen 1 was the least recently seen


def test_save_and_load_round_trip(tmp_path):
    path = tmp_path / "screens.json"
    sm = ScreenMemory(path)
    sm.visit(_fp(1))
    sm.visit(_fp(2))
    sm.visit(_fp(1))
    sm.save()

    data = json.loads(path.read_text(encoding="utf-8"))
    assert data["version"] == 1 and data["turn"] == 3
    rows = sorted(data["screens"])
    assert rows == [[f"{_fp(1):016x}", 2, 1, 3], [f"{_fp(2):016x}", 1, 2, 2]]
    assert not list(tmp_path.glob("*.tmp"))

    again = ScreenMemory(path)
    assert again.load_error is None
    assert again.turn == 3 and len(again) == 2
    v = again.visit(_fp(1))
    assert v.new is False and v.seen_before == 2 and v.turns_ago == 1
    assert v.new_recent == 2


def test_save_without_path_is_a_no_op():
    ScreenMemory().save()


def test_missing_file_loads_empty_without_error(tmp_path):
    sm = ScreenMemory(tmp_path / "nope.json")
    assert sm.load_error is None and len(sm) == 0 and sm.turn == 0


def test_unreadable_file_starts_empty_and_reports_without_raising(tmp_path, monkeypatch):
    path = tmp_path / "screens.json"
    path.write_text("{}", encoding="utf-8")

    def denied(self, *args, **kwargs):
        raise PermissionError(13, "Permission denied")

    monkeypatch.setattr(Path, "read_text", denied)
    sm = ScreenMemory(path)
    assert len(sm) == 0 and sm.turn == 0
    assert isinstance(sm.load_error, str) and "Permission denied" in sm.load_error


@pytest.mark.parametrize("content", [
    "not json at all {",
    json.dumps({"version": 2, "turn": 0, "screens": []}),
    json.dumps({"version": 1, "turn": 0, "screens": [["zzzzzzzzzzzzzzzz", 1, 1, 1]]}),
    json.dumps({"version": 1, "turn": 0, "screens": [["0000000000000001", -1, 1, 1]]}),
    json.dumps({"version": 1, "turn": -1, "screens": []}),
    json.dumps({"version": 1, "turn": 0, "screens": [["0000000000000001", 1, 1]]}),
])
def test_malformed_file_starts_empty_and_reports(tmp_path, content):
    path = tmp_path / "screens.json"
    path.write_text(content, encoding="utf-8")
    sm = ScreenMemory(path)
    assert len(sm) == 0 and sm.turn == 0
    assert isinstance(sm.load_error, str) and sm.load_error
    assert sm.visit(_fp(1)).new is True


def test_prompt_line_for_new_screen():
    v = Visit(new=True, seen_before=0, turns_ago=None, new_recent=1)
    assert prompt_line(v, prompts.defaults()) == (
        "This screen is new: you have not seen it before. New screens in your last 50 turns: 1.")


def test_prompt_line_for_seen_screen():
    v = Visit(new=False, seen_before=2, turns_ago=3, new_recent=4)
    line = prompt_line(v, prompts.defaults())
    assert "you have seen it 2 times before, last 3 turns ago" in line
    assert "New screens in your last 50 turns: 4." in line


def test_screen_prompt_texts_are_game_agnostic():
    d = prompts.defaults()
    for pid in ("turn_screen_seen", "turn_screen_new"):
        for name in ("Game Boy", "Pokémon", "Pokemon"):
            assert name not in d[pid]


def test_nearest_normal_fingerprint_within_fuzzy_bits_matches():
    fp = _fp(1)
    assert nearest([_fp(2), fp], fp ^ 0b1111) == fp


def test_nearest_blank_fingerprint_matches_only_identical_key():
    assert nearest([0], 0) == 0
    assert nearest([0b111], 0) is None


def test_nearest_near_blank_fingerprint_does_not_match_blank_key():
    assert nearest([0], 0b1011) is None


def test_nearest_normal_fingerprint_never_matches_near_blank_key():
    near_blank = 0b1111  # 4 bits set, so 4 bits from fp: within FUZZY_BITS, but still near-blank
    assert nearest([near_blank], 0b11111111) is None


def test_nearest_tie_goes_to_first_key():
    fp = _fp(1)
    a, b = fp ^ 0b11, fp ^ 0b1100  # 2 bits from fp each
    assert nearest([a, b], fp) == a
    assert nearest([b, a], fp) == b


def test_blank_and_near_blank_screens_are_not_merged():
    sm = ScreenMemory()
    assert sm.visit(0).new is True
    assert sm.visit(0b111).new is True
    assert len(sm) == 2


def test_same_blank_screen_again_is_not_new():
    sm = ScreenMemory()
    sm.visit(0)
    assert sm.visit(0).new is False
