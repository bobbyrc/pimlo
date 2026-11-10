import dataclasses

import pytest

from pimlo.buttons import REPEAT_SETTLE
from pimlo.platform import Platform


def test_current_console_values_unchanged():
    p = Platform(
        ("B", "SELECT", "START", "UP", "DOWN", "LEFT", "RIGHT", "A"),
        59.7275,
        160,
        144,
        ((0xC000, 0x2000), (0xFF80, 0x7F)),
    )
    assert p.settle_frames == 30
    assert p.repeat_settle == 16
    assert p.tap == 8
    assert p.max_hold == 60
    assert p.max_wait == 120
    assert p.address_digits == 4
    assert p.grid_px == 16
    assert p.repeat_settle == REPEAT_SETTLE


def test_other_platform_follows_its_own_numbers():
    p = Platform(
        ("B", "Y", "SELECT", "START", "UP", "DOWN", "LEFT", "RIGHT", "A", "X", "L", "R"),
        50.0,
        256,
        224,
        ((0x7E0000, 0x20000),),
    )
    assert p.settle_frames == 25
    assert p.repeat_settle == 13
    assert p.tap == 7
    assert p.max_hold == 50
    assert p.max_wait == 100
    assert p.address_digits == 6
    assert p.grid_px == 24


def test_exact_60_fps():
    p = Platform(("A",), 60.0, 320, 240)
    assert p.settle_frames == 30
    assert p.repeat_settle == 16
    assert p.tap == 8
    assert p.max_hold == 60
    assert p.max_wait == 120
    assert p.grid_px == 32


def test_no_memory_map_means_no_digits():
    p = Platform(("A",), 60.0, 320, 240)
    assert p.address_digits == 0
    assert p.regions == ()


def test_small_map_rounds_to_whole_bytes():
    assert Platform(("A",), 60.0, 160, 144, ((0x0000, 0x800),)).address_digits == 4
    assert Platform(("A",), 60.0, 160, 144, ((0x3000000, 0x8000),)).address_digits == 8


def test_frozen():
    p = Platform(("A",), 60.0, 160, 144)
    with pytest.raises(dataclasses.FrozenInstanceError):
        p.fps = 30


def test_rejects_bad_values():
    with pytest.raises(ValueError):
        Platform((), 60.0, 160, 144)
    with pytest.raises(ValueError):
        Platform(("A",), 0, 160, 144)
    with pytest.raises(ValueError):
        Platform(("A",), 60.0, 0, 144)
