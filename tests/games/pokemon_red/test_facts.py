import pytest

from pimlo.games.pokemon_red.facts import BattleFacts, PartyMon, read_facts


def fake(values):
    return lambda name: values.get(name, 0)


def test_money_is_bcd():
    f = read_facts(fake({"money_byte1": 0x01, "money_byte2": 0x23, "money_byte3": 0x45}))
    assert f.money == 12345
    assert read_facts(fake({"money_byte1": 0x99, "money_byte2": 0x99, "money_byte3": 0x99})).money == 999999


def test_badges_counts_bits():
    assert read_facts(fake({"badges": 0b00000011})).badges == 2


def test_party_reads_only_party_count_slots():
    f = read_facts(fake({"party_count": 1, "party1_species": 176, "party1_level": 5,
                         "party1_current_hp": 19, "party1_max_hp": 19, "party2_level": 99}))
    assert f.party == (PartyMon(176, 5, 19, 19),)


def test_party_count_clamped_to_six():
    assert len(read_facts(fake({"party_count": 255})).party) == 6


def test_no_battle_when_kind_zero():
    assert read_facts(fake({"battle_kind": 0})).battle is None


def test_battle_facts_when_in_battle():
    f = read_facts(fake({"battle_kind": 1, "battle_enemy_species_internal": 36,
                         "battle_enemy_level": 3, "battle_enemy_hp": 13}))
    assert f.battle == BattleFacts(1, 36, 3, 13)


def test_position_and_map():
    f = read_facts(fake({"current_map": 38, "player_x": 5, "player_y": 6}))
    assert (f.map_id, f.x, f.y) == (38, 5, 6)


@pytest.mark.rom
def test_party_hp_is_plausible(emu_at_start_state):
    f = read_facts(emu_at_start_state.ram)
    if not f.party:
        pytest.xfail("no party in start.state; verified in Plan 2 after starter")
    for m in f.party:
        assert 0 <= m.hp <= m.max_hp <= 999 and 1 <= m.level <= 100
