"""Child process: owns one libretro core and serves requests over a socket fd."""
import argparse
import multiprocessing.connection
import os
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from libretro import Core  # noqa: E402


def handle(core: Core, state: dict, op: str, kw: dict):
    if op == "describe":
        return core.describe() if state["loaded"] else {"info": core.info}
    if op == "load_game":
        result = core.load_game(kw["rom_path"], kw.get("save_ram"))
        state["loaded"] = True
        return result
    if op == "unload_game":
        core.unload_game()
        state["loaded"] = False
        return None
    if op == "run":
        core.run(kw["frames"], kw.get("buttons", ()))
        result = {"frame_no": core.frame_no, "video_frames": core.video_frames}
        if kw.get("video"):
            w, h, rgb = core.screen()
            result.update(width=w, height=h, rgb=rgb)
        if kw.get("audio"):
            a = core.take_audio()
            result.update(audio=a, audio_frames=len(a) // 4)
        return result
    if op == "screenshot":
        w, h, rgb = core.screen()
        return {"width": w, "height": h, "rgb": rgb}
    if op == "audio":
        return core.take_audio()
    if op == "read_memory":
        return core.read(kw["region"], kw["offset"], kw["length"])
    if op == "read_address":
        return core.read_address(kw["address"], kw["length"])
    if op == "reset":
        core.reset()
        return None
    if op == "serialize":
        return core.serialize()
    if op == "unserialize":
        core.unserialize(kw["blob"])
        return None
    if op == "status":
        return {"pid": os.getpid(), "frame_no": core.frame_no, "video_frames": core.video_frames}
    raise ValueError(f"unknown op {op!r}")


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--core", required=True)
    ap.add_argument("--fd", type=int, required=True)
    ap.add_argument("--option", action="append", default=[], metavar="key=value")
    ap.add_argument("--system-dir", required=True)
    args = ap.parse_args()

    options = dict(o.partition("=")[::2] for o in args.option)
    conn = multiprocessing.connection.Connection(args.fd)
    core = Core(args.core, options, args.system_dir)
    state = {"loaded": False}

    while True:
        try:
            op, kw = conn.recv()
        except (EOFError, OSError):
            return 0
        if op == "quit":
            conn.send(("ok", None))
            return 0
        try:
            conn.send(("ok", handle(core, state, op, kw)))
        except Exception as e:  # report every failure to the parent; never die on a request
            conn.send(("err", f"{type(e).__name__}: {e}"))


if __name__ == "__main__":
    sys.exit(main())
