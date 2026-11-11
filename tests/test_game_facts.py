from types import SimpleNamespace

import numpy as np

from pimlo import game_facts, prompts, run_settings
from pimlo.config import Settings
from pimlo.game_facts import Dwell, DwellSummary, clean, duration, enabled, names_on, prompt_block
from pimlo.notebook import Notebook
from pimlo.platform import Platform
from pimlo.planner_client import PlanResult
from pimlo.slow_brain import SlowBrain, TurnInput, build_sections

GB = Platform(("A", "B", "SELECT", "START", "UP", "DOWN", "LEFT", "RIGHT"), 59.7275, 160, 144,
              ((0xC000, 0x2000), (0xFF80, 0x7F)))

LOCATION = {"key": "location", "area": 38, "name": "Pallet Town", "x": 5, "y": 6}
MARKER = {"key": "player_marker", "col": 4, "row": 4, "facing": "down"}
ENTITIES = {"key": "entities", "entities": [
    {"id": 176, "name": "Hero", "stats": [{"name": "speed", "value": 5}, {"name": "energy", "value": 20, "max": 20}]}]}
COUNTERS = {"key": "counters", "counters": [{"name": "money", "value": 3000}, {"name": "coins", "value": 7}]}
ALL = [LOCATION, MARKER, ENTITIES, COUNTERS]
DWELL = DwellSummary(seconds=60, turns=3, window=3, positions=2, x=3, y=6, count=2)
DWELL_LINE = ("- Time in this area: 1 min (3 turns); in the last 3 turns you were at 2 different positions, "
              "most often x 3, y 6 (2 turns)")
ON = frozenset({"location", "player_marker", "entities", "counters", "dwell"})


def _inp(**kw) -> TurnInput:
    obs = SimpleNamespace(frame=np.zeros((144, 160, 3), np.uint8), memory={0xC000: 1})
    d = dict(platform=GB, obs=obs, previous_memory=None, recent_memory=[], notebook=Notebook(platform=GB), actions=[],
             screen_changed=True, stuck=False, read_results="", feedback=[])
    d.update(kw)
    return TurnInput(**d)


class Recorder:
    model = "?"

    def __init__(self):
        self.calls = []

    def complete_json(self, system, user, img, schema, reasoning="on", on_partial=None, max_tokens=None):
        user = "\n\n".join(user) if isinstance(user, list) else user
        self.calls.append((self.model, system, user))
        return PlanResult({"thought": "x", "presses": []}, None, 1.5, 7, 9, None)


def test_enabled_keeps_only_true_facts_switches_and_not_names():
    assert enabled({"facts_location": True, "facts_money": False, "memory_diffs": True, "facts_x": 1,
                    "facts_names": True, "facts_entities": "yes"}) == frozenset({"location"})
    assert enabled({"facts_names": True}) == frozenset()


def test_names_on_reads_only_the_names_switch():
    assert names_on({"facts_names": True}) is True
    assert names_on({"facts_names": False, "facts_location": True}) is False
    assert names_on({"facts_names": 1}) is False and names_on({}) is False


def test_clean_keeps_well_formed_records_normalised():
    rec = clean(ALL)
    assert rec["location"] == {"area": 38, "x": 5, "y": 6, "name": "Pallet Town"}
    assert rec["player_marker"] == {"col": 4, "row": 4, "facing": "down"}
    assert rec["entities"] == {"entities": [{"id": 176, "name": "Hero", "stats": [
        {"name": "speed", "value": 5, "max": None}, {"name": "energy", "value": 20, "max": 20}]}]}
    assert rec["counters"] == {"counters": [{"name": "money", "value": 3000}, {"name": "coins", "value": 7}]}


def test_clean_rejects_non_list_input():
    for bad in (None, {"key": "counters", "counters": []}, "abc", 3):
        assert clean(bad) == {}


def test_clean_drops_non_dict_items_and_unknown_keys():
    assert clean([None, 3, "x", ["counters"], {"key": "dwell", "seconds": 1}, {"key": "money", "value": 5}]) == {}
    # records of the old shapes are unknown keys now
    assert clean([{"key": "battle", "active": True}, {"key": "party", "members": []}]) == {}


def test_clean_drops_bool_and_float_where_int_is_expected():
    assert clean([{"key": "location", "area": True, "x": 1, "y": 2}]) == {}
    assert clean([{"key": "location", "area": 1.0, "x": 1, "y": 2}]) == {}
    assert clean([{"key": "player_marker", "col": 1, "row": False}]) == {}
    assert clean([{"key": "entities", "entities": [{"id": True, "stats": []}]}]) == {"entities": {"entities": []}}
    stats = [{"value": True}, {"value": 1.5}, {"value": 3, "max": 4.0}]
    assert clean([{"key": "entities", "entities": [{"id": 1, "stats": stats}]}])["entities"]["entities"] == [
        {"id": 1, "name": None, "stats": [{"name": None, "value": 3, "max": None}]}]
    assert clean([{"key": "counters", "counters": [{"name": "m", "value": 1.5}]}]) == {"counters": {"counters": []}}


def test_clean_drops_records_with_missing_fields():
    assert clean([{"key": "location", "area": 1, "x": 2}]) == {}
    assert clean([{"key": "player_marker", "col": 1}]) == {}
    assert clean([{"key": "entities"}]) == {}
    assert clean([{"key": "entities", "entities": "none"}]) == {}
    assert clean([{"key": "entities", "entities": [{"id": 1, "stats": "x"}, {"name": "no id"}]}]) == {"entities": {"entities": []}}
    assert clean([{"key": "entities", "entities": [{"id": 1}]}])["entities"]["entities"] == [{"id": 1, "name": None, "stats": []}]
    assert clean([{"key": "counters", "counters": {"name": "m", "value": 1}}]) == {}


def test_clean_keeps_first_well_formed_record_of_each_key():
    rec = clean([{"key": "location", "area": "x", "x": 1, "y": 1}, {"key": "location", "area": 1, "x": 1, "y": 1},
                 {"key": "location", "area": 2, "x": 2, "y": 2}])
    assert rec == {"location": {"area": 1, "x": 1, "y": 1, "name": None}}


def test_clean_nulls_bad_facing_and_missing_location_name():
    assert clean([{"key": "player_marker", "col": 1, "row": 2, "facing": "north"}])["player_marker"]["facing"] is None
    assert clean([{"key": "player_marker", "col": 1, "row": 2, "facing": ["down"]}])["player_marker"]["facing"] is None
    assert clean([{"key": "location", "area": 1, "x": 2, "y": 3}])["location"]["name"] is None


def test_clean_caps_entities_stats_and_counters():
    entities = [{"id": i, "stats": [{"value": j} for j in range(12)]} for i in range(10)]
    counters = [{"name": f"c{i}", "value": i} for i in range(12)]
    kept = clean([{"key": "entities", "entities": entities}])["entities"]["entities"]
    assert len(kept) == game_facts.MAX_ENTITIES and all(len(e["stats"]) == game_facts.MAX_STATS for e in kept)
    assert len(clean([{"key": "counters", "counters": counters}])["counters"]["counters"]) == game_facts.MAX_COUNTERS


def test_clean_skips_bad_entities_and_counters_before_counting_the_cap():
    entities = [{"id": "x"}, None] + [{"id": i} for i in range(6)]
    kept = clean([{"key": "entities", "entities": entities}])["entities"]["entities"]
    assert [e["id"] for e in kept] == [0, 1, 2, 3, 4, 5]
    counters = [{"name": "  ", "value": 1}, {"name": "ok", "value": True}, {"name": "real", "value": 9}]
    assert clean([{"key": "counters", "counters": counters}])["counters"]["counters"] == [{"name": "real", "value": 9}]


def test_clean_collapses_whitespace_and_clips_names_to_40():
    rec = clean([{"key": "location", "area": 1, "x": 2, "y": 3, "name": "  Pallet \n  Town  " + "z" * 60}])
    assert rec["location"]["name"] == ("Pallet Town " + "z" * 60)[:40]
    assert len(rec["location"]["name"]) == 40
    e = clean([{"key": "entities", "entities": [{"id": 1, "name": "   ", "stats": [{"name": " ", "value": 1}]}]}])
    assert e["entities"]["entities"][0]["name"] is None and e["entities"]["entities"][0]["stats"][0]["name"] is None


def test_old_label_value_records_are_dropped():
    old = [{"key": "location", "label": "Location", "value": "Room, x 1, y 2"},
           {"key": "money", "label": "Money", "value": "5"}]
    assert clean(old) == {}
    assert prompt_block(old, None, frozenset({"location", "money"}), False, prompts.defaults()) is None


def test_dwell_counts_turns_time_and_positions_per_area():
    d = Dwell()
    assert d.summary() is None
    for t, xy in ((0, (3, 6)), (30, (3, 6)), (90, (4, 6))):
        d.add(t, "1", *xy)
    assert d.summary() == DwellSummary(90, 3, 3, 2, 3, 6, 2)
    d.add(100, "2", 3, 6)
    assert d.summary() == DwellSummary(0, 1, 1, 1, 3, 6, 1)


def test_dwell_window_is_capped_and_ties_go_to_first_seen():
    d = Dwell()
    for t in range(250):
        d.add(t, "1", 0, 0)
    assert d.summary().turns == 250 and d.summary().window == 200
    tie = Dwell()
    tie.add(0, "1", 5, 5)
    tie.add(1, "1", 6, 6)
    assert (tie.summary().x, tie.summary().y) == (5, 5)


def test_duration_wording():
    assert duration(0) == "under a minute" and duration(59) == "under a minute"
    assert duration(60) == "1 min" and duration(3599) == "59 min"
    assert duration(3600) == "1 h 00 min" and duration(7500) == "2 h 05 min"


def test_prompt_block_exact_lines_with_names_off():
    texts = prompts.defaults()
    assert prompt_block(ALL, DWELL, ON, False, texts) == "\n".join([
        "Game facts (read from the game's memory):",
        "- Location: area 38, x 5, y 6",
        "- You in the picture: the figure in grid column 4, row 4, facing down",
        "- Entities: entity 176 (stat 1: 5, stat 2: 20/20)",
        "- counter 1: 3000",
        "- counter 2: 7",
        DWELL_LINE])


def test_prompt_block_exact_lines_with_names_on():
    texts = prompts.defaults()
    text = prompt_block(ALL, None, ON, True, texts)
    assert "- Location: Pallet Town (area 38), x 5, y 6" in text
    assert "- Entities: Hero (speed: 5, energy: 20/20)" in text
    assert "- money: 3000" in text and "- coins: 7" in text
    assert "counter 1" not in text and "entity 176" not in text and "stat 1" not in text and "area 38)" in text


def test_location_without_name_falls_back_to_area_id_even_with_names_on():
    texts = prompts.defaults()
    rec = [{"key": "location", "area": 38, "x": 5, "y": 6}]
    assert prompt_block(rec, None, frozenset({"location"}), True, texts) == (
        "Game facts (read from the game's memory):\n- Location: area 38, x 5, y 6")


def test_player_marker_without_facing():
    texts = prompts.defaults()
    rec = [{"key": "player_marker", "col": 0, "row": 9}]
    assert prompt_block(rec, None, frozenset({"player_marker"}), False, texts) == (
        "Game facts (read from the game's memory):\n- You in the picture: the figure in grid column 0, row 9")


def test_empty_entities_say_none():
    texts = prompts.defaults()
    assert prompt_block([{"key": "entities", "entities": []}], None, frozenset({"entities"}), False, texts) == (
        "Game facts (read from the game's memory):\n- Entities: none")


def test_entity_names_fall_back_to_ids_and_entities_without_stats():
    texts = prompts.defaults()
    rec = [{"key": "entities", "entities": [
        {"id": 3, "stats": [{"name": "speed", "value": 1}, {"value": 2, "max": 9}]}, {"id": 4, "name": "Ally"}]}]
    assert prompt_block(rec, None, frozenset({"entities"}), True, texts).endswith(
        "- Entities: entity 3 (speed: 1, stat 2: 2/9); Ally")
    assert prompt_block(rec, None, frozenset({"entities"}), False, texts).endswith(
        "- Entities: entity 3 (stat 1: 1, stat 2: 2/9); entity 4")


def test_counters_numbered_by_kept_position_and_empty_counters_show_nothing():
    texts = prompts.defaults()
    rec = [{"key": "counters", "counters": [{"name": "", "value": 1}, {"name": "gold", "value": 2}]}]
    assert prompt_block(rec, None, frozenset({"counters"}), False, texts).endswith("- counter 1: 2")
    assert prompt_block([{"key": "counters", "counters": []}], None, frozenset({"counters"}), False, texts) is None


def test_each_switch_removes_only_its_line():
    texts = prompts.defaults()
    full = prompt_block(ALL, DWELL, ON, False, texts).split("\n")
    owner = {"location": "- Location:", "player_marker": "- You in the picture:", "entities": "- Entities:",
             "counters": "- counter ", "dwell": "- Time in this area:"}
    for key in ON:
        lines = prompt_block(ALL, DWELL, ON - {key}, False, texts).split("\n")
        removed = [line for line in full if line.startswith(owner[key])]
        assert removed and [line for line in full if line not in removed] == lines


def test_prompt_block_is_none_when_nothing_to_show():
    texts = prompts.defaults()
    assert prompt_block(ALL, DWELL, frozenset(), False, texts) is None
    assert prompt_block(ALL, DWELL, frozenset({"money"}), False, texts) is None
    assert prompt_block(ALL, None, frozenset({"dwell"}), False, texts) is None
    assert prompt_block([], None, ON, True, texts) is None
    assert prompt_block(None, None, ON, False, texts) is None


def test_facts_names_alone_gives_none():
    texts = prompts.defaults()
    assert prompt_block(ALL, None, frozenset(), True, texts) is None


def test_build_sections_block_after_screen_line_only_for_switched_on_facts():
    inp = _inp(game_facts=ALL)
    assert "Game facts" not in "\n\n".join(build_sections(inp))
    text = "\n\n".join(build_sections(inp, facts_on=frozenset({"location"})))
    assert "- Location: area 38, x 5, y 6" in text
    assert "- Entities:" not in text
    assert text.index("Screen changed since your last turn") < text.index("Game facts")


def test_build_sections_ignores_malformed_facts():
    inp = _inp(game_facts=[None, 3, {"key": 1}, "x"])
    assert "Game facts" not in "\n\n".join(build_sections(inp, facts_on=frozenset({"location"})))


def test_take_turn_default_settings_send_no_facts_and_no_brief_sentence(tmp_path):
    inp = _inp(game_facts=ALL, dwell=DWELL, run_dir=tmp_path)
    rec = Recorder()
    SlowBrain(rec, Settings(data_dir=tmp_path)).take_turn(inp, False)
    _, system, user = rec.calls[-1]
    assert "Game facts" not in user and "Game facts" not in system
    assert "a few facts read from the game's memory" not in system


def test_take_turn_switched_on_location_shows_block_and_brief_sentence(tmp_path):
    run_settings.save(tmp_path, "facts_location", True)
    inp = _inp(game_facts=ALL, run_dir=tmp_path)
    rec = Recorder()
    SlowBrain(rec, Settings(data_dir=tmp_path)).take_turn(inp, False)
    _, system, user = rec.calls[-1]
    assert "- Location: area 38, x 5, y 6" in user
    assert "Game facts" in system and "a few facts read from the game's memory" in system
    assert "- Entities:" not in user


def test_take_turn_names_switch_shows_names_when_facts_on(tmp_path):
    run_settings.save(tmp_path, "facts_location", True)
    run_settings.save(tmp_path, "facts_names", True)
    inp = _inp(game_facts=ALL, run_dir=tmp_path)
    rec = Recorder()
    SlowBrain(rec, Settings(data_dir=tmp_path)).take_turn(inp, False)
    _, _, user = rec.calls[-1]
    assert "- Location: Pallet Town (area 38), x 5, y 6" in user


def test_take_turn_names_alone_shows_nothing(tmp_path):
    run_settings.save(tmp_path, "facts_names", True)
    inp = _inp(game_facts=ALL, run_dir=tmp_path)
    rec = Recorder()
    SlowBrain(rec, Settings(data_dir=tmp_path)).take_turn(inp, False)
    _, system, user = rec.calls[-1]
    assert "Game facts" not in user and "Game facts" not in system


def test_take_turn_every_switch_on_but_no_plugin_is_quiet(tmp_path):
    for key in ("location", "player_marker", "entities", "counters", "dwell", "names"):
        run_settings.save(tmp_path, f"facts_{key}", True)
    inp = _inp(game_facts=[], dwell=None, run_dir=tmp_path)
    rec = Recorder()
    brain = SlowBrain(rec, Settings(data_dir=tmp_path))
    result = brain.take_turn(inp, False)
    _, _, user = rec.calls[-1]
    assert "Game facts" not in user
    assert result.problems == []
