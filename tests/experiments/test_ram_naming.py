import re

from pimlo.experiments.ram_naming import build_prompt, make_masks, parse_address, score


def test_parse_address_forms():
    m = {"m0417": 0xD362}
    for t in ["0xD362", "D362", "$d362", "54114", "m0417"]:
        assert parse_address(t, m) == 0xD362
    assert parse_address("m9999", m) is None and parse_address("near the top", m) is None


def test_score_needs_address_and_axis_word():
    truth = {"x": 0xD362, "y": 0xD361}
    hyps = [{"address": "0xD362", "meaning": "horizontal position"}, {"address": "0xD361", "meaning": "a timer"}]
    assert score(hyps, truth) == {"x": True, "y": False}


def test_prompt_has_no_game_words(tiny_recording):
    text = build_prompt(tiny_recording, labels=None).lower()
    for word in ["pokemon", "pokémon", "red", "player", "map", "trainer", "x position"]:
        assert not re.search(rf"\b{re.escape(word)}\b", text)
    assert "0xC000".lower() in text and "press right (held 16 frames)" in text


def test_masked_prompt_hides_addresses(tiny_recording):
    masks = make_masks([0xC000])
    text = build_prompt(tiny_recording, labels=masks)
    assert "0xC000" not in text and masks[0xC000] in text
