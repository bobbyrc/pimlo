"""Parent-side API: runs the emulator in a child worker process and talks to it over a socketpair."""
import io
import multiprocessing.connection
import os
import signal
import socket
import struct
import subprocess
import sys
import tempfile
import time
import wave
import zlib
from pathlib import Path


class EmulatorDied(RuntimeError):
    """Worker exited or the connection broke."""


class EmulatorHung(EmulatorDied):
    """No reply within the timeout; the worker was killed."""


class EmulatorService:
    def __init__(self, core_path: str, options: dict[str, str] | None = None,
                 timeout_s: float = 5.0, system_dir: str | None = None):
        self.core_path = core_path
        self.options = dict(options or {})
        self.timeout_s = timeout_s
        self.system_dir = system_dir or tempfile.mkdtemp(prefix="emu-sys-")
        self._proc = None
        self._conn = None
        self._game = None
        self._snapshot = None

    @property
    def pid(self) -> int | None:
        return self._proc.pid if self._proc is not None else None

    def start(self) -> None:
        a, b = socket.socketpair()
        args = [sys.executable, "-I", str(Path(__file__).with_name("worker.py")),
                "--core", self.core_path, "--fd", str(b.fileno()),
                "--system-dir", self.system_dir]
        for k, v in self.options.items():
            args += ["--option", f"{k}={v}"]
        self._proc = subprocess.Popen(args, pass_fds=[b.fileno()])
        b.close()
        self._conn = multiprocessing.connection.Connection(a.detach())

    def _kill(self) -> None:
        if self._proc is None:
            return
        try:
            os.kill(self._proc.pid, signal.SIGKILL)
        except ProcessLookupError:
            pass
        self._proc.wait()
        if self._conn is not None:
            self._conn.close()
        self._proc = self._conn = None

    def _died(self, op: str, pid: int):
        try:
            rc = self._proc.wait(timeout=1)
        except subprocess.TimeoutExpired:
            rc = None
        self._kill()
        return EmulatorDied(f"{op}: worker {pid} exited ({rc})")

    def _call(self, op: str, timeout: float | None = None, **kw):
        if self._proc is None or self._conn is None:
            raise EmulatorDied("not running")
        pid = self._proc.pid
        t = timeout or self.timeout_s
        try:
            self._conn.send((op, kw))
        except (EOFError, OSError):
            raise self._died(op, pid) from None
        if not self._conn.poll(t):
            self._kill()
            raise EmulatorHung(f"{op}: no reply in {t:.1f} s; worker {pid} killed")
        try:
            status, result = self._conn.recv()
        except (EOFError, OSError):
            raise self._died(op, pid) from None
        if status == "err":
            raise RuntimeError(result)
        return result

    def stop(self) -> None:
        if self._proc is None:
            return
        try:
            self._call("quit", timeout=2)
        except EmulatorDied:
            pass
        if self._proc is not None:
            try:
                self._proc.wait(timeout=2)
            except subprocess.TimeoutExpired:
                pass
        self._kill()

    def restart(self, resume: bool = True) -> float:
        t0 = time.perf_counter()
        self._kill()
        self.start()
        if self._game:
            self.load_game(*self._game)
        if resume and self._snapshot:
            self._call("unserialize", blob=self._snapshot)
        return time.perf_counter() - t0

    def load_game(self, rom_path: str, save_ram_path: str | None = None) -> dict:
        save = None
        if save_ram_path and os.path.exists(save_ram_path):
            save = Path(save_ram_path).read_bytes()
        info = self._call("load_game", rom_path=rom_path, save_ram=save)
        self._game = (rom_path, save_ram_path)
        return info

    def unload_game(self) -> None:
        if self._game and self._game[1]:
            size = self._describe()["regions"]["save_ram"]
            if size > 0:
                data = self.read_memory("save_ram", 0, size)
                path = Path(self._game[1])
                tmp = path.with_name(path.name + ".tmp")
                tmp.write_bytes(data)
                os.replace(tmp, path)
        self._call("unload_game")
        self._game = None
        self._snapshot = None  # restart() must not unserialize into a core with no game

    def _describe(self) -> dict:
        return self._call("describe")

    def run(self, frames: int, buttons: list[str] = (), video: bool = False,
            audio: bool = False) -> dict:
        return self._call("run", timeout=max(self.timeout_s, frames * 0.01), frames=frames,
                          buttons=list(buttons), video=video, audio=audio)

    def screenshot(self) -> dict:
        return self._call("screenshot")

    def audio(self) -> bytes:
        return self._call("audio")

    def read_memory(self, region: str, offset: int, length: int) -> bytes:
        return self._call("read_memory", region=region, offset=offset, length=length)

    def read_address(self, address: int, length: int) -> bytes:
        return self._call("read_address", address=address, length=length)

    def reset(self) -> None:
        self._call("reset")

    def snapshot(self) -> bytes:
        blob = self._call("serialize")
        self._snapshot = blob
        return blob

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
