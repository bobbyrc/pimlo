import gzip
import json
from collections import defaultdict
from pathlib import Path

import pytest

from pimlo.config import load_settings
from pimlo.games.pokemon_red import INTEGRATION_DIR
from pimlo.games.pokemon_red.progress import (
    CATALOG,
    NOT_STARTED_DISPLAY,
    in_game,
    probe,
)
from pimlo.games.pokemon_red.progress import _facts as build_facts
from pimlo.games.pokemon_red.tables import EVENT_FLAGS, SPECIES_NAMES, SYMBOLS

DATA = Path(__file__).parent / "states"
ALL_IDS = [entry["id"] for entry in CATALOG]


def _mem() -> defaultdict[int, int]:
    """Zeroed RAM that passes in_game: game timer on, empty party list terminated, name "A"."""
    mem = defaultdict(int)
    mem[SYMBOLS["wStatusFlags6"]] = 1
    mem[SYMBOLS["wPartySpecies"]] = 0xFF
    mem[SYMBOLS["wPlayerName"]] = 0x80
    mem[SYMBOLS["wPlayerName"] + 1] = 0x50
    return mem


def _set_event(mem, name: str) -> None:
    flag = EVENT_FLAGS[name]
    mem[SYMBOLS["wEventFlags"] + flag // 8] |= 1 << (flag % 8)


def _display(result: dict) -> dict[str, str]:
    return {row["key"]: row["value"] for row in result["display"]}


# --- unit tests (no ROM) -------------------------------------------------------------


def test_money_is_three_byte_bcd():
    mem = _mem()
    base = SYMBOLS["wPlayerMoney"]
    mem[base], mem[base + 1], mem[base + 2] = 0x01, 0x23, 0x45
    assert probe(mem)["state"]["money"] == 12345


def test_badges_list_set_bits_only():
    mem = _mem()
    mem[SYMBOLS["wObtainedBadges"]] = 0b0000_0101
    state = probe(mem)["state"]
    assert state["badges"] == ["Boulder Badge", "Thunder Badge"]
    assert state["badge_count"] == 2


def test_party_count_over_six_is_not_a_game_state():
    mem = _mem()
    mem[SYMBOLS["wPartyCount"]] = 255
    assert probe(mem) == {"valid": False, "display": NOT_STARTED_DISPLAY}


def test_party_reads_hp_big_endian_with_stride():
    mem = _mem()
    stride = SYMBOLS["wPartyMon2"] - SYMBOLS["wPartyMon1"]
    mem[SYMBOLS["wPartyCount"]] = 2
    mem[SYMBOLS["wPartySpecies"]] = 0x99  # Bulbasaur
    mem[SYMBOLS["wPartySpecies"] + 1] = 0xB0  # Charmander
    mem[SYMBOLS["wPartySpecies"] + 2] = 0xFF  # terminator after the 2 species
    mem[SYMBOLS["wPartyMon1HP"]], mem[SYMBOLS["wPartyMon1HP"] + 1] = 0x01, 0x2C  # 300
    mem[SYMBOLS["wPartyMon1MaxHP"]], mem[SYMBOLS["wPartyMon1MaxHP"] + 1] = (
        0x01,
        0x40,
    )  # 320
    mem[SYMBOLS["wPartyMon1Level"]] = 16
    mem[SYMBOLS["wPartyMon1Level"] + stride] = 6
    mem[SYMBOLS["wPartyMon1HP"] + stride], mem[SYMBOLS["wPartyMon1HP"] + stride + 1] = (
        0x00,
        0x15,
    )
    party = probe(mem)["state"]["party"]
    assert party[0] == {"species": "Bulbasaur", "level": 16, "hp": 300, "max_hp": 320}
    assert party[1] == {"species": "Charmander", "level": 6, "hp": 21, "max_hp": 0}


def test_pokedex_counts_ignore_bit_151():
    mem = _mem()
    # Owned: byte 18 all set. Only bits 144..150 (dex 145..151) count; bit 151 (dex 152) does not.
    mem[SYMBOLS["wPokedexOwned"] + 18] = 0xFF
    mem[SYMBOLS["wPokedexSeen"]] = 0b0000_0011
    state = probe(mem)["state"]
    assert state["dex_owned"] == 7
    assert state["dex_seen"] == 2


@pytest.mark.parametrize(
    ("value", "phase"),
    [
        (0, "overworld"),
        (1, "wild_battle"),
        (2, "trainer_battle"),
        (0xFF, "blacked_out"),
        (7, "unknown"),
    ],
)
def test_phase_from_battle_byte(value, phase):
    mem = _mem()
    mem[SYMBOLS["wIsInBattle"]] = value
    assert probe(mem)["phase"] == phase
    assert probe(mem)["state"]["phase"] == phase


def test_towns_visited_bit_one_is_viridian_city():
    mem = _mem()
    mem[SYMBOLS["wTownVisitedFlag"]] = 0b10
    assert probe(mem)["state"]["towns_visited"] == ["Viridian City"]


def test_trainers_beaten_counts_beat_flags():
    mem = _mem()
    _set_event(mem, "EVENT_BEAT_BROCK")
    _set_event(mem, "EVENT_GOT_STARTER")  # not a trainer flag
    result = probe(mem)
    assert result["state"]["trainers_beaten"] == 1
    assert _display(result)["trainers"] == "1 beaten"


def test_trainers_beaten_ignores_static_pokemon_flags():
    mem = _mem()
    _set_event(mem, "EVENT_BEAT_ROUTE12_SNORLAX")
    assert probe(mem)["state"]["trainers_beaten"] == 0


def test_beat_flags_exclude_wild_and_static_pokemon():
    from pimlo.games.pokemon_red.progress import _BEAT_FLAGS

    # 353 EVENT_BEAT_* flags in total, 15 of them for wild or static Pokemon.
    assert len(_BEAT_FLAGS) == 338


def test_reached_includes_brock_flag_and_route_1_map():
    mem = _mem()
    _set_event(mem, "EVENT_BEAT_BROCK")
    mem[SYMBOLS["wCurMap"]] = 12  # ROUTE_1
    reached = probe(mem)["reached"]
    assert "brock" in reached
    assert "route_1" in reached


def test_reached_is_in_catalog_order_and_known():
    mem = _mem()
    for name in ["EVENT_BEAT_BROCK", "EVENT_GOT_STARTER", "EVENT_GOT_POKEDEX"]:
        _set_event(mem, name)
    mem[SYMBOLS["wCurMap"]] = 12
    reached = probe(mem)["reached"]
    assert set(reached) <= set(ALL_IDS)
    assert reached == sorted(reached, key=ALL_IDS.index)


def test_catalog_ids_unique_and_kinds_valid():
    assert len(ALL_IDS) == len(set(ALL_IDS))
    assert {entry["kind"] for entry in CATALOG} <= {"story", "area", "badge", "enemy"}
    assert all(set(entry) == {"id", "label", "kind"} for entry in CATALOG)


def test_probe_result_is_json_serialisable_with_all_bits_set():
    mem = _mem()
    mem[SYMBOLS["wObtainedBadges"]] = 0xFF
    for start, length in [
        (SYMBOLS["wEventFlags"], 320),
        (SYMBOLS["wPokedexOwned"], 19),
        (SYMBOLS["wPokedexSeen"], 19),
        (SYMBOLS["wTownVisitedFlag"], 2),
    ]:
        for addr in range(start, start + length):
            mem[addr] = 0xFF
    mem[SYMBOLS["wPartyCount"]] = 6
    for i in range(6):
        mem[SYMBOLS["wPartySpecies"] + i] = 0xB0
    mem[SYMBOLS["wPartySpecies"] + 6] = 0xFF
    result = probe(mem)
    json.dumps(result)
    assert result["valid"] is True
    assert len(result["state"]["party"]) == 6
    assert result["state"]["badge_count"] == 8


def test_display_keys_are_exact():
    result = probe(_mem())
    assert [row["key"] for row in result["display"]] == [
        "location",
        "badges",
        "party",
        "pokedex",
        "money",
        "trainers",
        "play_clock",
    ]


def test_probe_needs_only_wram_addresses():
    mem = {addr: 0 for addr in range(0xC000, 0xE000)}
    assert probe(mem)["valid"] is False  # zeroed RAM is the title screen: no KeyError
    baseline = _mem()
    for addr in [
        SYMBOLS["wStatusFlags6"],
        SYMBOLS["wPartySpecies"],
        SYMBOLS["wPlayerName"],
        SYMBOLS["wPlayerName"] + 1,
    ]:
        mem[addr] = baseline[addr]
    result = probe(mem)
    assert result["position"] == [0, 0, 0]


def test_power_on_ram_is_not_a_game_state():
    mem = {addr: 0xFF for addr in range(0xC000, 0xE000)}
    result = probe(mem)
    assert result == {"valid": False, "display": NOT_STARTED_DISPLAY}
    json.dumps(result)
    assert in_game(mem) is False


def test_baseline_is_a_game_state():
    assert in_game(_mem()) is True
    assert probe(_mem())["valid"] is True


@pytest.mark.parametrize(
    ("edit"),
    [
        lambda m: m.update({SYMBOLS["wStatusFlags6"]: 0}),  # timer off
        lambda m: m.update({SYMBOLS["wStatusFlags6"]: 0xFE}),  # other status bits only
        lambda m: m.update({SYMBOLS["wCurMap"]: 248}),  # unknown map
        lambda m: m.update(  # party of seven
            {
                SYMBOLS["wPartyCount"]: 7,
                **{SYMBOLS["wPartySpecies"] + i: 0xB0 for i in range(7)},
                SYMBOLS["wPartySpecies"] + 7: 0xFF,
            }
        ),
        lambda m: m.update(  # species not terminated
            {
                SYMBOLS["wPartyCount"]: 1,
                SYMBOLS["wPartySpecies"]: 0xB0,
                SYMBOLS["wPartySpecies"] + 1: 0x00,
            }
        ),
        lambda m: m.update(  # unknown species
            {
                SYMBOLS["wPartyCount"]: 1,
                SYMBOLS["wPartySpecies"]: 0x00,
                SYMBOLS["wPartySpecies"] + 1: 0xFF,
            }
        ),
        lambda m: m.update({SYMBOLS["wPlayerName"] + 1: 0x80}),  # name not terminated
        lambda m: m.update({SYMBOLS["wPlayerName"]: 0x50}),  # empty name
    ],
)
def test_each_check_rejects(edit):
    mem = _mem()
    edit(mem)
    assert in_game(mem) is False


def test_all_badges_is_still_a_game_state():
    mem = _mem()
    mem[SYMBOLS["wObtainedBadges"]] = 0xFF
    assert in_game(mem) is True


def test_intro_state_is_not_a_game_state():
    # New-game intro: the map is already set, but the timer bit is not.
    mem = _mem()
    mem[SYMBOLS["wStatusFlags6"]] = 0
    mem[SYMBOLS["wCurMap"]] = 38
    mem[SYMBOLS["wXCoord"]] = 3
    mem[SYMBOLS["wYCoord"]] = 6
    assert probe(mem)["valid"] is False


def _facts(result):
    return {f["key"]: f for f in result["facts"]}


def _strings(node):
    """Every (field name, str value) pair in a nested facts structure."""
    if isinstance(node, dict):
        for key, value in node.items():
            if isinstance(value, str):
                yield key, value
            else:
                yield from _strings(value)
    elif isinstance(node, list):
        for item in node:
            yield from _strings(item)


def _set_party_charmander(mem) -> None:
    mem[SYMBOLS["wPartyCount"]] = 1
    mem[SYMBOLS["wPartySpecies"]] = 0xB0  # Charmander
    mem[SYMBOLS["wPartySpecies"] + 1] = 0xFF
    mem[SYMBOLS["wPartyMon1Level"]] = 6
    mem[SYMBOLS["wPartyMon1HP"]], mem[SYMBOLS["wPartyMon1HP"] + 1] = 0x00, 0x14  # 20
    mem[SYMBOLS["wPartyMon1MaxHP"]], mem[SYMBOLS["wPartyMon1MaxHP"] + 1] = 0x00, 0x16  # 22


def _set_sprite(mem, x: int, y: int) -> None:
    mem[SYMBOLS["wSpritePlayerStateData1XPixels"]] = x
    mem[SYMBOLS["wSpritePlayerStateData1YPixels"]] = y


def test_location_fact_and_xy():
    mem = _mem()
    mem[SYMBOLS["wXCoord"]] = 18
    mem[SYMBOLS["wYCoord"]] = 4
    result = probe(mem)
    assert _facts(result)["location"] == {
        "key": "location", "area": 0, "name": "Pallet Town", "x": 18, "y": 4,
    }
    assert result["xy"] == [18, 4]


def test_fact_keys_and_order_with_sprite_on_screen():
    mem = _mem()
    _set_sprite(mem, 64, 60)
    result = probe(mem)
    assert [f["key"] for f in result["facts"]] == [
        "location",
        "player_marker",
        "entities",
        "counters",
    ]


def test_no_record_carries_a_sentence():
    mem = _mem()
    _set_sprite(mem, 64, 60)
    mem[SYMBOLS["wSpritePlayerStateData1FacingDirection"]] = 0xC
    _set_party_charmander(mem)
    mem[SYMBOLS["wObtainedBadges"]] = 0b0000_0011
    base = SYMBOLS["wPlayerMoney"]
    mem[base], mem[base + 1], mem[base + 2] = 0x01, 0x23, 0x45
    for fact in probe(mem)["facts"]:
        for field, value in _strings(fact):
            assert field in {"key", "name", "facing"}, (fact, field, value)
    counters = _facts(probe(mem))["counters"]["counters"]
    assert [c["name"] for c in counters] == ["money", "badges", "in battle"]


def test_player_marker_grid_cell_and_facing():
    mem = _mem()
    _set_sprite(mem, 64, 60)
    assert _facts(probe(mem))["player_marker"] == {
        "key": "player_marker", "col": 4, "row": 4, "facing": "down",
    }
    mem[SYMBOLS["wSpritePlayerStateData1FacingDirection"]] = 0x8
    assert _facts(probe(mem))["player_marker"] == {
        "key": "player_marker", "col": 4, "row": 4, "facing": "left",
    }
    mem[SYMBOLS["wSpritePlayerStateData1FacingDirection"]] = 0x5
    assert _facts(probe(mem))["player_marker"] == {"key": "player_marker", "col": 4, "row": 4}


def test_player_marker_absent_when_sprite_not_drawn():
    mem = _mem()
    mem[SYMBOLS["wSpritePlayerStateData1ImageIndex"]] = 0xFF
    _set_sprite(mem, 64, 60)
    assert "player_marker" not in _facts(probe(mem))


def test_player_marker_absent_in_battle():
    mem = _mem()
    _set_sprite(mem, 64, 60)
    mem[SYMBOLS["wIsInBattle"]] = 1
    result = probe(mem)
    facts = _facts(result)
    assert "player_marker" not in facts
    assert facts["counters"]["counters"][2] == {"name": "in battle", "value": 1}
    assert [f["key"] for f in result["facts"]] == ["location", "entities", "counters"]


def test_player_marker_absent_off_the_grid():
    mem = _mem()
    _set_sprite(mem, 200, 60)  # cell 13, past 10 columns
    assert "player_marker" not in _facts(probe(mem))


def test_entities_fact_none_and_one_party_member():
    assert _facts(probe(_mem()))["entities"] == {"key": "entities", "entities": []}
    mem = _mem()
    _set_party_charmander(mem)
    assert _facts(probe(mem))["entities"] == {
        "key": "entities",
        "entities": [{"id": 0xB0, "name": "Charmander",
                      "stats": [{"name": "level", "value": 6}, {"name": "HP", "value": 20, "max": 22}]}],
    }


def test_entity_without_known_species_has_no_name():
    unknown = max(SPECIES_NAMES) + 1
    facts = _facts(_facts_for_party([{"id": unknown, "level": 3, "hp": 9, "max_hp": 9}]))
    assert facts["entities"]["entities"] == [
        {"id": unknown, "stats": [{"name": "level", "value": 3}, {"name": "HP", "value": 9, "max": 9}]}]


def _facts_for_party(party):
    """Facts builder called directly, for party entries a real game state cannot hold."""
    ids = [m.pop("id") for m in party]
    return {"facts": build_facts(_mem(), 0, "Pallet Town", 0, 0, party, ids, 0, 0, "overworld")}


def test_money_and_badges_counters():
    mem = _mem()
    base = SYMBOLS["wPlayerMoney"]
    mem[base], mem[base + 1], mem[base + 2] = 0x01, 0x23, 0x45
    mem[SYMBOLS["wObtainedBadges"]] = 0b0000_0011
    assert _facts(probe(mem))["counters"] == {
        "key": "counters",
        "counters": [{"name": "money", "value": 12345}, {"name": "badges", "value": 2},
                     {"name": "in battle", "value": 0}],
    }


@pytest.mark.parametrize(
    ("value", "in_battle"),
    [
        (0, 0),
        (1, 1),
        (2, 1),
        (0xFF, 0),
        (7, 0),  # unknown phase reads as not in battle
    ],
)
def test_in_battle_counter(value, in_battle):
    mem = _mem()
    mem[SYMBOLS["wIsInBattle"]] = value
    assert _facts(probe(mem))["counters"]["counters"][2] == {"name": "in battle", "value": in_battle}


def test_invalid_probe_has_no_facts_or_xy():
    result = probe({addr: 0 for addr in range(0xC000, 0xE000)})
    assert result["valid"] is False
    assert "facts" not in result
    assert "xy" not in result


# --- ROM tests (real save states) ----------------------------------------------------


def _memory_at(state_blob: bytes, tmp_path: Path) -> dict[int, int]:
    from pimlo.memory import snapshot_memory

    emulator = pytest.importorskip("pimlo.emulator")
    settings = load_settings()
    if not settings.rom_path.exists():
        pytest.skip(f"ROM not found at {settings.rom_path}")
    emu = emulator.RetroEmulator(
        settings.game, INTEGRATION_DIR, settings.rom_path, tmp_path / "work"
    )
    try:
        emu.restore(state_blob)
        return snapshot_memory(emu.read_memory, emu.platform.regions)
    finally:
        emu.close()


def _gz(path: Path) -> bytes:
    if not path.exists():
        pytest.skip(f"{path.name}: save states are not in the repository; put them back locally to run this")
    return gzip.decompress(path.read_bytes())


@pytest.mark.rom
def test_rom_integration_start_state(tmp_path):
    result = probe(_memory_at(_gz(INTEGRATION_DIR / "start.state"), tmp_path))
    assert result["valid"] is True
    assert result["position"][0] == 38
    assert result["state"]["party"] == []
    assert result["state"]["money"] == 3000
    assert result["state"]["badge_count"] == 0
    assert result["reached"] == []


@pytest.mark.rom
def test_rom_oaks_lab_starter(tmp_path):
    result = probe(_memory_at(_gz(DATA / "oaks-lab-starter.state.gz"), tmp_path))
    state = result["state"]
    assert result["valid"] is True
    assert result["position"] == [40, 4, 1]
    assert result["area"] == {"id": "40", "label": "Oaks Lab"}
    assert len(state["party"]) == 1
    mon = state["party"][0]
    assert mon["species"] == "Charmander"
    assert mon["level"] == 6
    assert 0 < mon["hp"] <= mon["max_hp"]
    assert state["money"] == 3175
    assert state["dex_owned"] == 1
    assert state["dex_seen"] == 2
    assert state["towns_visited"] == ["Pallet Town"]
    assert state["play_clock_s"] == 5 * 3600 + 54 * 60 + 17
    assert result["phase"] == "overworld"
    assert state["event_flags_set"] == 6
    assert "got_starter" in result["reached"]
    assert "rival_lab" in result["reached"]
    assert state["badge_count"] == 0


@pytest.mark.rom
def test_rom_pallet_town(tmp_path):
    result = probe(_memory_at(_gz(DATA / "pallet-town.state.gz"), tmp_path))
    state = result["state"]
    assert result["valid"] is True
    assert result["position"] == [0, 18, 4]
    assert state["party"][0]["species"] == "Charmander"
    assert state["party"][0]["level"] == 6
    assert state["money"] == 3175
    assert state["play_clock_s"] // 3600 == 11


def _drawn_cell(mem) -> tuple[int, int]:
    """Grid cell of the centre of the 16x16 player block drawn by shadow OAM sprites 0-3."""
    base = SYMBOLS["wShadowOAM"]
    ys = [mem[base + 4 * i] - 16 for i in range(4)]
    xs = [mem[base + 4 * i + 1] - 8 for i in range(4)]
    return ((min(xs) + 8) // 16, (min(ys) + 8) // 16)


@pytest.mark.rom
def test_rom_facts_start_state(tmp_path):
    mem = _memory_at(_gz(INTEGRATION_DIR / "start.state"), tmp_path)
    facts = _facts(probe(mem))
    assert facts["location"]["area"] == 38 and facts["location"]["name"] == "Reds House 2F"
    assert facts["player_marker"] == {"key": "player_marker", "col": 4, "row": 4, "facing": "up"}
    assert facts["entities"] == {"key": "entities", "entities": []}
    assert _drawn_cell(mem) == (4, 4)


@pytest.mark.rom
def test_rom_facts_pallet_town(tmp_path):
    mem = _memory_at(_gz(DATA / "pallet-town.state.gz"), tmp_path)
    result = probe(mem)
    facts = _facts(result)
    assert facts["location"] == {"key": "location", "area": 0, "name": "Pallet Town", "x": 18, "y": 4}
    assert result["xy"] == [18, 4]
    assert facts["player_marker"] == {"key": "player_marker", "col": 4, "row": 4, "facing": "down"}
    (mon,) = facts["entities"]["entities"]
    assert mon["name"] == "Charmander" and mon["stats"][0] == {"name": "level", "value": 6}
    assert mon["stats"][1]["name"] == "HP" and 0 < mon["stats"][1]["value"] <= mon["stats"][1]["max"]
    assert _drawn_cell(mem) == (4, 4)


@pytest.mark.rom
def test_rom_facts_oaks_lab_hides_marker(tmp_path):
    mem = _memory_at(_gz(DATA / "oaks-lab-starter.state.gz"), tmp_path)
    facts = _facts(probe(mem))
    assert "player_marker" not in facts
    assert facts["location"] == {"key": "location", "area": 40, "name": "Oaks Lab", "x": 4, "y": 1}
    assert mem[SYMBOLS["wShadowOAM"]] - 16 >= 144  # sprite 0 drawn below the screen


@pytest.mark.rom
def test_rom_power_on_to_new_game_intro_is_never_a_game_state(tmp_path):
    from pimlo.memory import snapshot_memory

    emulator = pytest.importorskip("pimlo.emulator")
    settings = load_settings()
    if not settings.rom_path.exists():
        pytest.skip(f"ROM not found at {settings.rom_path}")
    emu = emulator.RetroEmulator(
        settings.game, INTEGRATION_DIR, settings.rom_path, tmp_path / "work"
    )
    seen_maps: list[int] = []
    try:
        for f in range(1500):
            if f % 8 == 0:
                mem = snapshot_memory(emu.read_memory, emu.platform.regions)
                assert probe(mem)["valid"] is False, f"frame {f} passed as a game state"
                seen_maps.append(mem[SYMBOLS["wCurMap"]])
            pressed = frozenset()
            if f > 600 and f % 40 == 0:
                pressed = (
                    frozenset({"START"})
                    if f < 1200 and f % 80 == 0
                    else frozenset({"A"})
                )
            emu.step(pressed)
    finally:
        emu.close()
    assert seen_maps[0] == 255, f"power-on map was {seen_maps[0]}, expected 0xFF RAM"
    assert 38 in seen_maps, (
        f"intro never reached map 38; seen maps: {sorted(set(seen_maps))}"
    )


def test_starter_dex_page_is_not_a_second_pokemon():
    mem = _mem()
    mem[SYMBOLS["wCurMap"]] = 40  # Oak's lab
    mem[SYMBOLS["wPokedexOwned"]] = 0b01001011  # StarterDex: 4 starters owned, no starter yet
    r = probe(mem)
    assert r["state"]["dex_owned"] == 4
    assert "second_mon" not in r["reached"]


def test_second_pokemon_after_the_starter():
    mem = _mem()
    _set_event(mem, "EVENT_GOT_STARTER")
    mem[SYMBOLS["wPokedexOwned"]] = 0b00001001  # 2 owned
    assert "second_mon" in probe(mem)["reached"]

    mem[SYMBOLS["wPokedexOwned"]] = 0b00001000  # 1 owned
    assert "second_mon" not in probe(mem)["reached"]
