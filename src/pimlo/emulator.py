"""Thin adapter over stable-retro. Game memory is read-only: never add write calls here."""

import re
import shutil
from pathlib import Path

import numpy as np
import stable_retro

from pimlo.platform import Platform


class RomError(Exception):
    pass


def core_system(game: str) -> str | None:
    """The stable-retro system a game id names ("Name-System" or "Name-System-vN"), or None when
    this build has no emulator core for it."""
    system = re.sub(r"-v\d+$", "", game).rsplit("-", 1)[-1]
    try:
        stable_retro.get_system_info(system)
    except KeyError:
        return None
    return system


def rom_extensions() -> dict[str, str]:
    """ROM file extension (".ext", lower case) -> stable-retro system, for the systems this build has a core for."""
    return {ext: system for ext, system in stable_retro.data.EMU_EXTENSIONS.items() if core_system(system)}


def rom_sha1(path: Path) -> str:
    """SHA-1 of a ROM the way stable-retro's rom.sha files record it (an iNES header is skipped)."""
    with path.open("rb") as f:
        return stable_retro.data.groom_rom(str(path), f)[1]


# Readable memory per stable-retro system where the core's own map is wider than the game's RAM.
# Game Boy: work RAM and high RAM; the core also maps video RAM, sprite RAM and cartridge RAM, which
# change every frame or hold the save. Systems not listed use every block the core maps.
MEMORY_MAPS: dict[str, tuple[tuple[int, int], ...]] = {
    "GameBoy": ((0xC000, 0x2000), (0xFF80, 0x7F)),
    "GbColor": ((0xC000, 0x2000), (0xFF80, 0x7F)),
}

# Which libretro core runs each stable-retro system under the emulator service (pimlo.emulator_service), as
# data like MEMORY_MAPS; nothing here reaches a model. core: the core's file name without extension, as
# stable-retro's build names it (stable_retro/cores/). buttons: the button name for each libretro joypad id
# (index = id; None = not offered), stable-retro's names so a run keeps its button names when it switches.
# options: core options answered at load; for stable-retro's own builds these are the values stable-retro
# answers from its built-in table (emulator.cpp s_envVariables), without which Genesis Plus GX crashes on load.
# screen: (width, height) where stable-retro overrides the size the core reports (emulator.cpp fixScreenSize).
# ram_base: where system RAM is mapped when the core publishes no memory map (stable-retro's "rambase", else 0).
# Not listed, so not run by the service yet: Atari2600 and Saturn, whose frame size stable-retro adjusts in ways
# the service does not copy.
_GPGX = {"genesis_plus_gx_bram": "per game", "genesis_plus_gx_render": "single field",
         "genesis_plus_gx_blargg_ntsc_filter": "disabled"}
_GB_BUTTONS = ("B", None, "SELECT", "START", "UP", "DOWN", "LEFT", "RIGHT", "A")
_MD_BUTTONS = ("B", "A", "MODE", "START", "UP", "DOWN", "LEFT", "RIGHT", "C", "Y", "X", "Z")
CORES: dict[str, dict] = {
    "GameBoy": {"core": "gambatte_libretro", "buttons": _GB_BUTTONS, "ram_base": 0xC000},
    "GbColor": {"core": "gambatte_libretro", "buttons": _GB_BUTTONS, "ram_base": 0xC000},
    "Genesis": {"core": "genesis_plus_gx_libretro", "buttons": _MD_BUTTONS, "options": _GPGX,
                "screen": (320, 224), "ram_base": 0xFF0000},
    "SCD": {"core": "genesis_plus_gx_libretro", "buttons": _MD_BUTTONS, "options": _GPGX, "screen": (320, 224)},
    "Sms": {"core": "genesis_plus_gx_libretro", "buttons": ("B", None, None, "PAUSE", "UP", "DOWN", "LEFT", "RIGHT", "A"),
            "options": _GPGX, "screen": (256, 192), "ram_base": 0xC000},
    "GameGear": {"core": "genesis_plus_gx_libretro", "buttons": ("B", None, None, "START", "UP", "DOWN", "LEFT", "RIGHT", "A"),
                 "options": _GPGX, "screen": (160, 144), "ram_base": 0xC000},
    "32x": {"core": "picodrive_libretro", "buttons": _MD_BUTTONS},
    "Nes": {"core": "fceumm_libretro", "buttons": ("B", None, "SELECT", "START", "UP", "DOWN", "LEFT", "RIGHT", "A")},
    "Snes": {"core": "snes9x_libretro", "buttons": ("B", "Y", "SELECT", "START", "UP", "DOWN", "LEFT", "RIGHT", "A", "X", "L", "R"),
             "ram_base": 0x7E0000},
    "GbAdvance": {"core": "mgba_libretro", "buttons": ("B", None, "SELECT", "START", "UP", "DOWN", "LEFT", "RIGHT", "A", None, "L", "R")},
    "PCEngine": {"core": "mednafen_pce_fast_libretro", "screen": (256, 242), "ram_base": 0xF80000,
                 "buttons": ("II", "III", "SELECT", "RUN", "UP", "DOWN", "LEFT", "RIGHT", "I", "IV", "V", "VI")},
    "NintendoDs": {"core": "melonds_libretro", "buttons": ("B", "Y", "SELECT", "START", "UP", "DOWN", "LEFT", "RIGHT",
                                                           "A", "X", "L", "R", "L2", "R2", "L3", "R3")},
}


class RetroEmulator:
    def __init__(self, game: str, integration_dir: Path, rom_path: Path, work_dir: Path):
        expected = (integration_dir / "rom.sha").read_text().split()[0].lower()
        if not rom_path.is_file():
            raise RomError(f"ROM missing: expected SHA-1 {expected}, actual missing, path {rom_path}")
        try:
            actual = rom_sha1(rom_path)
        except ValueError as e:  # stable-retro refuses ROMs over 32 MiB
            raise RomError(f"ROM unreadable: {e}, path {rom_path}") from e
        if actual != expected:
            raise RomError(f"ROM SHA-1 mismatch: expected {expected}, actual {actual}, path {rom_path}")
        system = core_system(game)
        if system is None:
            raise RomError(f"no emulator core for game {game!r} in this stable-retro build")

        game_dir = work_dir / game
        game_dir.mkdir(parents=True, exist_ok=True)
        for f in [*integration_dir.glob("*.json"), integration_dir / "rom.sha", *integration_dir.glob("*.state")]:
            shutil.copy(f, game_dir / f.name)
        rom_link = game_dir / f"rom.{stable_retro.get_system_info(system)['ext'][0]}"  # the extension picks the core
        rom_link.unlink(missing_ok=True)
        rom_link.symlink_to(rom_path.resolve())

        stable_retro.data.Integrations.clear_custom_paths()  # a prior emulator's work_dir would shadow ours
        stable_retro.data.Integrations.add_custom_path(str(work_dir))
        self._env = stable_retro.make(
            game,
            state=stable_retro.State.NONE,
            inttype=stable_retro.data.Integrations.CUSTOM_ONLY,
            use_restricted_actions=stable_retro.Actions.ALL,
            render_mode=None,
        )
        self._env.reset()
        self._core_buttons = list(self._env.buttons)  # mask order; may contain None
        self.buttons = tuple(b for b in self._core_buttons if b is not None)
        self.fps = float(self._env.em.get_screen_rate())
        self.audio_rate = float(self._env.em.get_audio_rate())
        height, width = self._env.observation_space.shape[:2]
        blocks = self._env.data.memory.blocks  # {start address: bytes}, the core's own memory map
        self.platform = Platform(
            self.buttons, self.fps, int(width), int(height),
            MEMORY_MAPS.get(system) or tuple(sorted((a, len(b)) for a, b in blocks.items())),
        )

    def step(self, pressed: frozenset[str] = frozenset()) -> None:
        unknown = set(pressed) - set(self.buttons)
        if unknown:
            raise ValueError(f"unknown buttons {sorted(unknown)}; valid: {self.buttons}")
        mask = np.array([b in pressed for b in self._core_buttons], dtype=np.int8)
        self._env.step(mask)

    platform: Platform | None = None  # set in __init__; a bare test instance may set its own
    _last_frame: np.ndarray | None = None  # class default so a bare instance still works in tests

    def frame(self) -> np.ndarray:
        screen = np.asarray(self._env.em.get_screen())
        if 0 in screen.shape:  # the core can hand back an empty screen; never pass it on
            if self._last_frame is not None:
                return self._last_frame
            return np.zeros((self.platform.height, self.platform.width, 3), np.uint8)
        self._last_frame = np.array(screen)  # copy: the core may reuse its buffer
        return screen

    def audio(self) -> np.ndarray:
        return np.asarray(self._env.em.get_audio(), dtype=np.int16)

    def ram(self, name: str) -> int:
        return int(self._env.data.lookup_value(name))

    def read_memory(self, address: int, length: int) -> bytes:
        """Read-only raw bytes; ValueError unless the whole range lies in mapped memory."""
        blocks = self._env.data.memory.blocks  # {start address: bytes}
        out, pos, end = bytearray(), address, address + length
        while pos < end:
            start = next((a for a, b in blocks.items() if a <= pos < a + len(b)), None)
            if start is None:
                raise ValueError(f"address {pos:#x} (range {address:#x}+{length}) is outside mapped memory")
            chunk = blocks[start][pos - start : end - start]
            out += chunk
            pos += len(chunk)
        return bytes(out)

    def ram_names(self) -> list[str]:
        return list(self._env.data.list_variables())

    def snapshot(self) -> bytes:
        return bytes(self._env.em.get_state())

    def restore(self, blob: bytes) -> None:
        self._env.em.set_state(blob)
        self._env.data.update_ram()

    def close(self) -> None:
        self._env.close()
