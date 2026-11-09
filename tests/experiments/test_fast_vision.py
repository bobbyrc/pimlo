import io
import re

import numpy as np
import pytest
from PIL import Image

from pimlo.experiments.fast_vision import SCHEMA, SYSTEM, build_user, scale_png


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
