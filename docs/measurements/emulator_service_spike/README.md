# Emulator service spike (throwaway)

## What this is

A throwaway spike for `docs/measurements/2026-11-emulator-service.md`. A libretro core runs in its own worker process. The parent talks to it over a socketpair. An MCP server sits on the same API. It is not product code, and nothing in `src/` imports it.

## Files

| File | What it does |
|---|---|
| `libretro.py` | ctypes libretro frontend: loads a core .dylib, video, audio, input, memory reads, reset, serialize. Runs only inside the worker. |
| `worker.py` | The child process: one core, answers requests from the parent. |
| `service.py` | The parent-side API `EmulatorService`. Kills a worker that dies or stops answering and restarts it. PNG and WAV helpers. |
| `check.py` | Evidence: video and audio delivery, reset keeps save RAM, memory reads, kill -9 and hang recovery. |
| `bench.py` | Headless speed: in-process, through the service, per-frame video and audio, and a turn-like call pattern. |
| `bench_stable_retro.py` | The same speeds through pimlo's stable-retro adapter, plus stable-retro's reset and GIL behaviour. Runs in the repo's own environment. |
| `mcp_server.py` | Stdio MCP server over the service: list_games, load_game, unload_game, press, screenshot, audio_chunk, read_memory, reset, status; reset only with `--allow-reset`; turbo buttons dropped. |
| `mcp_demo.py` | A real MCP client that starts the server, lists its tools and calls each one. |
| `parity.py` | `record` runs pimlo's stable-retro adapter through a fixed press script and saves work-RAM and screen hashes plus a stable-retro snapshot (repo environment); `replay` runs the same script through the service and compares (`--offset 3`: stable-retro steps 3 frames during setup). |

## Get the cores (never commit them)

Put each core in its own new, empty directory. Download it from the official libretro buildbot (nightly, macOS arm64): `https://buildbot.libretro.com/nightly/apple/osx/arm64/latest/<core>_libretro.dylib.zip`, then unzip it.

The builds measured (Last-Modified 2026-11-12):

| Core | Library version | dylib sha256 |
|---|---|---|
| gambatte | `v0.5.0-netlink 77f2567` | `1308505fff00780cf8a3b8977e66248d267d695d52941c16ff36a540d59bdba0` |
| sameboy | `1.0.5 90e2899` | `bd66272935c44fc234430f763f2abc97f3d03f235521f31e2757f53374101e40` |
| genesis_plus_gx | `v1.7.4 b9c2316` | `b58f2e2df4b1c708d8f60be54491182efd002033a4e7ee6f3c35e4a8f6249aa8` |

Also usable: stable-retro's own build at `.venv/lib/python3.12/site-packages/stable_retro/cores/gambatte_libretro.dylib`, after `uv sync`.

Nightly "latest" moves, so record the sha256 of what you download.

## ROMs (never commit them)

- Your own Pokémon Red ROM. pimlo's default path is `~/.local/share/pimlo/roms/pokemon_red.gb`. The scripts only read it.
- The free Genesis homebrew Airstriker, which ships with stable-retro: `.venv/lib/python3.12/site-packages/stable_retro/data/stable/Airstriker-Genesis-v0/rom.md`.

## Run

From the repo root, with `CORES` set to where you unzipped the cores, `OUT` set to a temp directory, and `ROM` set to your ROM path:

```
uv run --isolated --no-project --with numpy python -I docs/measurements/emulator_service_spike/check.py --core $CORES/gambatte/gambatte_libretro.dylib --rom $ROM --out $OUT/check_gambatte
uv run --isolated --no-project --with numpy python -I docs/measurements/emulator_service_spike/bench.py --core $CORES/gambatte/gambatte_libretro.dylib --rom $ROM --out $OUT/bench_gambatte
uv run --isolated --no-project --with numpy python -I docs/measurements/emulator_service_spike/bench.py --core .venv/lib/python3.12/site-packages/stable_retro/cores/gambatte_libretro.dylib --rom $ROM --out $OUT/bench_gambatte_stable_retro_build
uv run --isolated --no-project --with numpy python -I docs/measurements/emulator_service_spike/bench.py --core $CORES/sameboy/sameboy_libretro.dylib --rom $ROM --out $OUT/bench_sameboy
uv run python docs/measurements/emulator_service_spike/bench_stable_retro.py --rom $ROM --out $OUT/stable_retro
uv run --isolated --no-project --with numpy python -I docs/measurements/emulator_service_spike/check.py --core $CORES/genesis_plus_gx/genesis_plus_gx_libretro.dylib --rom .venv/lib/python3.12/site-packages/stable_retro/data/stable/Airstriker-Genesis-v0/rom.md --out $OUT/check_genesis --option genesis_plus_gx_addr_error=disabled
uv run --isolated --no-project --with numpy python -I docs/measurements/emulator_service_spike/bench.py --core $CORES/genesis_plus_gx/genesis_plus_gx_libretro.dylib --rom .venv/lib/python3.12/site-packages/stable_retro/data/stable/Airstriker-Genesis-v0/rom.md --out $OUT/bench_genesis --option genesis_plus_gx_addr_error=disabled
uv run --isolated --no-project --with numpy --with mcp==1.30.0 python -I docs/measurements/emulator_service_spike/mcp_demo.py --core $CORES/gambatte/gambatte_libretro.dylib --rom $ROM --out $OUT/mcp
uv run python docs/measurements/emulator_service_spike/parity.py record --rom $ROM --out $OUT/parity
uv run --isolated --no-project --with numpy python -I docs/measurements/emulator_service_spike/parity.py replay --core .venv/lib/python3.12/site-packages/stable_retro/cores/gambatte_libretro.dylib --rom $ROM --out $OUT/parity
```

Each script prints its JSON and writes it (and PNG/WAV files) under its `--out` directory. Run benchmarks one at a time on an otherwise idle machine. Numbers from concurrent runs are not comparable.

`--option genesis_plus_gx_addr_error=disabled` is needed because Genesis Plus GX emulates 68000 address errors by default, and Airstriker stops on one ("68K Address Error") at about frame 400 with it on.

## Safety and rules

- A downloaded core is native code and runs inside the worker process. Keep each download in its own directory, and prefer the official buildbot.
- Scripts run with `python -I` and add only their own directory to the import path.
- Scripts write only under `--out` and a temp system directory.
- No API call writes emulator memory. Two internal paths do: the battery file copied into save RAM at load (as a frontend loads a `.srm`), and the crash-recovery restore (`retro_unserialize`) inside `EmulatorService.restart`. Loading a battery file at power-on needs an owner ruling under rule 5 before pimlo uses it (framework-mode spec, D3).
- Running the scripts writes `__pycache__` into this folder; set `PYTHONDONTWRITEBYTECODE=1` or delete it afterwards.
- Save states (`snapshot`) exist only for crash recovery inside the service. The MCP server exposes no tool to save, load or rewind a state (pimlo owner rule 5).
