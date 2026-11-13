# Rule 5 (no rewinds): save states exist only as server-side crash recovery; no tool exposes them.
import argparse
import base64
import os
import sys
from functools import wraps
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))

import numpy as np
from mcp.server.fastmcp import FastMCP, Image

from service import EmulatorDied, EmulatorService, png_bytes, wav_bytes

mcp = FastMCP("emulator")
svc: EmulatorService | None = None
roms_dir: Path | None = None
saves_dir: Path | None = None
game: str | None = None
last_recovery_frame = 0
sample_rate = 0  # from the loaded game's audio info; set by load_game
allowed_buttons: set[str] = set()  # press() names, from load_game's descriptors
allow_reset = False  # set by --allow-reset
MEMORY_REGIONS = ("system_ram", "save_ram", "video_ram")


def _guard(fn):
    """If the emulator process dies, restart it from the recovery snapshot and tell the agent."""
    @wraps(fn)
    def wrapper(*args, **kwargs):
        try:
            return fn(*args, **kwargs)
        except EmulatorDied as e:
            svc.restart(resume=True)
            raise RuntimeError(
                f"the emulator process stopped ({e}); it was restarted from the last recovery point, "
                f"frame {last_recovery_frame} of this session. Repeat your last action if needed."
            ) from e
    return wrapper


@mcp.tool()
def list_games() -> list[str]:
    """List the ROM file names that load_game accepts (file names only, sorted, no paths)."""
    return sorted(p.name for p in roms_dir.iterdir() if p.is_file())


@mcp.tool()
@_guard
def load_game(name: str) -> str:
    """Load a game by exact name from list_games(). Any game already loaded is unloaded first
    (its battery save is written). Returns the core name, frame rate (frames per second), screen
    size in pixels, the buttons press() accepts, and the memory regions read_memory() can read.
    The battery save is always <name>.srm in the saves folder; you cannot choose it."""
    global game, last_recovery_frame, sample_rate, allowed_buttons
    if "/" in name or "\\" in name or name not in list_games():
        raise ValueError(f"{name!r} is not a game from list_games()")
    if game is not None:
        svc.unload_game()
        game = None
    info = svc.load_game(str(roms_dir / name), save_ram_path=str(saves_dir / (name + ".srm")))
    svc.snapshot()  # crash recovery only
    last_recovery_frame = 0
    game = name
    av = info["av"]
    sample_rate = int(av["sample_rate"])
    buttons, seen = [], set()
    allowed_buttons = set()
    for d in info["descriptors"]:
        if d["port"] == 0 and d["device"] == 1 and d["index"] == 0 and d["name"] not in seen:
            # turbo is a frontend feature (the harness pressing repeatedly), not a console button;
            # the owner's rules forbid harness-issued presses
            if d["description"].lower().startswith("turbo"):
                continue
            seen.add(d["name"])
            allowed_buttons.add(d["name"])
            buttons.append(f"{d['name']} ({d['description']})")
    regions = info["regions"]
    readable = [f"{r} ({regions[r]} bytes)" for r in MEMORY_REGIONS if regions.get(r, 0) > 0]
    lib = info["info"]
    return "\n".join([
        f"loaded {name}: {lib['library_name']} {lib['library_version']}",
        f"fps: {av['fps']} (frames per second; one frame is 1/fps seconds of game time)",
        f"screen: {av['base_width']}x{av['base_height']} pixels",
        "buttons for press(): " + ", ".join(buttons),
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
    global last_recovery_frame
    for name in buttons:
        if name not in allowed_buttons:
            raise ValueError(f"unknown button {name!r}; buttons: {sorted(allowed_buttons)}")
    if not 1 <= frames <= 600:
        raise ValueError("frames must be between 1 and 600")
    if not 0 <= wait_frames <= 600:
        raise ValueError("wait_frames must be between 0 and 600")
    res = svc.run(frames, buttons)
    if wait_frames:
        res = svc.run(wait_frames)
    frame_no = res["frame_no"]
    if frame_no - last_recovery_frame >= 600:
        svc.snapshot()  # crash recovery only
        last_recovery_frame = frame_no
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


@mcp.tool()
@_guard
def reset() -> str:
    """Press the console's reset button: the game reboots from its title screen. The battery save
    (the in-game save file) stays on disk and is not erased. May be disabled on this server
    (started without --allow-reset); then it returns an error."""
    if not allow_reset:
        raise RuntimeError("reset is disabled on this server (owner decision D3: no reset for now)")
    svc.reset()
    return "console reset; battery save kept"


@mcp.tool()
@_guard
def status() -> dict:
    """Return the emulator's status (frame number and other counters) plus the loaded game's name,
    or null when no game is loaded."""
    return {**svc.status(), "game": game}


if __name__ == "__main__":
    ap = argparse.ArgumentParser()
    ap.add_argument("--core", required=True)
    ap.add_argument("--roms-dir", required=True)
    ap.add_argument("--saves-dir", required=True)
    ap.add_argument("--option", action="append", default=[], metavar="KEY=VALUE")
    ap.add_argument("--allow-reset", action="store_true")
    args = ap.parse_args()
    roms_dir = Path(args.roms_dir)
    saves_dir = Path(args.saves_dir)
    allow_reset = args.allow_reset
    # stdout carries the MCP protocol; the core and worker print to fd 1 (e.g. Gambatte's
    # "Rumble environment" line), so the protocol gets its own fd and fd 1 goes to stderr.
    proto = os.fdopen(os.dup(1), "w", encoding="utf-8")
    os.dup2(2, 1)
    sys.stdout = proto
    svc = EmulatorService(args.core, options=dict(o.split("=", 1) for o in args.option))
    svc.start()
    try:
        mcp.run()
    finally:
        svc.stop()
