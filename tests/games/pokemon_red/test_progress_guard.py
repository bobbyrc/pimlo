"""Replays of a boot through the real probe and the real collector. The night-1 fixture is the
run that recorded 42 milestones at turn 0, from RAM that read 0xFF at power-on."""

import gzip
import json
from pathlib import Path

import pytest

from pimlo.config import load_settings
from pimlo.games.pokemon_red import INTEGRATION_DIR
from pimlo.games.pokemon_red.progress import (
    CATALOG,
    NOT_STARTED_DISPLAY,
    _read,
    in_game,
    probe,
)
from pimlo.games.pokemon_red.tables import EVENT_FLAGS, SYMBOLS
from pimlo.progress import (
    CONFIRM_PROBES,
    MAX_NEW_MILESTONES,
    PROBE_EVERY_FRAMES,
    SUSPECT_CONFIRM_PROBES,
    SUSPECT_KIND,
    Probe,
    ProgressCollector,
)

STATES = Path(__file__).parent / "states"
FIXTURE = Path(__file__).parent / "fixtures" / "night1_boot_progress.jsonl"
FIXTURE_STARTER_DEX = Path(__file__).parent / "fixtures" / "gemma_starter_dex_progress.jsonl"


class Clock:
    def __init__(self, t=0.0):
        self.t = t

    def __call__(self):
        return self.t

    def advance(self, s):
        self.t += s


def _collector(tmp_path, clock):
    return ProgressCollector(tmp_path, Probe(fn=probe, catalog=CATALOG), clock=clock, fps=59.7275)


def _feed(c, frame, mem, times=1):
    """Observe mem `times` times, each one a probe; returns the last frame number."""
    for _ in range(times):
        frame += PROBE_EVERY_FRAMES
        c.observe(frame, mem)
    return frame


def _ram(fill):
    return {a: fill for a in range(0xC000, 0xE000)}


def _intro(fill=0):
    """New-game intro: the map is set, the game timer is not started."""
    mem = _ram(fill)
    mem[SYMBOLS["wStatusFlags6"]] = 0
    mem[SYMBOLS["wCurMap"]] = 38
    mem[SYMBOLS["wXCoord"]] = 3
    mem[SYMBOLS["wYCoord"]] = 6
    money = SYMBOLS["wPlayerMoney"]
    mem[money], mem[money + 1], mem[money + 2] = 0x00, 0x30, 0x00
    mem[SYMBOLS["wPartySpecies"]] = 0xFF
    name = SYMBOLS["wPlayerName"]
    for i, byte in enumerate([0x8D, 0x88, 0x8D, 0x93, 0x84, 0x8D, 0x50]):  # NINTEN + terminator
        mem[name + i] = byte
    return mem


def _in_game():
    mem = _intro()
    mem[SYMBOLS["wStatusFlags6"]] = 1
    return mem


def _ram_from_sample(state, owned_byte, got_starter):
    """RAM that reads back as a progress.jsonl sample: map, position, dex and, optionally, a starter."""
    mem = _in_game()
    mem[SYMBOLS["wCurMap"]] = state["map_id"]
    mem[SYMBOLS["wXCoord"]] = state["x"]
    mem[SYMBOLS["wYCoord"]] = state["y"]
    mem[SYMBOLS["wPokedexOwned"]] = owned_byte
    if got_starter:
        flag = EVENT_FLAGS["EVENT_GOT_STARTER"]
        mem[SYMBOLS["wEventFlags"] + flag // 8] |= 1 << (flag % 8)
        mem[SYMBOLS["wPartyCount"]] = 1
        mem[SYMBOLS["wPartySpecies"]] = 0xB0  # Charmander
        mem[SYMBOLS["wPartySpecies"] + 1] = 0xFF
        mem[SYMBOLS["wPokedexSeen"]] = owned_byte
    return mem


def _history(tmp_path):
    path = tmp_path / "progress.jsonl"
    if not path.exists():
        return []
    return [json.loads(line) for line in path.read_text(encoding="utf-8").splitlines()]


def _reached(c):
    return set(c.milestones)


def _area_ids(c):
    return [a["id"] for a in c.areas]


def test_boot_sequence_records_nothing_until_the_game_starts(tmp_path):
    c = _collector(tmp_path, Clock())
    frame = 0

    def assert_nothing_recorded():
        assert _reached(c) == set()
        assert c.areas == []
        assert c.steps is None
        assert c.phases == {}
        assert c.state == {}
        assert c.display == NOT_STARTED_DISPLAY

    for mem in [_ram(0xFF), _ram(0), _intro()]:  # power-on, title screen, intro
        frame = _feed(c, frame, mem, 3)
        assert_nothing_recorded()

    frame = _feed(c, frame, _in_game(), 3)
    assert _reached(c) == set()
    assert _area_ids(c) == ["38"]
    assert c.steps == 0
    assert c.display[0]["key"] == "location"

    mem = _in_game()
    flag = EVENT_FLAGS["EVENT_GOT_STARTER"]
    mem[SYMBOLS["wEventFlags"] + flag // 8] |= 1 << (flag % 8)
    mem[SYMBOLS["wPartyCount"]] = 1
    mem[SYMBOLS["wPartySpecies"]] = 0xB0  # Charmander
    mem[SYMBOLS["wPartySpecies"] + 1] = 0xFF
    mem[SYMBOLS["wCurMap"]] = 40  # Oak's lab
    frame = _feed(c, frame, mem, CONFIRM_PROBES)
    assert _reached(c) == {"got_starter"}
    assert _area_ids(c) == ["38", "40"]

    c.flush()
    assert not any(line.get("kind") == SUSPECT_KIND for line in _history(tmp_path))


def test_totals_count_while_the_game_has_not_started(tmp_path):
    c = _collector(tmp_path, Clock())
    _feed(c, 0, _ram(0xFF), 1)
    c.on_event("turn", {"presses": 1})
    c.on_event("turn", {"presses": 1})
    _feed(c, 8, _ram(0), 1)
    c.flush()

    doc = json.loads((tmp_path / "progress.json").read_text(encoding="utf-8"))
    assert doc["totals"]["turns"] == 2
    assert doc["totals"]["presses"] == 2
    assert doc["display"] == NOT_STARTED_DISPLAY
    assert all(m["reached"] is None for m in doc["milestones"])
    assert doc["areas"] == []


def test_night1_fixture_is_power_on_ram():
    lines = [json.loads(line) for line in FIXTURE.read_text(encoding="utf-8").splitlines()]
    first = lines[0]
    assert first["turns"] == 0
    assert first["milestones"] == 42

    state = _read(_ram(0xFF))["state"]
    bad = first["state"]
    assert state["map_id"] == bad["map_id"] == 255
    assert state["x"] == bad["x"]
    assert state["y"] == bad["y"]
    assert state["badge_count"] == bad["badge_count"]
    assert state["money"] == bad["money"]
    assert [m["species"] for m in state["party"]] == [m["species"] for m in bad["party"]]

    assert probe(_ram(0xFF))["valid"] is False


def test_night1_fixture_replayed_records_no_milestones(tmp_path):
    lines = [json.loads(line) for line in FIXTURE.read_text(encoding="utf-8").splitlines()]
    assert all(line["milestones"] == 42 for line in lines)  # what the old reader recorded

    intro = lines[1]["state"]
    mem = _intro()
    state = _read(mem)["state"]
    assert (state["map_id"], state["x"], state["y"], state["money"]) == (38, 3, 6, 3000)
    assert (intro["map_id"], intro["x"], intro["y"], intro["money"]) == (38, 3, 6, 3000)

    c = _collector(tmp_path, Clock())
    frame = _feed(c, 0, _ram(0xFF), 2)
    _feed(c, frame, mem, 10)
    c.flush()

    assert _reached(c) == set()
    assert c.areas == []
    doc = json.loads((tmp_path / "progress.json").read_text(encoding="utf-8"))
    assert all(m["reached"] is None for m in doc["milestones"])


def test_garbage_that_passes_the_state_check_is_held_back(tmp_path):
    mem = _ram(0xFF)  # garbage RAM, edited until it passes in_game
    mem[SYMBOLS["wCurMap"]] = 38
    mem[SYMBOLS["wPartyCount"]] = 0
    mem[SYMBOLS["wPlayerName"]] = 0x80
    mem[SYMBOLS["wPlayerName"] + 1] = 0x50
    assert in_game(mem)
    reached = probe(mem)["reached"]
    assert len(reached) > MAX_NEW_MILESTONES

    c = _collector(tmp_path, Clock())
    _feed(c, 0, mem, SUSPECT_CONFIRM_PROBES - 1)
    assert _reached(c) == set()
    assert c.areas == []

    suspect = [line for line in _history(tmp_path) if line.get("kind") == SUSPECT_KIND]
    assert len(suspect) == 1
    assert suspect[0]["suspect"] == reached


@pytest.mark.rom
def test_rom_power_on_then_saved_games(tmp_path):
    from pimlo.memory import snapshot_memory

    emulator = pytest.importorskip("pimlo.emulator")
    settings = load_settings()
    if not settings.rom_path.exists():
        pytest.skip(f"ROM not found at {settings.rom_path}")
    if not all(p.exists() for p in (INTEGRATION_DIR / "start.state", STATES / "oaks-lab-starter.state.gz")):
        pytest.skip("save states are not in the repository; put them back locally to run this")
    emu = emulator.RetroEmulator(
        settings.game, INTEGRATION_DIR, settings.rom_path, tmp_path / "work"
    )
    run_dir = tmp_path / "run"
    run_dir.mkdir()
    c = ProgressCollector(run_dir, Probe(fn=probe, catalog=CATALOG), clock=Clock(), fps=59.7275)
    try:
        pressed = frozenset()
        for f in range(1500):
            if f % PROBE_EVERY_FRAMES == 0:
                c.observe(f, snapshot_memory(emu.read_memory, emu.platform.regions))
            if f > 600 and f % 40 == 0:
                pressed = (
                    frozenset({"START"})
                    if f < 1200 and f % 80 == 0
                    else frozenset({"A"})
                )
            emu.step(pressed)

        assert _reached(c) == set()
        assert c.areas == []
        assert c.steps is None

        frame = 1500
        emu.restore(gzip.decompress((INTEGRATION_DIR / "start.state").read_bytes()))
        frame = _feed(c, frame, snapshot_memory(emu.read_memory, emu.platform.regions), 3)
        assert _reached(c) == set()
        assert _area_ids(c) == ["38"]

        emu.restore(gzip.decompress((STATES / "oaks-lab-starter.state.gz").read_bytes()))
        frame = _feed(c, frame, snapshot_memory(emu.read_memory, emu.platform.regions), 3)
        assert _reached(c) == {"got_starter", "rival_lab"}
        assert "40" in _area_ids(c)
    finally:
        emu.close()

    c.flush()
    assert not any(line.get("kind") == SUSPECT_KIND for line in _history(run_dir))


def test_gemma_starter_dex_replay_records_no_second_pokemon(tmp_path):
    lines = [json.loads(line) for line in FIXTURE_STARTER_DEX.read_text(encoding="utf-8").splitlines()]
    assert [line["state"]["dex_owned"] for line in lines] == [0, 4, 1]
    assert [len(line["state"]["party"]) for line in lines] == [0, 0, 1]

    before = _ram_from_sample(lines[0]["state"], 0, False)
    dex_page = _ram_from_sample(lines[1]["state"], 0b01001011, False)
    after = _ram_from_sample(lines[2]["state"], 0b00001000, True)
    assert probe(before)["state"]["dex_owned"] == 0
    assert probe(dex_page)["state"]["dex_owned"] == 4
    assert probe(after)["state"]["dex_owned"] == 1
    assert probe(after)["state"]["party"][0]["species"] == "Charmander"

    c = _collector(tmp_path, Clock())
    frame = _feed(c, 0, before, 5)
    frame = _feed(c, frame, dex_page, 200)  # the dex page can stay up for seconds
    _feed(c, frame, after, 5)
    assert "second_mon" not in _reached(c)
    assert "got_starter" in _reached(c)

    c.flush()
    doc = json.loads((tmp_path / "progress.json").read_text(encoding="utf-8"))
    second = next(m for m in doc["milestones"] if m["id"] == "second_mon")
    assert second["reached"] is None


def test_single_transient_read_is_not_stamped(tmp_path):
    bad = _in_game()
    flag = EVENT_FLAGS["EVENT_BEAT_BROCK"]
    bad[SYMBOLS["wEventFlags"] + flag // 8] |= 1 << (flag % 8)

    c = _collector(tmp_path, Clock())
    frame = _feed(c, 0, _in_game(), 3)
    frame = _feed(c, frame, bad, 1)
    frame = _feed(c, frame, _in_game(), 3)
    assert "brock" not in _reached(c)

    _feed(c, frame, bad, CONFIRM_PROBES)
    assert "brock" in _reached(c)
