import re

import pytest

from pimlo.experiments.screen_nav import SCHEMA, build_user, run_trial


def test_prompt_has_no_game_words():
    text = build_user(["pressed RIGHT×2, UP → screen changed: yes"]).lower()
    for word in ["pokemon", "pokémon", "red", "player", "map", "trainer", "current_map"]:
        assert not re.search(rf"\b{re.escape(word)}\b", text)
    assert "(none yet)" in build_user([])
    assert "last moves" in text


def test_schema_enum():
    assert SCHEMA["properties"]["presses"]["maxItems"] == 4


@pytest.mark.rom
def test_random_smoke(emu_at_start):
    r = run_trial(emu_at_start, None, steps=2, seed=0)
    assert len(r["steps"]) == 2 and r["visited"] and r["steps"][0]["presses"]
