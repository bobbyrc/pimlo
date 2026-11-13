# Rule 5 (no rewinds): save states exist only as server-side crash recovery; no tool exposes them.
"""MCP server: one emulated game for an agent to play over stdio. Run: python -m pimlo.mcp_emulator --roms DIR.

Needs the optional mcp extra (uv sync --extra mcp). pimlo itself never imports this module.
"""
import argparse
import base64
import os
import sys
import tempfile
from functools import wraps
from pathlib import Path

import numpy as np

try:
    from mcp.server.fastmcp import FastMCP, Image
except ImportError as e:
    raise ImportError("pimlo.mcp_emulator needs the optional mcp extra: uv sync --extra mcp") from e

from pimlo.emulator import CORES, rom_extensions
from pimlo.emulator_service import core_file, joypad_names
from pimlo.libretro.service import EmulatorDied, EmulatorService, png_bytes, wav_bytes

mcp = FastMCP("emulator")
svc: EmulatorService | None = None
roms_dir: Path | None = None
saves_dir: Path | None = None
system_dir: str | None = None  # made once at startup
timeout_s = 5.0
game: str | None = None
sample_rate = 0  # from the loaded game's audio info; set by load_game
allowed_buttons: dict[str, str] = {}  # console button name -> libretro joypad name, from CORES
MEMORY_REGIONS = ("system_ram", "save_ram", "video_ram")


def _guard(fn):
    """Needs a loaded game. If the emulator process dies, restart it from the recovery snapshot and tell the agent."""
    @wraps(fn)
    def wrapper(*args, **kwargs):
        if game is None:
            raise ValueError("no game loaded: call load_game first")
        try:
            return fn(*args, **kwargs)
        except EmulatorDied as e:
            svc.restart(resume=True)
            raise RuntimeError(
                f"the emulator process stopped ({e}); it was restarted from the last recovery point, "
                f"frame {svc.snapshot_frame} of this session. Repeat your last action if needed."
            ) from e
    return wrapper


def _console(name: str):
    """(system, CORES entry, core file) for a ROM file name; ValueError when this build cannot run it."""
    system = rom_extensions().get(Path(name).suffix.lower())
    entry = CORES.get(system) if system else None
    if entry is None:
        raise ValueError(f"no emulator core for {name!r} (extension {Path(name).suffix!r})")
    core = core_file(entry["core"])
    if core is None:
        raise ValueError(f"core {entry['core']} for {system} is not built in this stable-retro")
    return system, entry, core


@mcp.tool()
def list_games() -> list[str]:
    """List the ROM file names that load_game accepts (file names only, sorted, no paths)."""
    return sorted(p.name for p in roms_dir.iterdir() if p.is_file())


@mcp.tool()
def load_game(name: str) -> str:
    """Load a game by exact name from list_games(). Any game already loaded is unloaded first
    (its battery save is written). Returns the core name, frame rate (frames per second), screen
    size in pixels, the buttons press() accepts, and the memory regions read_memory() can read.
    The battery save is always <name>.srm in the saves folder; you cannot choose it."""
    global svc, game, sample_rate, allowed_buttons
    if "/" in name or "\\" in name or ".." in name or name not in list_games():
        raise ValueError(f"{name!r} is not a game from list_games()")
    _, entry, core = _console(name)
    if svc is not None:
        svc.stop()  # writes the battery file
        svc = game = None
    svc = EmulatorService(str(core), dict(entry.get("options", {})), timeout_s, system_dir=system_dir,
                          screen=entry.get("screen"), ram_base=entry.get("ram_base", 0))
    try:
        svc.start()
        save = str(saves_dir / (name + ".srm")) if saves_dir else None
        info = svc.load_game(str(roms_dir / name), save)  # the battery file is read here, at power-on only
        svc.snapshot()  # crash recovery only
    except BaseException:
        svc.stop()
        svc = None
        raise
    game = name
    sample_rate = int(info["av"]["sample_rate"])
    allowed_buttons = joypad_names(entry["buttons"])
    regions = info["regions"]
    readable = [f"{r} ({regions[r]} bytes)" for r in MEMORY_REGIONS if regions.get(r, 0) > 0]
    av, lib = info["av"], info["info"]
    return "\n".join([
        f"loaded {name}: {lib['library_name']} {lib['library_version']}",
        f"fps: {av['fps']} (frames per second; one frame is 1/fps seconds of game time)",
        f"screen: {info['screen'][0]}x{info['screen'][1]} pixels",
        "buttons for press(): " + ", ".join(allowed_buttons),
        "readable memory regions for read_memory(): " + ", ".join(readable),
    ])


@mcp.tool()
@_guard
def unload_game() -> str:
    """Unload the current game and write its battery save file. Nothing is loaded afterwards."""
    global game
    name = game
    svc.unload_game()
    game = None
    return f"unloaded {name}; battery save kept"


@mcp.tool()
@_guard
def press(buttons: list[str], frames: int = 8, wait_frames: int = 30) -> str:
    """Hold the named buttons for `frames` game frames, then let the game run `wait_frames` more
    frames with nothing pressed. Button names come from load_game. Pass buttons=[] to only wait.
    Units: frames (1 frame = 1/fps seconds). Limits: 1 <= frames <= 600, 0 <= wait_frames <= 600.
    Returns the frame number reached."""
    for name in buttons:
        if name not in allowed_buttons:
            raise ValueError(f"unknown button {name!r}; buttons: {list(allowed_buttons)}")
    if not 1 <= frames <= 600:
        raise ValueError("frames must be between 1 and 600")
    if not 0 <= wait_frames <= 600:
        raise ValueError("wait_frames must be between 0 and 600")
    res = svc.run(frames, [allowed_buttons[b] for b in buttons])
    if wait_frames:
        res = svc.run(wait_frames)
    frame_no = res["frame_no"]
    if frame_no - svc.snapshot_frame >= 600:
        svc.snapshot()  # crash recovery only
    return f"frame {frame_no}"


@mcp.tool()
@_guard
def screenshot(scale: int = 3) -> Image:
    """Return the current screen as a PNG. scale is an integer enlargement of the game's own
    pixels, 1 to 4 (default 3, nearest-neighbour, so pixels stay sharp)."""
    if not 1 <= scale <= 4:
        raise ValueError("scale must be between 1 and 4")
    shot = svc.screenshot()
    w, h = shot["width"], shot["height"]
    if w == 0 or h == 0:
        raise ValueError("no frame yet: call press first")
    px = np.frombuffer(shot["rgb"], dtype=np.uint8).reshape(h, w, 3)
    px = np.repeat(np.repeat(px, scale, axis=0), scale, axis=1)
    return Image(data=png_bytes(w * scale, h * scale, px.tobytes()), format="png")


@mcp.tool()
@_guard
def audio_chunk(max_seconds: float = 5.0) -> dict:
    """Return the game's sound since the last audio_chunk call (or only the last max_seconds of
    it if more has built up). The result has sample_rate (Hz), frames (stereo sample pairs),
    seconds, and wav_base64 (a 16-bit stereo WAV file, base64 encoded)."""
    pcm = svc.audio()
    keep = int(max_seconds * sample_rate) * 4
    pcm = pcm[max(0, len(pcm) - keep):]
    return {
        "sample_rate": sample_rate,
        "frames": len(pcm) // 4,
        "seconds": len(pcm) / 4 / sample_rate,
        "wav_base64": base64.b64encode(wav_bytes(pcm, sample_rate)).decode("ascii"),
    }


@mcp.tool()
@_guard
def read_memory(region: str, offset: int, length: int) -> str:
    """Read emulated memory and return it as a lowercase hex string (two hex digits per byte).
    region is one of system_ram, save_ram, video_ram. offset is in bytes from the start of the
    region; length is 1 to 4096 bytes. Read only: there is no way to write memory."""
    if region not in MEMORY_REGIONS:
        raise ValueError(f"region must be one of {', '.join(MEMORY_REGIONS)}")
    if not 1 <= length <= 4096:
        raise ValueError("length must be between 1 and 4096")
    return svc.read_memory(region, offset, length).hex()


def reset() -> str:
    """Press the console's reset button: the game reboots from its title screen. The battery save
    (the in-game save file) stays on disk and is not erased. Registered only when the server is
    started with --allow-reset."""
    svc.reset()
    return "console reset; battery save kept"


@mcp.tool()
def status() -> dict:
    """Return the emulator's status (frame number and other counters) plus the loaded game's name,
    or {"game": null} when no game is loaded."""
    if game is None:
        return {"game": None}
    return _status()


@_guard
def _status() -> dict:
    return {**svc.status(), "game": game}


def main(argv=None) -> None:
    global roms_dir, saves_dir, system_dir, timeout_s, svc
    ap = argparse.ArgumentParser(description="MCP server for one emulated game (see module docstring).")
    ap.add_argument("--roms", required=True, help="the only folder load_game reads")
    ap.add_argument("--saves", help="folder for battery files <rom name>.srm; without it none are read or written")
    ap.add_argument("--allow-reset", action="store_true", help="also register the reset tool")
    ap.add_argument("--timeout-s", type=float, default=5.0, help="deadline for each emulator call, seconds")
    args = ap.parse_args(argv)
    roms_dir = Path(args.roms)
    saves_dir = Path(args.saves) if args.saves else None
    timeout_s = args.timeout_s
    system_dir = tempfile.mkdtemp(prefix="pimlo-mcp-sys-")
    if args.allow_reset:
        mcp.tool()(_guard(reset))
    # stdout carries the MCP protocol; the core and worker print to fd 1 (e.g. Gambatte's
    # "Rumble environment" line), so the protocol gets its own fd and fd 1 goes to stderr.
    proto = os.fdopen(os.dup(1), "w", encoding="utf-8")
    os.dup2(2, 1)
    sys.stdout = proto
    try:
        mcp.run()
    finally:
        if svc is not None:
            svc.stop()


if __name__ == "__main__":
    main()
