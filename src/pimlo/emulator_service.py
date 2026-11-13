"""RetroEmulator's duck type over pimlo.libretro.EmulatorService: the core runs in a supervised worker process, so
a hung or crashed core is killed, restarted and resumed from the last crash snapshot instead of freezing pimlo
(GitHub issue #10). Game memory is read-only: never add write calls here.
"""

import atexit
import time
from collections.abc import Callable
from pathlib import Path

import numpy as np
import stable_retro

from pimlo.emulator import CORES, MEMORY_MAPS, RomError, core_system, rom_sha1
from pimlo.libretro.core import BUTTONS as CORE_BUTTONS
from pimlo.libretro.service import EmulatorDied, EmulatorHung, EmulatorService
from pimlo.platform import Platform

CRASH_SNAPSHOT_EVERY = 600  # frames between crash-recovery snapshots (about 10 s at 60 fps); never used to undo a move (owner rule 5)
MAX_RESTARTS, RESTART_WINDOW_S = 3, 600.0  # more restarts than this within the window: give up, the bot logs fatal and the watchdog restarts pimlo
WARMUP_FRAMES = 3  # stable-retro runs 3 frames (RetroEnv init, env.reset) before pimlo's first step; match it so frame N is the same frame
CORE_SUFFIXES = (".dylib", ".so", ".dll")


def core_file(core: str) -> Path | None:
    """The core library stable-retro built, e.g. core_file("gambatte_libretro"), or None."""
    cores = Path(stable_retro.__file__).parent / "cores"
    return next((p for p in cores.glob(core + ".*") if p.suffix in CORE_SUFFIXES), None)


def joypad_names(buttons: tuple[str | None, ...]) -> dict[str, str]:
    """Console button name -> libretro joypad name (pimlo.libretro.core.BUTTONS[id]) for a CORES "buttons" tuple."""
    return {name: CORE_BUTTONS[i] for i, name in enumerate(buttons) if name is not None}


def _memory_blocks(info: dict, system: str, ram_base: int) -> tuple[tuple[int, int], ...]:
    """Readable (start, length) blocks: pimlo's MEMORY_MAPS entry, else the core's own memory map as stable-retro
    reads it, else the system RAM the core reports at ram_base."""
    if system in MEMORY_MAPS:
        return MEMORY_MAPS[system]
    if info["memory_map"]:
        items: dict[int, int] = {}
        mask = 0xFFFFFFFFFFFFFFFF
        for d in info["memory_map"]:
            if d["flags"] & 1:  # RETRO_MEMDESC_CONST: read-only data, not game RAM
                continue
            n = d["len"]
            if d["select"]:
                n = (((~d["select"] & mask) & (~d["start"] & mask)) + 1) & d["select"]
                if d["len"] and d["len"] < n:
                    n = d["len"]
            items.setdefault(d["start"], n)  # first wins
        return tuple(sorted(items.items()))
    size = info["regions"]["system_ram"]
    return ((ram_base, size),) if size > 0 else ()


class ServiceEmulator:
    on_restart: Callable[..., None]  # set by the bot; called as on_restart(reason=..., pid=..., restart_s=..., resumed_frame=...)

    def __init__(self, game: str, integration_dir: Path, rom_path: Path, work_dir: Path,
                 save_ram_path: Path | None = None, timeout_s: float = 5.0):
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
        entry = CORES.get(system)
        if entry is None:
            raise RomError(f"the emulator service has no core for {system}")
        core = core_file(entry["core"])
        if core is None:
            raise RomError(f"core {entry['core']} not found in {Path(stable_retro.__file__).parent / 'cores'}")

        game_dir = work_dir / game
        game_dir.mkdir(parents=True, exist_ok=True)
        rom_link = game_dir / f"rom.{stable_retro.get_system_info(system)['ext'][0]}"  # the extension picks the core
        rom_link.unlink(missing_ok=True)
        rom_link.symlink_to(rom_path.resolve())

        self._svc = EmulatorService(str(core), dict(entry.get("options", {})), timeout_s,
                                    system_dir=str(game_dir / "system"), screen=entry.get("screen"),
                                    ram_base=entry.get("ram_base", 0))
        self._svc.start()
        try:
            try:
                info = self._svc.load_game(str(rom_link), str(save_ram_path) if save_ram_path else None)
            except EmulatorDied:
                raise
            except (ValueError, RuntimeError) as e:
                raise RomError(str(e)) from e
            self._names = joypad_names(entry["buttons"])
            self.buttons = tuple(n for n in entry["buttons"] if n is not None)
            self.fps = float(info["av"]["fps"])
            self.audio_rate = float(info["av"]["sample_rate"])
            width, height = info["screen"]
            self.platform = Platform(self.buttons, self.fps, width, height,
                                     _memory_blocks(info, system, entry.get("ram_base", 0)))
            self.on_restart = lambda **fields: None
            self._frames = 0  # steps since the last crash snapshot
            self._restarts: list[float] = []  # time.monotonic() of each restart in the window
            self._cache(self._svc.run(WARMUP_FRAMES, [], video=True, audio=True, memory=self.platform.regions))
            self._svc.snapshot()  # first crash snapshot
        except BaseException:
            self._svc.stop()
            raise
        # pimlo's mains never close the emulator; stopping the worker at exit writes the battery file
        atexit.register(self.close)

    def _cache(self, r: dict) -> None:
        if r.get("width") and r.get("height"):  # no picture in the reply: keep the previous frame
            self._frame = np.frombuffer(r["rgb"], np.uint8).reshape(r["height"], r["width"], 3)
        self._audio = (np.frombuffer(r["audio"], "<i2").reshape(-1, 2) if "audio" in r
                       else np.zeros((0, 2), np.int16))
        self._mem = {start: blob for (start, _), blob in zip(self.platform.regions, r.get("memory", []))}

    def _guarded(self, fn):
        """Run fn; if the worker died or hung, restart it from its last crash snapshot and run fn once more."""
        pid = self._svc.pid
        try:
            return fn()
        except EmulatorDied as e:
            reason = "hung" if isinstance(e, EmulatorHung) else "died"
            now = time.monotonic()
            self._restarts = [t for t in self._restarts if now - t < RESTART_WINDOW_S]
            if len(self._restarts) >= MAX_RESTARTS:
                raise
            self._restarts.append(now)
            restart_s = self._svc.restart(resume=True)
            try:
                self.on_restart(reason=reason, pid=pid, restart_s=round(restart_s, 3),
                                resumed_frame=self._svc.snapshot_frame)
            except Exception:  # an event-log failure must not stop the game
                pass
            return fn()

    def step(self, pressed: frozenset[str] = frozenset()) -> None:
        unknown = set(pressed) - set(self.buttons)
        if unknown:
            raise ValueError(f"unknown buttons {sorted(unknown)}; valid: {self.buttons}")
        r = self._guarded(lambda: self._svc.run(1, [self._names[b] for b in pressed], video=True, audio=True,
                                                memory=self.platform.regions))
        self._cache(r)
        self._frames += 1
        if self._frames >= CRASH_SNAPSHOT_EVERY:
            self._guarded(self._svc.snapshot)
            self._frames = 0

    def frame(self) -> np.ndarray:
        return self._frame

    def audio(self) -> np.ndarray:
        return self._audio  # not cleared: stable-retro returns the last frame's sound on every call

    def read_memory(self, address: int, length: int) -> bytes:
        for start, blob in self._mem.items():
            if start <= address and address + length <= start + len(blob):
                return blob[address - start:address - start + length]
        return self._guarded(lambda: self._svc.read_address(address, length))

    def snapshot(self) -> bytes:
        blob = self._guarded(self._svc.snapshot)
        self._frames = 0
        return blob

    def restore(self, blob: bytes) -> None:
        self._guarded(lambda: self._svc.restore(blob))
        # the screen still shows the pre-restore frame until the next step; the memory cache must be fresh now
        self._cache(self._guarded(lambda: self._svc.run(0, [], video=True, audio=False,
                                                        memory=self.platform.regions)))
        self._frames = 0

    def close(self) -> None:
        self._svc.stop()  # safe to call twice
