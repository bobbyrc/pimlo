import gzip
import json
from collections import defaultdict
from pathlib import Path

import pytest

from pimlo.config import load_settings
from pimlo.games.pokemon_red import INTEGRATION_DIR
from pimlo.games.pokemon_red.progress import CATALOG, probe
from pimlo.games.pokemon_red.tables import EVENT_FLAGS, SYMBOLS

DATA = Path(__file__).parent / "states"
ALL_IDS = [entry["id"] for entry in CATALOG]


def _mem() -> defaultdict[int, int]:
    return defaultdict(int)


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


def test_party_count_clamps_to_six():
    mem = _mem()
    mem[SYMBOLS["wPartyCount"]] = 255
    assert len(probe(mem)["state"]["party"]) == 6


def test_party_reads_hp_big_endian_with_stride():
    mem = _mem()
    stride = SYMBOLS["wPartyMon2"] - SYMBOLS["wPartyMon1"]
    mem[SYMBOLS["wPartyCount"]] = 2
    mem[SYMBOLS["wPartySpecies"]] = 0x99  # Bulbasaur
    mem[SYMBOLS["wPartySpecies"] + 1] = 0xB0  # Charmander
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
    mem = {addr: 0xFF for addr in range(0xC000, 0xE000)}
    result = probe(mem)
    json.dumps(result)
    assert result["state"]["party"] and len(result["state"]["party"]) == 6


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
    result = probe(mem)
    assert result["position"] == [0, 0, 0]


# --- ROM tests (real save states) ----------------------------------------------------


def _memory_at(state_blob: bytes, tmp_path: Path) -> dict[int, int]:
    from pimlo.memory import REGIONS, snapshot_memory

    emulator = pytest.importorskip("pimlo.emulator")
    settings = load_settings()
    if not settings.rom_path.exists():
        pytest.skip(f"ROM not found at {settings.rom_path}")
    emu = emulator.RetroEmulator(
        settings.game, INTEGRATION_DIR, settings.rom_path, tmp_path / "work"
    )
    try:
        emu.restore(state_blob)
        return snapshot_memory(emu.read_memory, REGIONS["GameBoy"])
    finally:
        emu.close()


def _gz(path: Path) -> bytes:
    return gzip.decompress(path.read_bytes())


@pytest.mark.rom
def test_rom_integration_start_state(tmp_path):
    result = probe(_memory_at(_gz(INTEGRATION_DIR / "start.state"), tmp_path))
    assert result["position"][0] == 38
    assert result["state"]["party"] == []
    assert result["state"]["money"] == 3000
    assert result["state"]["badge_count"] == 0
    assert result["reached"] == []


@pytest.mark.rom
def test_rom_oaks_lab_starter(tmp_path):
    result = probe(_memory_at(_gz(DATA / "oaks-lab-starter.state.gz"), tmp_path))
    state = result["state"]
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
    assert result["position"] == [0, 18, 4]
    assert state["party"][0]["species"] == "Charmander"
    assert state["party"][0]["level"] == 6
    assert state["money"] == 3175
    assert state["play_clock_s"] // 3600 == 11
