import json

from pimlo.games.pokemon_red import INTEGRATION_DIR

STATS = ["current_hp", "max_hp", "attack", "defense", "speed", "special"]


def test_hp_and_stats_are_big_endian():
    info = json.loads((INTEGRATION_DIR / "data.json").read_text())["info"]
    names = [f"party{n}_{s}" for n in range(1, 7) for s in STATS] + ["battle_enemy_hp"]
    names += [f"battle_player_{s}" for s in STATS]
    wrong = {n: info[n]["type"] for n in names if info[n]["type"] != ">u2"}
    assert not wrong
