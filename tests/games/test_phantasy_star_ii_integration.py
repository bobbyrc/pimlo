"""The Genesis integration is data only and the game catalog matches it by the Rev A ROM hash."""

from pimlo import runs
from pimlo.runs import find_game, game_roots

REV_A_SHA1 = "0711080e968490a6b8c5fafbb9db3e62ba597231"  # Phantasy Star II (USA, Europe) (Rev A), No-Intro
GAME_ID = "PhantasyStarII-Genesis-v0"


def test_integration_is_data_only():
    folder = game_roots()[0] / "phantasy_star_ii" / "integration" / GAME_ID
    assert sorted(p.name for p in folder.iterdir()) == ["data.json", "metadata.json", "rom.sha", "scenario.json"]
    assert (folder / "rom.sha").read_text().split() == [REV_A_SHA1]


def test_catalog_finds_it_and_matches_the_rev_a_hash(tmp_path, monkeypatch):
    roms = tmp_path / "roms"
    roms.mkdir()
    fake = roms / "ps2.md"
    fake.write_bytes(b"not the real ROM")  # the ROM is never committed; its hash is patched in
    monkeypatch.setattr(runs, "rom_sha1", lambda p: REV_A_SHA1 if p == fake else "0" * 40)
    game = find_game(GAME_ID, roms)
    assert game is not None
    assert game.rom_path == fake
    assert game.supported is True
    assert game.integration_dir == game_roots()[0] / "phantasy_star_ii" / "integration" / GAME_ID
