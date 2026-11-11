"""RunStore and list_games: runs on disk, the game catalog, atomic writes."""

import hashlib
import json
import os
import shutil
from pathlib import Path

import pytest
import stable_retro

from pimlo import runs
from pimlo.config import load_settings
from pimlo.emulator import RetroEmulator, rom_extensions, rom_sha1
from pimlo.runs import RunStore, clean_name, find_game, game_roots, list_games, make_integrations


def make_integration(root, game_id, sha=None):
    d = root / game_id
    d.mkdir(parents=True)
    line = f"{sha} *rom.gb\n" if sha else "0" * 40 + " *rom.gb\n"
    (d / "rom.sha").write_text(line)
    return d


# --- RunStore ---------------------------------------------------------------


def test_create_list_get(tmp_path):
    store = RunStore(tmp_path)
    run = store.create("PokemonRed-GameBoy", "My Red Run")
    assert run.game == "PokemonRed-GameBoy"
    assert run.name == "My Red Run"
    assert run.dir == tmp_path / "runs" / run.id
    assert json.loads((run.dir / "run.json").read_text()) == {
        "id": run.id, "name": "My Red Run", "game": "PokemonRed-GameBoy", "created": run.created,
    }
    assert store.get(run.id) == run
    assert store.list() == [run]


def test_list_is_oldest_first(tmp_path):
    store = RunStore(tmp_path)
    first = store.create("G-GameBoy", "first")
    second = store.create("G-GameBoy", "second")
    second_created = second.created
    assert [r.id for r in store.list()] == [first.id, second.id]
    assert second_created >= first.created


def test_get_unknown_raises_key_error(tmp_path):
    with pytest.raises(KeyError):
        RunStore(tmp_path).get("nope-20260101-000000")


def test_get_rejects_path_like_id(tmp_path):
    with pytest.raises(KeyError):
        RunStore(tmp_path).get("../runs")


def test_current_is_none_until_set(tmp_path):
    store = RunStore(tmp_path)
    run = store.create("G-GameBoy", "a")
    assert store.current() is None
    store.set_current(run.id)
    assert store.current() == run


def test_set_current_unknown_raises_key_error(tmp_path):
    with pytest.raises(KeyError):
        RunStore(tmp_path).set_current("nope-20260101-000000")


def test_rename_rewrites_run_json(tmp_path):
    store = RunStore(tmp_path)
    run = store.create("G-GameBoy", "old")
    renamed = store.rename(run.id, "new name")
    assert renamed.name == "new name"
    assert renamed.id == run.id
    assert store.get(run.id).name == "new name"


def test_rename_unknown_raises_key_error(tmp_path):
    with pytest.raises(KeyError):
        RunStore(tmp_path).rename("nope-20260101-000000", "x")


def test_archive_moves_run_out_of_list(tmp_path):
    store = RunStore(tmp_path)
    keep = store.create("G-GameBoy", "keep")
    gone = store.create("G-GameBoy", "gone")
    store.set_current(keep.id)
    store.archive(gone.id)
    assert [r.id for r in store.list()] == [keep.id]
    assert (tmp_path / "runs" / ".archive" / gone.id / "run.json").is_file()
    with pytest.raises(KeyError):
        store.get(gone.id)


def test_archive_current_run_raises_value_error(tmp_path):
    store = RunStore(tmp_path)
    run = store.create("G-GameBoy", "a")
    store.set_current(run.id)
    with pytest.raises(ValueError):
        store.archive(run.id)
    assert store.get(run.id) == run


def test_archive_unknown_raises_key_error(tmp_path):
    with pytest.raises(KeyError):
        RunStore(tmp_path).archive("nope-20260101-000000")


def test_archived_id_is_not_reused(tmp_path):
    store = RunStore(tmp_path)
    a = store.create("G-GameBoy", "same")
    store.archive(a.id)
    b = store.create("G-GameBoy", "same")
    assert b.id != a.id


def test_id_format(tmp_path):
    run = RunStore(tmp_path).create("G-GameBoy", "Hello, World! 1")
    assert run.id.startswith("hello-world-1-")
    stamp = run.id[len("hello-world-1-"):]
    assert len(stamp) == len("20260101-000000")
    assert stamp[8] == "-" and stamp.replace("-", "").isdigit()


def test_id_slug_is_capped_at_24_chars(tmp_path):
    run = RunStore(tmp_path).create("G-GameBoy", "x" * 60)
    assert run.id.startswith("x" * 24 + "-")
    assert not run.id.startswith("x" * 25)


def test_same_name_same_second_gets_distinct_ids(tmp_path, monkeypatch):
    monkeypatch.setattr(runs.time, "strftime", lambda fmt: "20260101-000000")
    store = RunStore(tmp_path)
    a = store.create("G-GameBoy", "dup")
    b = store.create("G-GameBoy", "dup")
    assert a.id != b.id
    assert len(store.list()) == 2


@pytest.mark.parametrize("name", ["", "x" * 61, "tab\there", "new\nline"])
def test_bad_names_rejected(tmp_path, name):
    store = RunStore(tmp_path)
    with pytest.raises(ValueError):
        store.create("G-GameBoy", name)
    run = store.create("G-GameBoy", "ok")
    with pytest.raises(ValueError):
        store.rename(run.id, name)
    assert store.list() == [run]


def test_name_of_60_chars_is_fine(tmp_path):
    assert RunStore(tmp_path).create("G-GameBoy", "y" * 60).name == "y" * 60


# --- migrate_legacy ---------------------------------------------------------


def test_migrate_legacy_moves_dir_and_sets_current(tmp_path):
    legacy = tmp_path / "legacy"
    legacy.mkdir()
    (legacy / "save.state").write_bytes(b"state")
    store = RunStore(tmp_path / "data")
    run = store.migrate_legacy(legacy, "PokemonRed-GameBoy")
    assert run is not None
    assert run.name == "First run"
    assert run.game == "PokemonRed-GameBoy"
    assert not legacy.exists()
    assert (run.dir / "save.state").read_bytes() == b"state"
    assert json.loads((run.dir / "run.json").read_text())["name"] == "First run"
    assert store.current() == run


def test_migrate_legacy_is_noop_second_time(tmp_path):
    legacy = tmp_path / "legacy"
    legacy.mkdir()
    store = RunStore(tmp_path / "data")
    first = store.migrate_legacy(legacy, "G-GameBoy")
    assert first is not None
    assert store.migrate_legacy(legacy, "G-GameBoy") is None
    assert store.list() == [first]


def test_migrate_legacy_none_when_no_legacy_dir(tmp_path):
    assert RunStore(tmp_path).migrate_legacy(tmp_path / "missing", "G-GameBoy") is None


def test_migrate_legacy_none_when_runs_exist(tmp_path):
    legacy = tmp_path / "legacy"
    legacy.mkdir()
    store = RunStore(tmp_path / "data")
    store.create("G-GameBoy", "existing")
    assert store.migrate_legacy(legacy, "G-GameBoy") is None
    assert legacy.is_dir()


# --- atomic writes ----------------------------------------------------------


def test_every_file_write_goes_through_os_replace(tmp_path, monkeypatch):
    real_replace = os.replace
    calls = []

    def recording_replace(src, dst):
        calls.append((str(src), str(dst)))
        real_replace(src, dst)

    store = RunStore(tmp_path)
    monkeypatch.setattr(os, "replace", recording_replace)
    run = store.create("G-GameBoy", "a")
    store.rename(run.id, "b")
    store.set_current(run.id)

    run_json = str(run.dir / "run.json")
    writes_to_run_json = [c for c in calls if c[1] == run_json]
    assert len(writes_to_run_json) == 2  # create and rename
    for src, _ in calls:
        assert src.endswith(".tmp"), src
    assert [c[1] for c in calls if c[1].endswith("current")] == [str(tmp_path / "runs" / "current")]


def test_no_partial_run_json_when_replace_fails(tmp_path, monkeypatch):
    store = RunStore(tmp_path)
    run = store.create("G-GameBoy", "a")
    before = (run.dir / "run.json").read_text()

    def boom(src, dst):
        raise OSError("disk full")

    monkeypatch.setattr(os, "replace", boom)
    with pytest.raises(OSError):
        store.rename(run.id, "b")
    monkeypatch.undo()
    assert (run.dir / "run.json").read_text() == before
    assert store.get(run.id).name == "a"


# --- list_games -------------------------------------------------------------


def test_list_games_flags_and_sort(tmp_path):
    rom_bytes = b"not a real rom"
    sha = hashlib.sha1(rom_bytes).hexdigest()
    roms = tmp_path / "roms"
    roms.mkdir()
    (roms / "red.gb").write_bytes(rom_bytes)
    (roms / "huge.gb").write_bytes(b"")  # no sha match, just present

    pimlo_games = tmp_path / "pimlo_games"
    stable = tmp_path / "stable_data"
    make_integration(pimlo_games, "PokemonRed-GameBoy", sha)
    make_integration(pimlo_games, "Zelda-GameBoy", "f" * 40)
    make_integration(stable, "Sonic-Genesis", "e" * 40)
    make_integration(stable, "Alpha-SNES", sha)  # matching ROM, unsupported console
    (stable / "not-a-game").mkdir()  # no rom.sha: ignored

    games = list_games(roms, [pimlo_games, stable])
    by_id = {g.id: g for g in games}

    assert set(by_id) == {"PokemonRed-GameBoy", "Zelda-GameBoy", "Sonic-Genesis", "Alpha-SNES"}
    red = by_id["PokemonRed-GameBoy"]
    assert red.rom_path == roms / "red.gb"
    assert red.supported is True
    assert red.integration_dir == pimlo_games / "PokemonRed-GameBoy"
    assert by_id["Zelda-GameBoy"].rom_path is None
    assert by_id["Zelda-GameBoy"].supported is True
    assert by_id["Alpha-SNES"].rom_path == roms / "red.gb"
    assert by_id["Alpha-SNES"].supported is False
    assert by_id["Sonic-Genesis"].supported is True

    # playable first, then by id
    assert [g.id for g in games] == ["Alpha-SNES", "PokemonRed-GameBoy", "Sonic-Genesis", "Zelda-GameBoy"]


def test_supported_means_this_build_has_a_core(tmp_path):
    root = tmp_path / "root"
    for gid in ("Foo-Commodore64", "Bar-Snes", "Baz-Genesis-v0"):
        make_integration(root, gid, "d" * 40)
    by_id = {g.id: g.supported for g in list_games(tmp_path / "roms", [root])}
    assert by_id == {"Foo-Commodore64": False, "Bar-Snes": True, "Baz-Genesis-v0": True}


def test_nes_rom_matches_without_its_header(tmp_path):
    body = b"body" * 10
    roms = tmp_path / "roms"
    roms.mkdir()
    (roms / "x.nes").write_bytes(b"NES\x1a" + bytes(12) + body)
    root = tmp_path / "root"
    make_integration(root, "Fake-Nes", hashlib.sha1(body).hexdigest())
    [g] = list_games(roms, [root])
    assert g.rom_path == roms / "x.nes"


def test_list_games_first_root_wins_on_duplicate_id(tmp_path):
    first = tmp_path / "first"
    second = tmp_path / "second"
    make_integration(first, "Dup-GameBoy", "a" * 40)
    make_integration(second, "Dup-GameBoy", "b" * 40)
    games = list_games(tmp_path / "roms", [first, second])
    assert len(games) == 1
    assert games[0].integration_dir == first / "Dup-GameBoy"


def test_list_games_missing_roots_and_roms(tmp_path):
    assert list_games(tmp_path / "no-roms", [tmp_path / "no-root"]) == []


def test_list_games_hashes_each_rom_once(tmp_path, monkeypatch):
    roms = tmp_path / "roms"
    roms.mkdir()
    (roms / "a.gb").write_bytes(b"one")
    (roms / "b.gb").write_bytes(b"two")
    root = tmp_path / "root"
    for i in range(5):
        make_integration(root, f"Game{i}-GameBoy", "c" * 40)

    hashed = []
    real_rom_sha1 = runs.rom_sha1

    def counting(path):
        hashed.append(path)
        return real_rom_sha1(path)

    monkeypatch.setattr(runs, "rom_sha1", counting)
    list_games(roms, [root])
    assert len(hashed) == 2


def test_list_games_skips_rom_that_fails_to_hash(tmp_path, monkeypatch):
    roms = tmp_path / "roms"
    roms.mkdir()
    (roms / "a-bad.gb").write_bytes(b"bad")
    (roms / "b-good.gb").write_bytes(b"good")
    root = tmp_path / "root"
    make_integration(root, "Good-GameBoy", hashlib.sha1(b"good").hexdigest())
    real_rom_sha1 = runs.rom_sha1

    def flaky(path):
        if path.name == "a-bad.gb":
            raise OSError("unreadable")
        return real_rom_sha1(path)

    monkeypatch.setattr(runs, "rom_sha1", flaky)
    [g] = list_games(roms, [root])
    assert g.id == "Good-GameBoy" and g.rom_path == roms / "b-good.gb"


def test_list_games_skips_roms_over_size_cap(tmp_path, monkeypatch):
    roms = tmp_path / "roms"
    roms.mkdir()
    (roms / "big.gb").write_bytes(b"x" * 10)
    root = tmp_path / "root"
    make_integration(root, "Big-GameBoy", hashlib.sha1(b"x" * 10).hexdigest())
    assert list_games(roms, [root])[0].rom_path == roms / "big.gb"

    monkeypatch.setattr(runs, "ROM_MAX_BYTES", 9)
    assert list_games(roms, [root])[0].rom_path is None


# --- corrupt or missing run.json --------------------------------------------

BAD_RUN_JSON = {
    "missing": None,
    "bad_json": b"{not json",
    "missing_key": b'{"id": "x", "name": "x", "game": "G-GameBoy"}',
    "bad_utf8": b"\xff\xfe\x00",
    "wrong_type": b"[1, 2, 3]",
}


def _bad_folder(store, folder_id, content):
    folder = store.runs_dir / folder_id
    folder.mkdir(parents=True)
    if content is not None:
        (folder / "run.json").write_bytes(content)
    return folder_id


@pytest.mark.parametrize("kind", sorted(BAD_RUN_JSON))
def test_list_skips_bad_run_json(tmp_path, kind):
    store = RunStore(tmp_path)
    good = store.create("G-GameBoy", "good")
    _bad_folder(store, "broken-20260101-000000", BAD_RUN_JSON[kind])
    assert [r.id for r in store.list()] == [good.id]


@pytest.mark.parametrize("kind", sorted(BAD_RUN_JSON))
def test_get_bad_run_json_raises_key_error(tmp_path, kind):
    store = RunStore(tmp_path)
    bad_id = _bad_folder(store, "broken-20260101-000000", BAD_RUN_JSON[kind])
    with pytest.raises(KeyError):
        store.get(bad_id)


@pytest.mark.parametrize("kind", sorted(BAD_RUN_JSON))
def test_current_is_none_when_pointer_names_bad_run(tmp_path, kind):
    store = RunStore(tmp_path)
    bad_id = _bad_folder(store, "broken-20260101-000000", BAD_RUN_JSON[kind])
    (store.runs_dir / "current").write_text(bad_id)
    assert store.current() is None


def test_current_is_none_when_pointer_names_missing_run(tmp_path):
    store = RunStore(tmp_path)
    store.runs_dir.mkdir(parents=True)
    (store.runs_dir / "current").write_text("gone-20260101-000000")
    assert store.current() is None


def test_find_game_uses_the_integration_roots(tmp_path, monkeypatch):
    monkeypatch.setattr(runs, "game_roots", lambda: [tmp_path / "root"])
    make_integration(tmp_path / "root" / "x", "Foo-Genesis", sha="ab" * 20)
    assert find_game("Foo-Genesis", tmp_path / "roms").integration_dir == tmp_path / "root" / "x" / "Foo-Genesis"
    assert find_game("Nope-Genesis", tmp_path / "roms") is None


def test_find_game_falls_back_to_an_id_that_differs_only_in_case(tmp_path, monkeypatch):
    root = tmp_path / "root"
    monkeypatch.setattr(runs, "game_roots", lambda: [root])
    make_integration(root / "x", "FooIi-Genesis", sha="ab" * 20)
    make_integration(root / "y", "Bar-Genesis", sha="cd" * 20)
    make_integration(root / "z", "BAR-Genesis", sha="ef" * 20)
    assert find_game("FooII-Genesis", tmp_path / "roms").id == "FooIi-Genesis"
    assert find_game("Bar-Genesis", tmp_path / "roms").integration_dir == root / "y" / "Bar-Genesis"  # exact wins
    assert find_game("BAR-Genesis", tmp_path / "roms").integration_dir == root / "z" / "BAR-Genesis"
    assert find_game("Baz-Genesis", tmp_path / "roms") is None


def test_game_roots_include_bundled_data():
    assert game_roots()[1].name == "data"
    assert (game_roots()[1] / "stable" / "Airstriker-Genesis-v0" / "rom.sha").exists()


# --- generated integrations ---------------------------------------------------

AIRSTRIKER = Path(stable_retro.__file__).parent / "data" / "stable" / "Airstriker-Genesis-v0"


def test_unmatched_rom_gets_a_generated_integration_that_boots(tmp_path):
    gen = runs.generated_root()
    roms = tmp_path / "roms"
    roms.mkdir()
    rom = roms / "Air Striker (World) [!].md"
    shutil.copy(AIRSTRIKER / "rom.md", rom)
    roots = [tmp_path / "empty-root", gen]

    [g] = list_games(roms, roots)
    system = rom_extensions()[".md"]
    assert g.id == f"AirStriker-{system}-v0"
    assert g.integration_dir == gen / g.id
    assert g.rom_path == rom
    assert g.supported
    assert sorted(p.name for p in g.integration_dir.iterdir()) == ["data.json", "metadata.json", "rom.sha", "scenario.json"]
    assert (g.integration_dir / "rom.sha").read_text().split() == [rom_sha1(rom)]
    assert json.loads((g.integration_dir / "data.json").read_text()) == {"info": {}}
    assert json.loads((g.integration_dir / "metadata.json").read_text()) == {}
    assert json.loads((g.integration_dir / "scenario.json").read_text()) == {"reward": {}, "done": {}}

    emu = RetroEmulator(g.id, g.integration_dir, g.rom_path, tmp_path / "work")
    try:
        for _ in range(10):
            emu.step()
        assert emu.frame().size > 0 and emu.buttons
    finally:
        emu.close()

    assert list_games(roms, roots) == [g]
    assert [p.name for p in gen.iterdir()] == [g.id]


def test_existing_integration_wins_over_generation(tmp_path):
    roms = tmp_path / "roms"
    roms.mkdir()
    shutil.copy(AIRSTRIKER / "rom.md", roms / "Air Striker.md")
    root = tmp_path / "root"
    make_integration(root, "Airstriker-Genesis-v0", rom_sha1(roms / "Air Striker.md"))

    [g] = list_games(roms, [root, runs.generated_root()])
    assert g.id == "Airstriker-Genesis-v0"
    assert g.integration_dir.parent == root
    assert g.rom_path == roms / "Air Striker.md"
    assert not runs.generated_root().exists()


def test_generated_id_taken_by_another_rom_gets_the_hash(tmp_path):
    roms = tmp_path / "roms"
    roms.mkdir()
    rom = roms / "Air Striker.md"
    shutil.copy(AIRSTRIKER / "rom.md", rom)
    system = rom_extensions()[".md"]
    root = tmp_path / "root"
    make_integration(root, f"AirStriker-{system}-v0", "d" * 40)

    games = list_games(roms, [root, runs.generated_root()])
    [playable] = [g for g in games if g.rom_path is not None]
    assert playable.id == f"AirStriker{rom_sha1(rom)[:7]}-{system}-v0"


def test_copies_of_one_rom_give_one_integration(tmp_path):
    roms = tmp_path / "roms"
    roms.mkdir()
    shutil.copy(AIRSTRIKER / "rom.md", roms / "A.md")
    shutil.copy(AIRSTRIKER / "rom.md", roms / "B.md")
    gen = runs.generated_root()

    [g] = list_games(roms, [tmp_path / "empty-root", gen])
    system = rom_extensions()[".md"]
    assert g.id == f"A-{system}-v0"
    assert g.rom_path == roms / "A.md"
    assert [p.name for p in gen.iterdir()] == [g.id]


def test_unsupported_files_are_refused_with_a_reason(tmp_path):
    gen = runs.generated_root()
    roms = tmp_path / "roms"
    refused = make_integrations(
        {"a" * 40: roms / "x.bin", "b" * 40: roms / "y.zip", "c" * 40: roms / "README", "e" * 40: roms / ".DS_Store"},
        {}, gen)
    assert set(refused) == {"x.bin", "y.zip", "README"}
    assert ".bin" in refused["x.bin"] and "rename" in refused["x.bin"] and ".md" in refused["x.bin"]
    assert "archive" in refused["y.zip"]
    assert "no extension" in refused["README"]
    assert not gen.exists()


def test_a_rom_that_cannot_be_written_is_refused_and_hides_nothing(tmp_path, monkeypatch):
    roms = tmp_path / "roms"
    roms.mkdir()
    shutil.copy(AIRSTRIKER / "rom.md", roms / "Air Striker.md")
    (roms / "b.gb").write_bytes(b"two")
    root = tmp_path / "root"
    make_integration(root, "Known-GameBoy", rom_sha1(roms / "b.gb"))

    def fail(path, text):
        raise PermissionError("read-only file system")

    monkeypatch.setattr(runs, "_write_atomic", fail)
    games = list_games(roms, [root, runs.generated_root()])
    assert [g.id for g in games if g.rom_path] == ["Known-GameBoy"]

    refused = make_integrations({rom_sha1(roms / "Air Striker.md"): roms / "Air Striker.md"}, {}, runs.generated_root())
    assert "could not write" in refused["Air Striker.md"]


def test_clean_name():
    assert clean_name("Phantasy Star II (USA, Europe) (Rev A)") == "PhantasyStarII"
    assert clean_name("Pokémon - Blue Version [!]") == "PokemonBlueVersion"
    assert clean_name("sonic the hedgehog") == "SonicTheHedgehog"
    assert clean_name("(1)") == "Game"
    assert len(clean_name("x" * 300)) == 64


def test_long_rom_file_name_still_lists(tmp_path):
    roms = tmp_path / "roms"
    roms.mkdir()
    shutil.copy(AIRSTRIKER / "rom.md", roms / ("A" * 240 + ".md"))
    [g] = list_games(roms, [tmp_path / "empty-root", runs.generated_root()])
    assert g.rom_path is not None
    assert len(g.id) < 100


def test_ids_differing_only_in_case_do_not_share_a_folder(tmp_path):
    roms = tmp_path / "roms"
    roms.mkdir()
    (roms / "Foo (USA).md").write_bytes(b"one")
    (roms / "FOO (Europe).md").write_bytes(b"two")
    roots = [tmp_path / "empty-root", runs.generated_root()]
    games = list_games(roms, roots)
    assert len(games) == 2
    assert all(g.rom_path is not None for g in games)
    assert len({g.id.lower() for g in games}) == 2
    assert len(list(runs.generated_root().iterdir())) == 2
    assert [(g.id, g.rom_path) for g in list_games(roms, roots)] == [(g.id, g.rom_path) for g in games]


def test_game_roots_search_generated_last():
    assert game_roots()[-1] == runs.generated_root()


@pytest.mark.rom
def test_generated_integration_boots_the_local_rom(tmp_path):
    src = load_settings().rom_path
    if not src.exists():
        pytest.skip(f"ROM not found at {src}")
    roms = tmp_path / "roms"
    roms.mkdir()
    (roms / src.name).symlink_to(src.resolve())
    [g] = list_games(roms, [runs.generated_root()])
    assert g.integration_dir.parent == runs.generated_root() and g.supported
    emu = RetroEmulator(g.id, g.integration_dir, g.rom_path, tmp_path / "work")
    try:
        for _ in range(10):
            emu.step()
        assert emu.frame().size > 0 and emu.buttons
    finally:
        emu.close()
