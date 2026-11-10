"""Game-side progress reader for Pokemon Red.

Read-only observation of RAM: it turns raw bytes into a readable state, a display list and the
milestones reached so far. It is pure (no state kept between calls). Only its "facts" list reaches
the model (owner ruling 2026-11-10: plain facts about the current state, each behind its own run
setting); everything else is never shown to it. Until RAM holds a real in-game state (see in_game)
it reports only that the game has not started.
"""

from collections.abc import Mapping

from pimlo.games.pokemon_red.tables import (
    EVENT_FLAGS,
    MAP_IDS,
    MAP_NAMES,
    SPECIES_NAMES,
    SYMBOLS,
)

# Addresses come from the generated symbol table (pret/pokered pokered.sym), never hand-typed.
_CUR_MAP = SYMBOLS["wCurMap"]
_X = SYMBOLS["wXCoord"]
_Y = SYMBOLS["wYCoord"]
_BADGES = SYMBOLS["wObtainedBadges"]
_PARTY_COUNT = SYMBOLS["wPartyCount"]
_PARTY_SPECIES = SYMBOLS["wPartySpecies"]
_PARTY_HP = SYMBOLS["wPartyMon1HP"]
_PARTY_LEVEL = SYMBOLS["wPartyMon1Level"]
_PARTY_MAX_HP = SYMBOLS["wPartyMon1MaxHP"]
_PARTY_STRIDE = SYMBOLS["wPartyMon2"] - SYMBOLS["wPartyMon1"]
_MONEY = SYMBOLS["wPlayerMoney"]
_DEX_OWNED = SYMBOLS["wPokedexOwned"]
_DEX_SEEN = SYMBOLS["wPokedexSeen"]
_IN_BATTLE = SYMBOLS["wIsInBattle"]
_PLAY_HOURS = SYMBOLS["wPlayTimeHours"]
_PLAY_MINUTES = SYMBOLS["wPlayTimeMinutes"]
_PLAY_SECONDS = SYMBOLS["wPlayTimeSeconds"]
_TOWNS = SYMBOLS["wTownVisitedFlag"]
_EVENTS = SYMBOLS["wEventFlags"]
_STATUS_FLAGS6 = SYMBOLS["wStatusFlags6"]
_PLAYER_NAME = SYMBOLS["wPlayerName"]
_SPRITE_IMAGE = SYMBOLS["wSpritePlayerStateData1ImageIndex"]  # 0xFF: the player's sprite is not drawn
_SPRITE_Y = SYMBOLS["wSpritePlayerStateData1YPixels"]  # screen pixels of the sprite's top-left corner
_SPRITE_X = SYMBOLS["wSpritePlayerStateData1XPixels"]
_SPRITE_FACING = SYMBOLS["wSpritePlayerStateData1FacingDirection"]
_GRID_PX = 16  # the harness draws its screenshot grid every 16 pixels (pimlo.screen.grid_png)
_GRID_COLS, _GRID_ROWS = 10, 9  # 160 x 144 screen
_FACING = {0x0: "down", 0x4: "up", 0x8: "left", 0xC: "right"}
_BATTLE_TEXT = {"overworld": "not in a battle", "wild_battle": "in a wild battle",
                "trainer_battle": "in a trainer battle", "blacked_out": "just lost a battle"}
# BIT_GAME_TIMER_COUNTING: set by SpecialEnterMap on entering the overworld
_GAME_TIMER_BIT = 0
_NAME_LENGTH = 11
_NAME_END = 0x50
_PARTY_END = 0xFF
NOT_STARTED_DISPLAY = [
    {"key": "status", "label": "Status", "value": "Game not started yet"}
]

_DEX_COUNT = 151  # bit 151 of the 19-byte dex field is not a Pokemon
_EVENT_BYTES = 320
_TOWN_COUNT = 11
_PARTY_MAX = 6

_BADGE_NAMES = [
    "Boulder Badge",
    "Cascade Badge",
    "Thunder Badge",
    "Rainbow Badge",
    "Soul Badge",
    "Marsh Badge",
    "Volcano Badge",
    "Earth Badge",
]
_PHASES = {0: "overworld", 1: "wild_battle", 2: "trainer_battle", 0xFF: "blacked_out"}
# EVENT_BEAT_* flags for wild or static Pokémon, not trainers.
_NOT_TRAINERS = (
    "ARTICUNO",
    "ZAPDOS",
    "MOLTRES",
    "MEWTWO",
    "SNORLAX",
    "VOLTORB",
    "GHOST_MAROWAK",
)
_BEAT_FLAGS = [
    flag
    for name, flag in EVENT_FLAGS.items()
    if name.startswith("EVENT_BEAT_") and not any(s in name for s in _NOT_TRAINERS)
]

# (id, label, kind, detection). Detection: ("flag", EVENT_NAME) | ("town", MAP_NAME) |
# ("map", MAP_NAME) | ("badge", bit) | ("dex_owned", n): n owned, counted only once the starter was received.
_MILESTONES: list[tuple[str, str, str, tuple]] = [
    ("got_starter", "Chose a first Pokémon", "story", ("flag", "EVENT_GOT_STARTER")),
    ("rival_lab", "Fought the rival in Oak's lab", "story", ("flag", "EVENT_BATTLED_RIVAL_IN_OAKS_LAB")),
    ("route_1", "Route 1", "area", ("map", "ROUTE_1")),
    ("viridian_city", "Viridian City", "area", ("town", "VIRIDIAN_CITY")),
    ("got_parcel", "Got Oak's Parcel", "story", ("flag", "EVENT_GOT_OAKS_PARCEL")),
    ("delivered_parcel", "Delivered Oak's Parcel", "story", ("flag", "EVENT_OAK_GOT_PARCEL")),
    ("got_pokedex", "Got the Pokédex", "story", ("flag", "EVENT_GOT_POKEDEX")),
    ("second_mon", "Caught a second Pokémon", "story", ("dex_owned", 2)),
    ("rival_route22", "Beat the rival on Route 22", "enemy", ("flag", "EVENT_BEAT_ROUTE22_RIVAL_1ST_BATTLE")),
    ("viridian_forest", "Viridian Forest", "area", ("map", "VIRIDIAN_FOREST")),
    ("pewter_city", "Pewter City", "area", ("town", "PEWTER_CITY")),
    ("brock", "Beat Brock", "enemy", ("flag", "EVENT_BEAT_BROCK")),
    ("boulder_badge", "Boulder Badge", "badge", ("badge", 0)),
    ("mt_moon", "Mt. Moon", "area", ("map", "MT_MOON_1F")),
    ("cerulean_city", "Cerulean City", "area", ("town", "CERULEAN_CITY")),
    ("rival_cerulean", "Beat the rival in Cerulean", "enemy", ("flag", "EVENT_BEAT_CERULEAN_RIVAL")),
    ("misty", "Beat Misty", "enemy", ("flag", "EVENT_BEAT_MISTY")),
    ("cascade_badge", "Cascade Badge", "badge", ("badge", 1)),
    ("vermilion_city", "Vermilion City", "area", ("town", "VERMILION_CITY")),
    ("ss_anne", "S.S. Anne", "area", ("map", "SS_ANNE_1F")),
    ("got_hm01", "Got HM01 (Cut)", "story", ("flag", "EVENT_GOT_HM01")),
    ("lt_surge", "Beat Lt. Surge", "enemy", ("flag", "EVENT_BEAT_LT_SURGE")),
    ("thunder_badge", "Thunder Badge", "badge", ("badge", 2)),
    ("rock_tunnel", "Rock Tunnel", "area", ("map", "ROCK_TUNNEL_1F")),
    ("lavender_town", "Lavender Town", "area", ("town", "LAVENDER_TOWN")),
    ("celadon_city", "Celadon City", "area", ("town", "CELADON_CITY")),
    ("erika", "Beat Erika", "enemy", ("flag", "EVENT_BEAT_ERIKA")),
    ("rainbow_badge", "Rainbow Badge", "badge", ("badge", 3)),
    ("pokemon_tower", "Pokémon Tower", "area", ("map", "POKEMON_TOWER_1F")),
    ("rival_tower", "Beat the rival in Pokémon Tower", "enemy", ("flag", "EVENT_BEAT_POKEMON_TOWER_RIVAL")),
    ("got_poke_flute", "Got the Poké Flute", "story", ("flag", "EVENT_GOT_POKE_FLUTE")),
    ("fuchsia_city", "Fuchsia City", "area", ("town", "FUCHSIA_CITY")),
    ("safari_zone", "Safari Zone", "area", ("map", "SAFARI_ZONE_CENTER")),
    ("koga", "Beat Koga", "enemy", ("flag", "EVENT_BEAT_KOGA")),
    ("soul_badge", "Soul Badge", "badge", ("badge", 4)),
    ("saffron_city", "Saffron City", "area", ("town", "SAFFRON_CITY")),
    ("silph_co", "Silph Co.", "area", ("map", "SILPH_CO_1F")),
    ("rival_silph", "Beat the rival in Silph Co.", "enemy", ("flag", "EVENT_BEAT_SILPH_CO_RIVAL")),
    ("giovanni_silph", "Beat Giovanni in Silph Co.", "enemy", ("flag", "EVENT_BEAT_SILPH_CO_GIOVANNI")),
    ("sabrina", "Beat Sabrina", "enemy", ("flag", "EVENT_BEAT_SABRINA")),
    ("marsh_badge", "Marsh Badge", "badge", ("badge", 5)),
    ("seafoam_islands", "Seafoam Islands", "area", ("map", "SEAFOAM_ISLANDS_1F")),
    ("cinnabar_island", "Cinnabar Island", "area", ("town", "CINNABAR_ISLAND")),
    ("pokemon_mansion", "Pokémon Mansion", "area", ("map", "POKEMON_MANSION_1F")),
    ("blaine", "Beat Blaine", "enemy", ("flag", "EVENT_BEAT_BLAINE")),
    ("volcano_badge", "Volcano Badge", "badge", ("badge", 6)),
    ("giovanni_gym", "Beat Giovanni at the Viridian Gym", "enemy", ("flag", "EVENT_BEAT_VIRIDIAN_GYM_GIOVANNI")),
    ("earth_badge", "Earth Badge", "badge", ("badge", 7)),
    ("victory_road", "Victory Road", "area", ("map", "VICTORY_ROAD_1F")),
    ("indigo_plateau", "Indigo Plateau", "area", ("town", "INDIGO_PLATEAU")),
    ("lorelei", "Beat Lorelei", "enemy", ("flag", "EVENT_BEAT_LORELEIS_ROOM_TRAINER_0")),
    ("bruno", "Beat Bruno", "enemy", ("flag", "EVENT_BEAT_BRUNOS_ROOM_TRAINER_0")),
    ("agatha", "Beat Agatha", "enemy", ("flag", "EVENT_BEAT_AGATHAS_ROOM_TRAINER_0")),
    ("lance", "Beat Lance", "enemy", ("flag", "EVENT_BEAT_LANCE")),
    ("champion", "Beat the Champion", "enemy", ("flag", "EVENT_BEAT_CHAMPION_RIVAL")),
    ("hall_of_fame", "Hall of Fame", "area", ("map", "HALL_OF_FAME")),
]  # fmt: skip

CATALOG: list[dict] = [
    {"id": i, "label": label, "kind": kind} for i, label, kind, _ in _MILESTONES
]


def _bit(memory: Mapping[int, int], base: int, n: int) -> bool:
    """Bit n of a flag field: byte n // 8 from base, bit n % 8."""
    return bool(memory[base + n // 8] >> (n % 8) & 1)


def _bcd(byte: int) -> int:
    return (byte >> 4) * 10 + (byte & 0x0F)


def _u16_be(memory: Mapping[int, int], addr: int) -> int:
    return memory[addr] << 8 | memory[addr + 1]


def _holds(test: tuple, memory: Mapping[int, int], dex_owned: int) -> bool:
    kind = test[0]
    if kind == "flag":
        return _bit(memory, _EVENTS, EVENT_FLAGS[test[1]])
    if kind == "town":
        return _bit(memory, _TOWNS, MAP_IDS[test[1]])
    if kind == "map":
        return memory[_CUR_MAP] == MAP_IDS[test[1]]
    if kind == "badge":
        return bool(memory[_BADGES] >> test[1] & 1)
    if kind == "dex_owned":
        # StarterDex (pokered engine/events/starter_dex.asm) marks 4 species owned while a starter's
        # dex page is shown, before EVENT_GOT_STARTER; a real count only exists after the starter.
        return dex_owned >= test[1] and _bit(memory, _EVENTS, EVENT_FLAGS["EVENT_GOT_STARTER"])
    raise ValueError(f"unknown detection {test!r}")


def in_game(memory: Mapping[int, int]) -> bool:
    """True once RAM holds a real in-game state. At power-on work RAM reads 0xFF; the title
    screen and the new-game intro have it zeroed (the intro already sets the map), and the game
    timer bit is set only when the player first enters the overworld (or after Continue)."""
    if not memory[_STATUS_FLAGS6] >> _GAME_TIMER_BIT & 1:
        return False
    if memory[_CUR_MAP] not in MAP_NAMES:
        return False
    count = memory[_PARTY_COUNT]
    if count > _PARTY_MAX:
        return False
    if any(memory[_PARTY_SPECIES + i] not in SPECIES_NAMES for i in range(count)):
        return False
    if memory[_PARTY_SPECIES + count] != _PARTY_END:
        return False
    name = [memory[_PLAYER_NAME + i] for i in range(_NAME_LENGTH)]
    return _NAME_END in name and name.index(_NAME_END) >= 1


def probe(memory: Mapping[int, int]) -> dict:
    """Read progress from RAM bytes (address -> value) for 0xC000-0xDFFF. Until RAM holds a real
    game state the result is only {"valid": False, "display": [...]}: no state, position, area,
    phase or reached milestones."""
    if not in_game(memory):
        return {"valid": False, "display": [dict(row) for row in NOT_STARTED_DISPLAY]}
    return _read(memory)


def _facts(memory: Mapping[int, int], map_name: str, x: int, y: int, party: list[dict], money: int,
           badge_count: int, phase: str) -> list[dict]:
    """Plain facts about the current state for the turn prompt (owner ruling 2026-11-10), each shown only
    while its run setting facts_<key> is on. Facts only: never advice, milestones or what to do next."""
    facts = [{"key": "location", "label": "Position on the map",
              "value": f"{map_name}, map x {x}, map y {y} (one step right adds 1 to map x, one step down adds 1 to map y)"}]
    col = (memory[_SPRITE_X] + _GRID_PX // 2) // _GRID_PX  # the cell holding the sprite's centre
    row = (memory[_SPRITE_Y] + _GRID_PX // 2) // _GRID_PX
    if (memory[_SPRITE_IMAGE] != 0xFF and phase == "overworld"
            and 0 <= col < _GRID_COLS and 0 <= row < _GRID_ROWS):
        facing = _FACING.get(memory[_SPRITE_FACING])
        value = (f"the figure in grid column {col}, row {row}" + (f", facing {facing}" if facing else "")
                 + "; the view follows you, so this cell stays the same as you walk and your steps show in map x and y")
        facts.append({"key": "player_marker", "label": "You in the picture", "value": value})
    if party:
        lead = party[0]
        party_text = (f"{len(party)} in party; lead {lead['species']} level {lead['level']}, "
                      f"HP {lead['hp']}/{lead['max_hp']}")
    else:
        party_text = "none"
    facts.append({"key": "party", "label": "Party", "value": party_text})
    facts.append({"key": "money", "label": "Money", "value": str(money)})
    facts.append({"key": "badges", "label": "Badges", "value": str(badge_count)})
    if phase in _BATTLE_TEXT:
        facts.append({"key": "battle", "label": "Battle", "value": _BATTLE_TEXT[phase]})
    return facts


def _read(memory: Mapping[int, int]) -> dict:
    map_id = memory[_CUR_MAP]
    x, y = memory[_X], memory[_Y]
    map_name = MAP_NAMES.get(map_id, f"Map {map_id}")

    raw_badges = memory[_BADGES]
    badges = [name for bit, name in enumerate(_BADGE_NAMES) if raw_badges >> bit & 1]

    party = []
    for i in range(min(memory[_PARTY_COUNT], _PARTY_MAX)):
        species_id = memory[_PARTY_SPECIES + i]
        party.append(
            {
                "species": SPECIES_NAMES.get(species_id, f"#{species_id}"),
                "level": memory[_PARTY_LEVEL + i * _PARTY_STRIDE],
                "hp": _u16_be(memory, _PARTY_HP + i * _PARTY_STRIDE),
                "max_hp": _u16_be(memory, _PARTY_MAX_HP + i * _PARTY_STRIDE),
            }
        )

    money = 0
    for addr in range(_MONEY, _MONEY + 3):
        money = money * 100 + _bcd(memory[addr])

    dex_owned = sum(_bit(memory, _DEX_OWNED, i) for i in range(_DEX_COUNT))
    dex_seen = sum(_bit(memory, _DEX_SEEN, i) for i in range(_DEX_COUNT))

    hours, minutes, seconds = (
        memory[_PLAY_HOURS],
        memory[_PLAY_MINUTES],
        memory[_PLAY_SECONDS],
    )
    play_clock_s = hours * 3600 + minutes * 60 + seconds

    towns_visited = [
        MAP_NAMES[i] for i in range(_TOWN_COUNT) if _bit(memory, _TOWNS, i)
    ]
    trainers_beaten = sum(_bit(memory, _EVENTS, flag) for flag in _BEAT_FLAGS)
    event_flags_set = sum(
        memory[addr].bit_count() for addr in range(_EVENTS, _EVENTS + _EVENT_BYTES)
    )

    phase = _PHASES.get(memory[_IN_BATTLE], "unknown")

    state = {
        "map_id": map_id,
        "map": map_name,
        "x": x,
        "y": y,
        "badges": badges,
        "badge_count": len(badges),
        "party": party,
        "money": money,
        "dex_owned": dex_owned,
        "dex_seen": dex_seen,
        "phase": phase,
        "play_clock_s": play_clock_s,
        "towns_visited": towns_visited,
        "trainers_beaten": trainers_beaten,
        "event_flags_set": event_flags_set,
    }

    party_text = ", ".join(f"{m['species']} L{m['level']}" for m in party) or "none"
    display = [
        {"key": "location", "label": "Location", "value": f"{map_name} ({x}, {y})"},
        {"key": "badges", "label": "Badges", "value": f"{len(badges)}/8"},
        {"key": "party", "label": "Party", "value": party_text},
        {
            "key": "pokedex",
            "label": "Pokédex",
            "value": f"{dex_owned} owned · {dex_seen} seen",
        },
        {"key": "money", "label": "Money", "value": f"₽{money}"},
        {"key": "trainers", "label": "Trainers", "value": f"{trainers_beaten} beaten"},
        {"key": "play_clock", "label": "Play clock", "value": f"{hours}:{minutes:02d}"},
    ]

    reached = [i for i, _, _, test in _MILESTONES if _holds(test, memory, dex_owned)]

    return {
        "valid": True,
        "state": state,
        "display": display,
        "position": [map_id, x, y],
        "area": {"id": str(map_id), "label": map_name},
        "phase": phase,
        "reached": reached,
        "facts": _facts(memory, map_name, x, y, party, money, len(badges), phase),
        "xy": [x, y],
    }
