import io
import re

import numpy as np
import pytest
from PIL import Image

from pimlo.experiments.fast_vision import SCHEMA, SYSTEM, build_user, scale_png, steer_system
from pimlo.platform import Platform


def test_prompt_exact_and_no_game_words():
    assert SYSTEM == "You play an unknown video game. Reply with the single next button in JSON."
    assert build_user(None, None) == "Last button: none. Screen changed after it: unknown. Which button now?"
    assert build_user("A", True) == "Last button: A. Screen changed after it: yes. Which button now?"
    assert "changed after it: no." in build_user("UP", False)
    text = (SYSTEM + build_user("UP", False)).lower()
    for word in ["pokemon", "pokémon", "red", "player", "map", "trainer"]:
        assert not re.search(rf"\b{word}\b", text)


def test_schema_enum():
    enum = SCHEMA["properties"]["button"]["enum"]
    assert enum[-1] == "NONE" and len(enum) == 9
    assert SCHEMA["required"] == ["button"]


def test_steer_system_is_filled_from_the_platform():
    platform = Platform(("UP", "DOWN", "LEFT", "RIGHT", "A", "B", "START", "SELECT"), 59.7275, 160, 144,
                        ((0xC000, 0x2000), (0xFF80, 0x7F)))
    text = steer_system(platform)
    assert "A fast helper" in text and "{tap}" not in text and "{grid_px}" not in text


def test_scale_png_nearest():
    frame = np.arange(2 * 2 * 3, dtype=np.uint8).reshape(2, 2, 3)
    img = np.array(Image.open(io.BytesIO(scale_png(frame, 2))))
    assert img.shape == (4, 4, 3) and (img[0, 0] == frame[0, 0]).all() and (img[1, 1] == frame[0, 0]).all()
    assert (img[3, 3] == frame[1, 1]).all()


@pytest.mark.rom
def test_random_run_smoke(emu_at_start):
    from pimlo.experiments.fast_vision import run_trial

    r = run_trial(emu_at_start, None, 5, scale=1, seed=0)
    assert len(r["steps"]) == 5 and r["visited"]


def test_prompts_versions():
    from pimlo.brief import fast_user
    from pimlo.experiments.fast_vision import prompts

    assert prompts("v1", [("A", True)])[1] == build_user("A", True)
    system, user = prompts("v2", [("UP", False)])
    assert system != SYSTEM and "UP" in system and user == fast_user([("UP", False)])
