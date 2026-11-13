"""ServiceEmulator must match RetroEmulator (stable-retro's own core runs in both): same work RAM, same screen
pixels, same platform, at every checkpoint of the same scripted presses. Audio mismatches are printed, not asserted.
"""
from pathlib import Path

import numpy as np
import pytest
import stable_retro

from pimlo.config import load_settings
from pimlo.emulator import RetroEmulator
from pimlo.emulator_service import ServiceEmulator
from pimlo.games.pokemon_red import INTEGRATION_DIR

SR = Path(stable_retro.__file__).parent
AIRSTRIKER_DIR = SR / "data/stable/Airstriker-Genesis-v0"


def run_parity(game, integration_dir, rom, work, script):
    sr = RetroEmulator(game, integration_dir, rom, work / "sr")
    se = ServiceEmulator(game, integration_dir, rom, work / "se", timeout_s=5.0)
    try:
        assert se.platform == sr.platform and se.buttons == sr.buttons
        assert se.fps == sr.fps and se.audio_rate == sr.audio_rate
        np.testing.assert_array_equal(se.frame(), sr.frame())  # checkpoint 0, before any step
        mismatches = []

        def compare(tag):
            for start, length in sr.platform.regions:
                if sr.read_memory(start, length) != se.read_memory(start, length):
                    mismatches.append((tag, "ram", start))
            if not np.array_equal(sr.frame(), se.frame()):
                mismatches.append((tag, "screen"))
            if not np.array_equal(sr.audio(), se.audio()):
                mismatches.append((tag, "audio"))

        for i, (n, buttons) in enumerate(script):
            for _ in range(n):
                sr.step(frozenset(buttons))
                se.step(frozenset(buttons))
            compare(i)
        # moving a running game across: stable-retro's snapshot restored into the service
        blob = sr.snapshot()
        se.restore(blob)
        for _ in range(240):
            sr.step(frozenset())
            se.step(frozenset())
        compare("after_restore")
        return mismatches
    finally:
        se.close()
        sr.close()


def test_parity_genesis(tmp_path):
    script = [(600, []), (8, ["START"]), (120, []), (8, ["START"]), (120, []),
              (30, ["RIGHT", "B"]), (240, ["LEFT"]), (60, [])]
    mismatches = run_parity("Airstriker-Genesis-v0", AIRSTRIKER_DIR, AIRSTRIKER_DIR / "rom.md", tmp_path, script)
    print("genesis mismatches:", mismatches)
    assert [m for m in mismatches if m[1] != "audio"] == []


@pytest.mark.rom
def test_parity_gameboy(tmp_path):
    s = load_settings()
    if not s.rom_path.exists():
        pytest.skip(f"ROM not found at {s.rom_path}")
    script = [(600, []), (8, ["START"]), (120, []), (8, ["A"]), (120, []), (8, ["A"]), (240, []),
              (30, ["DOWN"]), (60, [])]
    mismatches = run_parity("PokemonRed-GameBoy", INTEGRATION_DIR, s.rom_path, tmp_path, script)
    print("gameboy mismatches:", mismatches)
    assert [m for m in mismatches if m[1] != "audio"] == []
