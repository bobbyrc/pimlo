# Real MCP client demo: starts mcp_server.py over stdio and drives the emulator through its tools.
import argparse
import asyncio
import base64
import json
import os
import sys
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))

from mcp import ClientSession, StdioServerParameters
from mcp.client.stdio import stdio_client

SERVER = Path(__file__).resolve().parent / "mcp_server.py"
FORBIDDEN = ("write", "poke", "state", "restore", "rewind", "save")


def clip(o):
    """Cut every wav_base64 string to its first 60 characters so the JSON stays small."""
    if isinstance(o, dict):
        return {k: (v[:60] if k == "wav_base64" and isinstance(v, str) else clip(v)) for k, v in o.items()}
    if isinstance(o, list):
        return [clip(x) for x in o]
    return o


def content_record(item, out: Path, step: str) -> dict:
    if item.type == "text":
        try:
            obj = json.loads(item.text)
        except ValueError:
            return {"type": "text", "text": item.text}
        return {"type": "text", "text": json.dumps(clip(obj))}
    if item.type == "image":
        data = base64.b64decode(item.data)
        path = out / f"{step}.png"
        path.write_bytes(data)
        return {"type": "image", "mimeType": item.mimeType, "bytes": len(data), "file": str(path)}
    return {"type": item.type}


async def main(core: str, rom: str, out: Path) -> None:
    roms, saves = out / "roms", out / "saves"
    roms.mkdir(parents=True, exist_ok=True)
    saves.mkdir(parents=True, exist_ok=True)
    link = roms / "pokemon_red.gb"
    if link.is_symlink():
        link.unlink()
    os.symlink(os.path.abspath(rom), link)

    params = StdioServerParameters(
        command=sys.executable,
        args=["-I", str(SERVER), "--core", core, "--roms-dir", str(roms), "--saves-dir", str(saves),
              "--allow-reset"],
    )
    calls: list[dict] = []

    async def call(s, tool: str, args: dict, step: str | None = None) -> None:
        step = step or tool
        t0 = time.perf_counter()
        res = await s.call_tool(tool, args)
        ms = (time.perf_counter() - t0) * 1000
        rec = {
            "step": step,
            "tool": tool,
            "arguments": args,
            "elapsed_ms": round(ms, 1),
            "isError": bool(res.isError),
            "content": [content_record(c, out, step) for c in res.content],
        }
        if res.structuredContent is not None:
            rec["structuredContent"] = clip(res.structuredContent)
        calls.append(rec)

    async with stdio_client(params) as (r, w):
        async with ClientSession(r, w) as s:
            await s.initialize()
            listed = await s.list_tools()
            tools = [{"name": t.name, "description": t.description, "inputSchema": t.inputSchema}
                     for t in listed.tools]

            await call(s, "list_games", {})
            await call(s, "load_game", {"name": "pokemon_red.gb"})
            await call(s, "press", {"buttons": [], "frames": 1, "wait_frames": 600})
            await call(s, "screenshot", {"scale": 3}, step="01_intro")
            await call(s, "press", {"buttons": ["START"], "frames": 8, "wait_frames": 120})
            await call(s, "press", {"buttons": ["A"], "frames": 8, "wait_frames": 120})
            await call(s, "screenshot", {"scale": 3}, step="02_after_start")
            await call(s, "read_memory", {"region": "system_ram", "offset": 0, "length": 32})
            await call(s, "audio_chunk", {"max_seconds": 2})
            await call(s, "status", {})
            await call(s, "reset", {})
            await call(s, "press", {"buttons": [], "frames": 1, "wait_frames": 120})
            await call(s, "screenshot", {}, step="03_after_reset")
            await call(s, "read_memory", {"region": "save_ram", "offset": 0, "length": 16})
            await call(s, "unload_game", {})
            await call(s, "load_game", {"name": "../etc/passwd"}, step="refused_load")

    names = [t["name"] for t in tools]
    offending = [n for n in names if any(f in n for f in FORBIDDEN)]
    srm = saves / "pokemon_red.gb.srm"
    doc = {
        "server": str(SERVER),
        "tools": tools,
        "name_check": {"forbidden_substrings": list(FORBIDDEN), "offending_tool_names": offending,
                       "passed": not offending},
        "save_file": {"path": str(srm), "exists": srm.exists(),
                      "bytes": srm.stat().st_size if srm.exists() else None},
        "calls": calls,
    }
    text = json.dumps(doc, indent=2, default=str)
    (out / "mcp_demo.json").write_text(text)
    print(text)


if __name__ == "__main__":
    ap = argparse.ArgumentParser()
    ap.add_argument("--core", required=True)
    ap.add_argument("--rom", required=True)
    ap.add_argument("--out", required=True)
    a = ap.parse_args()
    asyncio.run(main(a.core, a.rom, Path(a.out)))
