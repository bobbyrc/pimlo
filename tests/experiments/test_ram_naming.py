import re

from pimlo.experiments.ram_naming import build_prompt, make_masks, parse_address, prompt_addresses, score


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
    assert "0xc000: right +1 | left 0" in text


def test_masked_prompt_hides_addresses(tiny_recording):
    masks = make_masks(prompt_addresses(tiny_recording))
    text = build_prompt(tiny_recording, labels=masks)
    assert set(masks) == {0xC000, 0xC001}
    assert "0xC0" not in text and all(m in text for m in masks.values())


def test_cli_defaults_and_overrides():
    from types import SimpleNamespace
    from pathlib import Path
    from pimlo.experiments.ram_naming import build_parser
    s = SimpleNamespace(data_dir=Path("/d"), planner_model="m-default")
    a = build_parser(s).parse_args([])
    assert (a.model, a.reasoning) == ("m-default", "off")
    a = build_parser(s).parse_args(["--model", "x", "--reasoning", "on"])
    assert (a.model, a.reasoning) == ("x", "on")
