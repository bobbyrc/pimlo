import asyncio
import base64
import json
import os
import re
import signal
import sys
from contextlib import asynccontextmanager
from pathlib import Path

import pytest

mcp = pytest.importorskip("mcp")
from mcp import ClientSession, StdioServerParameters  # noqa: E402
from mcp.client.stdio import stdio_client  # noqa: E402

import stable_retro  # noqa: E402

ROM = Path(stable_retro.__file__).parent / "data" / "stable" / "Airstriker-Genesis-v0" / "rom.md"
FORBIDDEN = ("write", "poke", "state", "restore", "rewind", "save")
TOOLS = {"list_games", "load_game", "unload_game", "press", "screenshot", "audio_chunk", "read_memory", "status"}


@asynccontextmanager
async def server(tmp_path: Path, *extra: str):
    roms, saves = tmp_path / "roms", tmp_path / "saves"
    roms.mkdir()
    saves.mkdir()
    (roms / "airstriker.md").symlink_to(ROM)
    params = StdioServerParameters(
        command=sys.executable,
        args=["-m", "pimlo.mcp_emulator", "--roms", str(roms), "--saves", str(saves), *extra],
        env={**os.environ, "TMPDIR": str(tmp_path)},  # the server's system dir goes under tmp_path
    )
    async with stdio_client(params) as (r, w):
        async with ClientSession(r, w) as s:
            await s.initialize()
            yield s


def text(res) -> str:
    assert not res.isError, res.content
    return res.content[0].text


def as_json(res) -> dict:
    return json.loads(text(res))


def test_round_trip(tmp_path):
    async def run():
        async with server(tmp_path) as s:
            names = {t.name for t in (await s.list_tools()).tools}
            assert names == TOOLS
            assert not [n for n in names if any(f in n for f in FORBIDDEN)]

            assert as_json(await s.call_tool("status", {})) == {"game": None}
            games = await s.call_tool("list_games", {})
            assert [c.text for c in games.content] == ["airstriker.md"] or \
                (games.structuredContent or {}).get("result") == ["airstriker.md"]

            loaded = text(await s.call_tool("load_game", {"name": "airstriker.md"}))
            assert "START" in loaded and "320x224" in loaded

            pressed = text(await s.call_tool("press", {"buttons": ["START"], "frames": 8, "wait_frames": 30}))
            assert re.fullmatch(r"frame \d+", pressed) and int(pressed.split()[1]) > 0

            shot = await s.call_tool("screenshot", {})
            assert not shot.isError
            images = [c for c in shot.content if c.type == "image"]
            assert len(images) == 1
            png = base64.b64decode(images[0].data)
            assert png.startswith(b"\x89PNG")
            assert int.from_bytes(png[16:20], "big") == 960 and int.from_bytes(png[20:24], "big") == 672

            hexed = text(await s.call_tool("read_memory", {"region": "system_ram", "offset": 0, "length": 16}))
            assert len(hexed) == 32 and re.fullmatch(r"[0-9a-f]{32}", hexed)

            audio = as_json(await s.call_tool("audio_chunk", {}))
            assert audio["frames"] > 0

            assert as_json(await s.call_tool("status", {}))["game"] == "airstriker.md"

            bad = await s.call_tool("load_game", {"name": "../rom.md"})
            assert bad.isError
            bad_btn = await s.call_tool("press", {"buttons": ["TURBO"]})
            assert bad_btn.isError

            # reset is not a tool without --allow-reset
            assert "reset" not in {t.name for t in (await s.list_tools()).tools}

            text(await s.call_tool("unload_game", {}))
            assert (tmp_path / "saves" / "airstriker.md.srm").exists()

    asyncio.run(run())


def test_crash_is_restarted(tmp_path):
    async def run():
        async with server(tmp_path) as s:
            text(await s.call_tool("load_game", {"name": "airstriker.md"}))
            text(await s.call_tool("press", {"buttons": [], "frames": 1, "wait_frames": 0}))
            pid = as_json(await s.call_tool("status", {}))["pid"]
            os.kill(pid, signal.SIGKILL)

            res = await s.call_tool("press", {"buttons": [], "frames": 1, "wait_frames": 0})
            assert res.isError and "restarted" in res.content[0].text
            assert text(await s.call_tool("press", {"buttons": [], "frames": 1, "wait_frames": 0})).startswith("frame ")
            assert as_json(await s.call_tool("status", {}))["pid"] != pid

    asyncio.run(run())


def test_allow_reset_registers_reset(tmp_path):
    async def run():
        async with server(tmp_path, "--allow-reset") as s:
            names = {t.name for t in (await s.list_tools()).tools}
            assert names == TOOLS | {"reset"}
            text(await s.call_tool("load_game", {"name": "airstriker.md"}))
            assert text(await s.call_tool("reset", {})) == "console reset; battery save kept"
            assert text(await s.call_tool("press", {"buttons": [], "frames": 1, "wait_frames": 0})).startswith("frame ")

    asyncio.run(run())
