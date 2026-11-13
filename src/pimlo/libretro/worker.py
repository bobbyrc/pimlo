"""Child process: owns one libretro core and serves requests over a socket fd.

Started as `python -I -m pimlo.libretro.worker`. It runs native core code, so it never trusts or
unpickles anything; every reply goes through wire.py.
"""
import argparse
import os
import select
import socket
import sys
import threading
import time

from pimlo.libretro import wire
from pimlo.libretro.core import Core


def handle(core: Core, op: str, kw: dict):
    if op == "describe":
        return core.describe() if core.loaded else {"info": core.info}
    if op == "load_game":
        return core.load_game(kw["rom_path"], kw.get("save_ram"))
    if op == "unload_game":
        core.unload_game()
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
        if kw.get("memory"):
            result["memory"] = [core.read_address(a, n) for a, n in kw["memory"]]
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
        return {"blob": core.serialize(), "frame_no": core.frame_no}
    if op == "unserialize":
        core.unserialize(kw["blob"], kw.get("frame_no"))
        return None
    if op == "status":
        return {"pid": os.getpid(), "frame_no": core.frame_no, "video_frames": core.video_frames}
    raise ValueError(f"unknown op {op!r}")


def _watch_parent(parent: int) -> None:
    """Exit when the parent is gone, even while the core is stuck inside retro_run."""
    while True:
        time.sleep(1.0)
        if os.getppid() != parent:
            os._exit(0)


def main() -> int:
    os.dup2(2, 1)  # a core's prints go to stderr; stdout must never carry anything but replies
    parent = os.getppid()
    threading.Thread(target=_watch_parent, args=(parent,), daemon=True).start()
    ap = argparse.ArgumentParser()
    ap.add_argument("--core", required=True)
    ap.add_argument("--fd", type=int, required=True)
    ap.add_argument("--system-dir", required=True)
    ap.add_argument("--option", action="append", default=[], metavar="key=value")
    ap.add_argument("--screen", default=None, metavar="WxH")
    ap.add_argument("--ram-base", type=int, default=None)
    args = ap.parse_args()

    options = dict(o.partition("=")[::2] for o in args.option)
    screen = tuple(int(x) for x in args.screen.split("x")) if args.screen else None
    sock = socket.socket(fileno=args.fd)
    core = Core(args.core, options, args.system_dir, screen=screen, ram_base=args.ram_base)

    while True:
        try:
            ready, _, _ = select.select([sock], [], [], 1.0)
        except (OSError, ValueError):
            return 0
        if not ready:
            if os.getppid() != parent:  # the parent is gone: a child must not outlive it
                return 0
            continue
        try:
            req = wire.recv(sock, None)
        except (ConnectionError, OSError, wire.ProtocolError):
            return 0
        op, kw = req["op"], req["args"]
        if op == "quit":
            wire.send(sock, {"ok": True, "result": None}, None)
            return 0
        try:
            reply = {"ok": True, "result": handle(core, op, kw)}
        except Exception as e:  # report every failure to the parent; never die on a request
            reply = {"ok": False, "type": type(e).__name__, "error": str(e)}
        try:
            wire.send(sock, reply, None)
        except (ConnectionError, OSError):
            return 0


if __name__ == "__main__":
    sys.exit(main())
