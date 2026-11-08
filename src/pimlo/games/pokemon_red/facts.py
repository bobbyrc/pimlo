"""Game facts (map, position, money, badges, party, battle) read from RAM by variable name."""

from collections.abc import Callable
from dataclasses import dataclass


@dataclass(frozen=True)
class PartyMon:
    species_id: int
    level: int
    hp: int
    max_hp: int


@dataclass(frozen=True)
class BattleFacts:
    kind: int
    enemy_species_id: int
    enemy_level: int
    enemy_hp: int


@dataclass(frozen=True)
class Facts:
    map_id: int
    x: int
    y: int
    badges: int
    money: int
    party: tuple[PartyMon, ...]
    battle: BattleFacts | None


def _bcd(byte: int) -> int:
    return (byte >> 4) * 10 + (byte & 0x0F)


def read_facts(ram: Callable[[str], int]) -> Facts:
    # Gen 1 stores money as 3 bytes of binary-coded decimal, most significant byte first.
    money = _bcd(ram("money_byte1")) * 10000 + _bcd(ram("money_byte2")) * 100 + _bcd(ram("money_byte3"))
    party = tuple(
        PartyMon(
            species_id=ram(f"party{i}_species"),
            level=ram(f"party{i}_level"),
            hp=ram(f"party{i}_current_hp"),
            max_hp=ram(f"party{i}_max_hp"),
        )
        for i in range(1, min(ram("party_count"), 6) + 1)
    )
    battle = None
    if ram("battle_kind") != 0:
        battle = BattleFacts(
            kind=ram("battle_kind"),
            enemy_species_id=ram("battle_enemy_species_internal"),
            enemy_level=ram("battle_enemy_level"),
            enemy_hp=ram("battle_enemy_hp"),
        )
    return Facts(
        map_id=ram("current_map"),
        x=ram("player_x"),
        y=ram("player_y"),
        badges=ram("badges").bit_count(),
        money=money,
        party=party,
        battle=battle,
    )
