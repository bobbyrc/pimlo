"""Thin adapter over stable-retro. Game memory is read-only: never add write calls here."""

import hashlib
import shutil
from pathlib import Path

import numpy as np
import stable_retro


class RomError(Exception):
    pass


class RetroEmulator:
    def __init__(self, game: str, integration_dir: Path, rom_path: Path, work_dir: Path):
        expected = (integration_dir / "rom.sha").read_text().split()[0].lower()
        if not rom_path.is_file():
            raise RomError(f"ROM missing: expected SHA-1 {expected}, actual missing, path {rom_path}")
        actual = hashlib.sha1(rom_path.read_bytes()).hexdigest()
        if actual != expected:
            raise RomError(f"ROM SHA-1 mismatch: expected {expected}, actual {actual}, path {rom_path}")

        game_dir = work_dir / game
        game_dir.mkdir(parents=True, exist_ok=True)
        for f in [*integration_dir.glob("*.json"), integration_dir / "rom.sha", *integration_dir.glob("*.state")]:
            shutil.copy(f, game_dir / f.name)
        rom_link = game_dir / "rom.gb"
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

    def step(self, pressed: frozenset[str] = frozenset()) -> None:
        unknown = set(pressed) - set(self.buttons)
        if unknown:
            raise ValueError(f"unknown buttons {sorted(unknown)}; valid: {self.buttons}")
        mask = np.array([b in pressed for b in self._core_buttons], dtype=np.int8)
        self._env.step(mask)

    _last_frame: np.ndarray | None = None  # class default so a bare instance still works in tests

    def frame(self) -> np.ndarray:
        screen = np.asarray(self._env.em.get_screen())
        if 0 in screen.shape:  # the core can hand back an empty screen; never pass it on
            if self._last_frame is not None:
                return self._last_frame
            space = getattr(self._env, "observation_space", None)
            return np.zeros(getattr(space, "shape", None) or (144, 160, 3), np.uint8)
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
