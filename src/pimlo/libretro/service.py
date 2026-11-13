"""Parent-side API: runs a libretro core in a child worker process and talks to it over a socketpair.

A dead or hung worker is killed by PID; every call has a deadline, so a hang shows up as an error.
"""
import io
import os
import socket
import struct
import subprocess
import sys
import tempfile
import time
import wave
import zlib
from pathlib import Path

from pimlo.libretro import wire

LOAD_TIMEOUT_S = 30.0  # a fresh worker's Python start, core init and ROM load
BATTERY_EVERY_S = 60.0  # run() writes the battery file at most this often, only when its bytes changed


class EmulatorDied(RuntimeError):
    """Worker exited or the connection broke."""


class EmulatorHung(EmulatorDied):
    """No reply (or send blocked) in time; the worker was killed."""


class EmulatorService:
    def __init__(self, core_path: str, options: dict[str, str] | None = None,
                 timeout_s: float = 5.0, system_dir: str | None = None, *,
                 screen: tuple[int, int] | None = None, ram_base: int | None = None):
        self.core_path = core_path
        self.options = dict(options or {})
        self.timeout_s = timeout_s
        self.system_dir = system_dir or tempfile.mkdtemp(prefix="pimlo-emu-sys-")
        self.screen = screen
        self.ram_base = ram_base
        self.snapshot_frame = None
        self._proc = None
        self._sock = None
        self._game = None  # (rom_path, save_ram_path) of the loaded game
        self._battery_written = None
        self._battery_t = 0.0
        self._snapshot = None

    @property
    def pid(self) -> int | None:
        return self._proc.pid if self._proc is not None else None

    def start(self) -> None:
        a, b = socket.socketpair()
        args = [sys.executable, "-I", "-m", "pimlo.libretro.worker", "--core", self.core_path,
                "--fd", str(b.fileno()), "--system-dir", self.system_dir]
        for k, v in self.options.items():
            args += ["--option", f"{k}={v}"]
        if self.screen:
            args += ["--screen", f"{self.screen[0]}x{self.screen[1]}"]
        if self.ram_base is not None:
            args += ["--ram-base", str(self.ram_base)]
        try:
            # new session: a terminal Ctrl-C must not kill the worker before stop() writes the battery
            self._proc = subprocess.Popen(args, pass_fds=[b.fileno()], stdin=subprocess.DEVNULL,
                                          stdout=subprocess.DEVNULL, start_new_session=True)
        except BaseException:
            a.close()
            raise
        finally:
            b.close()
        self._sock = a

    def _kill(self) -> None:
        if self._proc is None:
            return
        self._proc.kill()  # a no-op once the child was reaped, so a reused pid is never signalled
        self._proc.wait()
        if self._sock is not None:
            self._sock.close()
        self._proc = self._sock = None

    def _died(self, op: str, pid: int) -> EmulatorDied:
        try:
            rc = self._proc.wait(timeout=1)
        except subprocess.TimeoutExpired:
            rc = None
        self._kill()
        return EmulatorDied(f"{op}: worker {pid} exited ({rc})")

    def _call(self, op: str, timeout: float | None = None, **args):
        if self._proc is None or self._sock is None:
            raise EmulatorDied("not running")
        pid = self._proc.pid
        t = timeout or self.timeout_s
        deadline = time.monotonic() + t
        try:
            wire.send(self._sock, {"op": op, "args": args}, deadline)
            reply = wire.recv(self._sock, deadline)
        except TimeoutError:
            self._kill()
            raise EmulatorHung(f"{op}: no reply in {t:.1f} s; worker {pid} killed") from None
        except OSError:  # includes ConnectionError: the worker closed or broke the pipe
            raise self._died(op, pid) from None
        except wire.ProtocolError as e:
            self._kill()
            raise EmulatorDied(f"{op}: bad reply from worker {pid}: {e}") from None
        if not isinstance(reply, dict) or "ok" not in reply:
            self._kill()
            raise EmulatorDied(f"{op}: bad reply from worker {pid}: no ok field")
        if reply["ok"]:
            return reply["result"]
        if reply.get("type") == "ValueError":
            raise ValueError(reply.get("error", ""))
        raise RuntimeError(f"{reply.get('type')}: {reply.get('error')}")

    def stop(self) -> None:
        if self._proc is None:
            return
        try:
            self._write_battery_quietly()
            try:
                self._call("quit", timeout=2)
            except EmulatorDied:
                pass
            if self._proc is not None:
                try:
                    self._proc.wait(timeout=2)
                except subprocess.TimeoutExpired:
                    pass
        finally:
            self._kill()

    def restart(self, resume: bool = True) -> float:
        t0 = time.perf_counter()
        self._kill()
        self.start()
        if self._game is not None:
            self._load(*self._game)  # a fresh worker: no unload-first step
        if resume and self._snapshot is not None:
            self._call("unserialize", timeout=max(LOAD_TIMEOUT_S, self.timeout_s),
                       blob=self._snapshot, frame_no=self.snapshot_frame)
        return time.perf_counter() - t0

    def _load(self, rom_path: str, save_ram_path: str | None) -> dict:
        save = None
        if save_ram_path and os.path.exists(save_ram_path):
            save = Path(save_ram_path).read_bytes()
        info = self._call("load_game", timeout=max(LOAD_TIMEOUT_S, self.timeout_s),
                          rom_path=rom_path, save_ram=save)
        self._game = (rom_path, save_ram_path)
        self._battery_written = save
        self._battery_t = time.monotonic()
        return info

    def load_game(self, rom_path: str, save_ram_path: str | None = None) -> dict:
        if self._game is not None:
            self.unload_game()
        return self._load(rom_path, save_ram_path)

    def unload_game(self) -> None:
        self._write_battery()
        self._call("unload_game")
        self._game = None
        self._snapshot = None  # restart() must not unserialize into a core with no game
        self.snapshot_frame = None

    def _write_battery(self) -> None:
        if self._game is None or not self._game[1]:
            return
        self._battery_t = time.monotonic()
        size = self.describe()["regions"]["save_ram"]
        if size <= 0:
            return
        data = self.read_memory("save_ram", 0, size)
        if data == self._battery_written:
            return
        path = Path(self._game[1])
        path.parent.mkdir(parents=True, exist_ok=True)
        tmp = path.with_name(path.name + ".tmp")
        tmp.write_bytes(data)
        os.replace(tmp, path)
        self._battery_written = data

    def _write_battery_quietly(self) -> None:
        try:
            self._write_battery()
        except Exception:  # stop() and periodic writes must never fail the caller; the next write retries
            pass

    def describe(self) -> dict:
        return self._call("describe")

    def run(self, frames: int, buttons: list[str] = (), video: bool = False,
            audio: bool = False, memory: tuple[tuple[int, int], ...] = ()) -> dict:
        r = self._call("run", timeout=max(self.timeout_s, frames * 0.01), frames=frames,
                       buttons=list(buttons), video=video, audio=audio,
                       memory=[list(m) for m in memory])
        if self._game is not None and time.monotonic() - self._battery_t >= BATTERY_EVERY_S:
            self._write_battery_quietly()
        return r

    def screenshot(self) -> dict:
        return self._call("screenshot")

    def audio(self) -> bytes:
        return self._call("audio")

    def read_memory(self, region: str, offset: int, length: int) -> bytes:
        return self._call("read_memory", region=region, offset=offset, length=length)

    def read_address(self, address: int, length: int) -> bytes:
        return self._call("read_address", address=address, length=length)

    def reset(self) -> None:
        # pimlo itself never calls this while owner decision D3 stands (no rewinds, no resets)
        self._call("reset")

    def snapshot(self) -> bytes:
        r = self._call("serialize")
        self._snapshot, self.snapshot_frame = r["blob"], r["frame_no"]
        return r["blob"]

    def restore(self, blob: bytes) -> None:
        frame = self.status()["frame_no"]
        self._call("unserialize", blob=blob, frame_no=frame)
        self._snapshot, self.snapshot_frame = blob, frame

    def status(self) -> dict:
        d = self._call("status")
        d["loaded"] = self._game is not None
        return d


def png_bytes(width: int, height: int, rgb: bytes) -> bytes:
    row = width * 3
    raw = b"".join(b"\x00" + rgb[y * row:(y + 1) * row] for y in range(height))

    def chunk(tag: bytes, data: bytes) -> bytes:
        return (struct.pack(">I", len(data)) + tag + data
                + struct.pack(">I", zlib.crc32(tag + data) & 0xFFFFFFFF))

    ihdr = struct.pack(">IIBBBBB", width, height, 8, 2, 0, 0, 0)  # 8-bit RGB
    return (b"\x89PNG\r\n\x1a\n" + chunk(b"IHDR", ihdr)
            + chunk(b"IDAT", zlib.compress(raw, 6)) + chunk(b"IEND", b""))


def wav_bytes(pcm: bytes, sample_rate: int) -> bytes:
    buf = io.BytesIO()
    with wave.open(buf, "wb") as w:
        w.setnchannels(2)
        w.setsampwidth(2)
        w.setframerate(sample_rate)
        w.writeframes(pcm)
    return buf.getvalue()
