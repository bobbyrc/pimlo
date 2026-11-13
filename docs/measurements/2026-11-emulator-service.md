# Emulator service: research and a throwaway spike (2026-11-12)

**Question (owner, 2026-11-12).** "Would it be helpful to make our own emulator based on libretro
cores that is custom built for this type of use case? Can run headless, can provide video and sound
input, has full MCP support for inputs, reading memory, loading and unloading games, etc." The
owner chose research plus a throwaway spike. Nothing in `src/` changes here.

**Answer: not a new emulator, a small emulator *service*. Worth building, in stages, behind a
switch.** pimlo already runs libretro cores: stable-retro is itself a libretro frontend (C++, with a
Python binding) that loads the same kind of core `.dylib` with `dlopen`. What hurts is not the cores
but the way they are hosted: inside pimlo's Python process, through a binding that holds Python's
lock (the GIL) while the core runs, with no reset, no core options and one emulator per process.
The spike moves a core into its own worker process, behind a narrow API, with an MCP server on top.
It shows, on hyperion (M1 Max):

- **Speed is not a constraint.** Pokémon Red runs at about 9,200 frames per second headless through
  the service, the same as stable-retro's raw core (about 9,400), or about 150 times real time.
  Delivering every frame's picture and sound to the client costs one round trip per frame and still
  runs 2,400-2,800 frames per second.
- **The parent survives a dead or hung core.** `kill -9` of the worker is detected in 2 ms and a
  wedged worker (stopped with SIGSTOP) in 2.0 s (the timeout); the worker restarts and resumes from
  the last crash snapshot in 66-89 ms, with work RAM byte-identical to the snapshot. This is GitHub
  issue #10, fixed by construction, as long as every send to the worker also has a deadline (the
  spike's sends do not yet; see 4.4).
- **A console reset leaves the cartridge save RAM alone.** libretro's `retro_reset` reboots the game
  and writes nothing to save RAM: 32 KiB before and after, 0 bytes different, and the boot screen
  after reset equals the boot screen after power-on. The save RAM held a test pattern the service
  loaded at power-on, not a save the game wrote, and keeping a save across a process restart needs
  that power-on load, which is a harness write still awaiting an owner ruling (D3).
- **The service matches stable-retro.** With stable-retro's own gambatte binary or the buildbot one,
  the same presses give the same 8 KiB of work RAM at all 7 checkpoints, and a stable-retro crash
  snapshot restores into the service when it runs stable-retro's binary.
- **An MCP client can play.** A real MCP client (the official `mcp` 1.30.0 SDK) lists nine tools
  and plays the title screen; no tool writes memory or touches save states.

Recommendation, frozen API and effort are at the end: a Python worker process using `ctypes`, about
four working days of agent time, with stable-retro kept as the default until a parity test and a
24-hour run pass. If the owner wants only issue #10 fixed, an external watchdog does that in hours
(option 0 below).

Every number below comes from the spike under `docs/measurements/emulator_service_spike/`; the
commands to rerun it are in [Commands](#commands). "Measured" means the spike or a command printed
it; "read" means I read it in source or documentation (link given); "inferred" is my conclusion.

## 1. What the emulator layer has cost us

| # | Cost | Source | Would the service fix it? | Worth |
|---|---|---|---|---|
| 1 | **An emulator call can hang holding the GIL, so the in-process watchdog cannot fire** (issue #10, seen once on hyperion; `sample` showed the game thread inside gambatte's `retro_run`, every other thread waiting for the GIL). | Issue #10; `service.py:323` (`_watch_bot` is a Python thread); read: stable-retro's binding defines `.def("step", &PyRetroEmulator::step)` with no GIL release (`src/retro.cpp:507` at the pinned commit `089f3fd`). Measured: a Python thread spinning during a loop of `em.step()` gets 0.49 of the increments it gets while the main thread sleeps (two runs: 0.489, 0.486), which is what two threads sharing one lock look like. | **Yes.** The core runs in another process; the parent sees a reply timeout and kills the worker by PID. Measured: hang detected in 2.005-2.008 s (2 s timeout), worker restarted in 80-89 ms. | High when it happens: on apple a hang would freeze the stream and the bot forever. Rare (seen once). |
| 2 | **The PyPI wheel has no Game Boy core**, so pimlo builds stable-retro from a pinned source commit with cmake (README: first `uv sync` takes 3-6 min). | `pyproject.toml:23-31`. Measured: the `stable_retro-1.0.1-cp312-cp312-macosx_11_0_arm64.whl` on PyPI contains nine cores (stella, mednafen_pce_fast, picodrive, genesis_plus_gx, fceumm, snes9x, melonds, mednafen_saturn, mgba) and no gambatte. stable-retro's macOS page says gambatte is not supported on Apple Silicon ([macos_installation](https://stable-retro.farama.org/macos_installation/)), which is out of date: the pinned source build does build it. | **Yes.** The libretro buildbot publishes signed macOS arm64 builds of gambatte, sameboy, gearboy, mgba, genesis_plus_gx, picodrive, snes9x, bsnes, mesen, swanstation, pcsx_rearmed, mednafen_psx and mupen64plus_next, among others (measured: buildbot index listing). | Medium: one less native build per machine and per CI runner; also unpins pimlo from one stable-retro commit. |
| 3 | **No console reset that keeps the cartridge save.** The admin's Reset logs `command_failed`; framework-mode D3 assumed a save-keeping reset would need the harness to write save RAM. | AGENTS.md ("Emulator, games and the Platform"); `docs/superpowers/specs/2026-11-12-framework-mode-design.md` D3. Read: stable-retro's C++ `Emulator::reset()` calls `retro_reset` (`src/emulator.cpp:216-246`) but the Python binding does not expose it. Measured: the binding's methods are `add_cheat, clear_cheats, configure_data, controller_devices, get_audio, get_audio_rate, get_resolution, get_rotation, get_screen, get_screen_rate, get_state, load_core_info, max_players, set_button_mask, set_controller_port_device, set_state, step` (no reset). | **Yes, technically.** Measured with gambatte and Genesis Plus GX: after `retro_reset` the save RAM is byte-identical. **But the owner decided "no reset for now" (D3, 2026-11-12)**, so this only changes D3's facts: the reset itself needs no harness write. Keeping a save across a process restart or an unload still does (the battery file copied into save RAM at power-on), and that part of D3's ruling stands. | Low today (decided against). |
| 4 | **AGENTS.md's "env.reset() wipes the save" does not hold for pimlo's setup.** | Measured (`bench_stable_retro.py`, reset): pimlo makes its env with `state=State.NONE`, and then `env.reset()` neither restarts the console (screen 120 frames after it ≠ boot screen) nor changes the mapped 8 KiB save-RAM bank (`sram_block_equal: true`). Read (`stable_retro/retro_env.py:274-282`): with no initial state, `reset()` zeroes the buttons and steps one frame; with one, it restores that state, which carries the save RAM from when the state was made. So "wipes" holds only for an env started from a save state. | n/a (a doc correction; see "Discovered issues"). | Low. |
| 5 | **One emulator at a time per process.** stable-retro refuses a second emulator while the first is open ("Cannot create multiple emulator instances per process, make sure to call env.close() …"); after `close()` a new one works. | Measured (both cases; command in [Commands](#commands)). The experiments in `src/pimlo/experiments/` each close and reopen. | **Yes.** One worker per emulator; benches and experiments can run several at once. | Medium for benching and A/B work. |
| 6 | **No core options.** stable-retro gives no way to set a core's options, so pimlo gets whatever defaults that build has. | Measured: no option method in the binding list above. Measured in the spike: gambatte declares 31 options, Genesis Plus GX 61. The buildbot Genesis Plus GX defaults `genesis_plus_gx_addr_error` to `enabled`, and with it the bundled Airstriker shows "68K Address Error" at frame 600; with `disabled` it shows its title screen. stable-retro's own Genesis Plus GX build shows the title screen at frame 600 with no options set, so the two builds' defaults differ silently. | **Yes.** The service passes options at load. | Medium: correctness and reproducibility across core builds. |
| 7 | **The game thread must yield the GIL every frame** (`time.sleep(0)`, `runtime.py`, last line) or a free-running loop starves the bot's threads. | `src/pimlo/runtime.py` | **Yes**, the core no longer shares the GIL. | Low. |
| 8 | **stable-retro's data model**: integrations matched by ROM SHA-1, generated data-only integrations for unknown ROMs, refused `.bin`, a 32 MiB ROM limit, gzip-compressed `start.state`. | AGENTS.md ("Generated integrations", "stable-retro"); `src/pimlo/runs.py`; `emulator.py` (32 MiB). | **Partly.** The service loads any file the core accepts by path (Genesis Plus GX lists `md, smd, gen, bin, ...`). pimlo would keep its own game ids, hashes and facts plug-ins. Existing crash snapshots carry over only with the same core binary (3.6, 4.4). | Low to medium. |
| 9 | **Memory map hand-narrowed per console** (`emulator.MEMORY_MAPS` narrows the Game Boy because stable-retro maps video RAM, sprite RAM and cartridge RAM too). | `src/pimlo/emulator.py:41-47`. | **Partly.** gambatte publishes a full libretro memory map (9 descriptors with flags: work RAM, high RAM, video RAM, sprite RAM, ROM, I/O, 32 KiB banked cartridge RAM) where stable-retro maps 6 blocks and one 8 KiB save bank. Genesis Plus GX publishes **no** map (measured: empty), only the "system RAM" and "save RAM" regions. pimlo still needs a per-console table. | Low. |
| 10 | **Frame bus truncation SIGBUS** (fixed in `ea7043e`) and **the audio ring** (`audiobus.py`). | `src/pimlo/framebus.py`, `src/pimlo/audiobus.py`. | **No.** These are pimlo's own transport from the bot to the streamer, not the emulator. A service adds one more hop before them. | None. |
| 11 | **Genesis fixes (PR #58)**: image scale, memory-diff floods, archive frame size. | `docs/measurements/2026-11-genesis-fixes.md`. | **No.** Prompt and archive behaviour, not the emulator. | None. |

So the service fixes four real costs (1, 2, 5, 6), removes two smaller ones (3's premise, 7), and
leaves pimlo's own plumbing (10, 11) as it is.

## 2. Options compared

"Cores on macOS arm64" means a build I could load or a listing I read; "measured" speeds are on
hyperion with Pokémon Red unless stated.

| Option | Cores on macOS arm64 | Headless speed | Audio | Save RAM and a reset that keeps it | Core options | Determinism | Licence for pimlo's repo | Maintenance |
|---|---|---|---|---|---|---|---|---|

| **A. stable-retro as is** (today) | Pinned source build: Game Boy/Color, NES, SNES, Genesis/SMS/GG, 32X, GBA, Atari 2600, PC Engine, Saturn, DS (AGENTS.md). PyPI wheel: no Game Boy (measured). No PS1, no N64 on Apple (README table, [stable-retro README](https://github.com/Farama-Foundation/stable-retro)). | Measured: raw `em.step()` 8,900-9,430 fps; pimlo's adapter `emu.step()` 5,200-5,470 fps; pimlo's per-frame pattern (step, frame, audio) 5,220-5,300 fps. | Yes (measured ratio 1.000 of expected samples). | One 8 KiB save bank readable; no reset (measured). | None. | Same core binary, same inputs: same work RAM as the service, 3 frames apart (3.6). | MIT frontend; it builds GPL and non-commercial cores into pimlo's environment today. | Farama, active; we depend on a pinned commit. |
| **B. stable-retro moved out of process** (same binding in a worker) | Same as A. | Same as A minus IPC. | Yes. | Same as A: still no reset, one 8 KiB bank. | None. | Same. | Same. | Ours: the worker; still the source build. Fixes #10 and crash isolation, nothing else. |
| **0. Fix #10 only** (external watchdog, the issue's own suggestion) | Same as A. | Same as A. | Same. | Same. | None. | Same. | Same. | Hours: `run-forever.sh` kills the PID when `frame.bin`'s sequence stops. Nothing else changes. |
| **C. Patch stable-retro** (fork the binding: release the GIL in `step`, bind `reset`, add an option setter) | Same as A. | Same. | Same. | Reset via the existing C++ `Emulator::reset`. | Needs C++ work in the environment callback. | Same. | Same. | A fork to carry; about a day. Still in-process (a core segfault kills pimlo), still one per process, still the source build. |
| **D. Existing Python libretro bindings** | [libretro.py](https://pypi.org/project/libretro.py/) (JesseTG): "a libretro frontend for Python intended for testing cores", MIT, 0.12.0 (2026-09-23), alpha, Python ≥ 3.12, lists macOS. Coverage of video/audio/memory/options: unverified. Others found (RetroPy, pdretro, libretro-py): unverified. | Not measured. | Unverified. | Unverified. | Unverified. | Core-dependent. | MIT. | Small single-maintainer projects. A candidate for the core layer of E instead of our own 393 lines; worth an hour's evaluation at build time. |
| **E. Custom frontend: Python + ctypes in a worker process (the spike)** | Any buildbot core that renders in software (measured: gambatte, sameboy, genesis_plus_gx; stable-retro's own gambatte dylib also loads). Cores that need an OpenGL/Vulkan context (mupen64plus_next for N64, hardware PS1 renderers) would need a GL context: not covered. Software PS1 cores (swanstation, mednafen_psx) need a BIOS file: not tested. | Measured: gambatte 8,600-9,100 fps in-process, 9,150-9,470 fps through the service; sameboy 600 fps; Genesis Plus GX 2,450 fps. | Yes (measured ratio 1.0008 gambatte, 1.0000 Genesis). sameboy reports 2,097,152 Hz audio: would need resampling. | Measured: save RAM persists through reset; battery file loaded at power-on and written on unload, as a frontend does. | Measured: set at load (`--option`). | Measured: same work RAM as stable-retro at 7 checkpoints; boot screen after reset equals boot after power-on (3.3, 3.6). | Our code needs no GPL licence while pimlo is not distributed; see "Licences". | Ours: about 860 lines in the spike (frontend 393, worker 83, service 190, MCP server 196). |
| **F. Custom frontend in C, Rust or Go** | Same cores. | Would save the ~30 µs per frame of Python callbacks (inferred from the same gambatte binary: 9,400 fps in stable-retro's C++ frontend vs 7,400 in ours). Irrelevant at 60 fps. | Same. | Same. | Same. | Same. | Same. | A second language and build in a Python repo, for speed we do not need. Only worth it for hardware-rendered cores. |
| **G. RetroArch's network command interface** (UDP 55355) | All RetroArch cores. | RetroArch is a GUI app; running it headless on macOS: unverified. | No audio out to another program (none found in [command.c](https://github.com/libretro/RetroArch/blob/master/command.c)); frames only as PNG via `GET_FRAME` (source, undocumented). | Has `RESET`, `SAVE_FILES`/`LOAD_FILES`. | Via RetroArch's config. | Core-dependent. | GPL app run as a separate program. | No documented gamepad-press command ([docs](https://docs.libretro.com/development/retroarch/network-control-interface/)); it exposes `WRITE_CORE_MEMORY` and `LOAD_STATE` on an open UDP port, which rule 5 forbids. Not a fit. |
| **H. PyBoy** | Game Boy only (as far as documented). | README: "x625 realtime" with rendering, "x1014" without ([README](https://github.com/Baekalfen/PyBoy)); not measured here. | Sound API: unverified. | Save RAM and reset: unverified. | n/a. | Unverified. | LGPL-3.0. | Active (2.9.0, 2026-10-30). Breaks rule 3 (any console). |
| **I. Existing emulator MCP servers** | [mcp-retroarch](https://github.com/dmang-dev/mcp-retroarch) (RetroArch over UDP; read and write memory, save/load state, no gamepad input), [PokeMCP](https://github.com/adamescj/PokeMCP) (mGBA Lua; save_state/load_state; Pokémon-specific party and battle tools), mcp-mgba, mgba-mcp (unverified), [mcp-pyboy](https://github.com/ssimonitch/mcp-pyboy) (not working yet per its README). | n/a. | n/a. | — | — | — | MIT where stated. | All small (1-6 stars). Every one that works exposes memory writes or save states, and PokeMCP carries game knowledge: rules 1 and 5 rule them out as-is. |

On determinism: RetroArch's netplay works only with cores that are deterministic ("The core is
deterministic", [netplay docs](https://docs.libretro.com/development/retroarch/netplay/)), but the
docs make no per-core claim for gambatte or Genesis Plus GX, so the table relies on the spike's own
measurements (3.3, 3.6).

What the LLM-plays-games projects do (read, for the tool shape): the Claude Plays Pokémon starter
wraps PyBoy with button presses, screenshots and a memory reader
([ClaudePlaysPokemonStarter](https://github.com/davidhershey/ClaudePlaysPokemonStarter));
VideoGameBench uses PyBoy for Game Boy and pauses the emulator while the model thinks
([paper](https://arxiv.org/abs/2505.18134)). The spike's tool set (press N frames, screenshot,
read memory) is the same shape, minus their game-specific helpers.

### Licences

Read, not legal advice. Core licences ([docs.libretro.com licences](https://docs.libretro.com/development/licenses/)
and each core's LICENSE): gambatte GPLv2, sameboy MIT, mGBA MPL-2.0, bsnes GPLv3, mesen GPLv3,
pcsx_rearmed GPLv2, beetle PSX GPLv2, swanstation GPLv3. **Non-commercial:** Genesis Plus GX and
picodrive ("Redistributions may not be sold, nor may they be used in a commercial product or
activity", [LICENSE.txt](https://raw.githubusercontent.com/libretro/Genesis-Plus-GX/master/LICENSE.txt))
and snes9x ("for non-commercial purposes"). The libretro API header is MIT.

What it means for pimlo (inferred): the GPL's conditions bite when software is distributed. pimlo's
repo is private and ships no cores (the spike's README forbids committing one), so nothing changes
from today, when stable-retro already loads the same GPL cores into pimlo's process. A separate
worker process talking over a socket is the textbook "separate programs" case in the
[GPL FAQ](https://www.gnu.org/licenses/gpl-faq.html#MereAggregation), but the worker itself loads the
core with `dlopen`, so worker plus core is one program; if pimlo were ever published, the worker
would need a GPL-compatible licence. The non-commercial clauses (Genesis, SNES) apply today too;
whether a Twitch stream is a "commercial activity" is a question for the owner.

## 3. The spike

`docs/measurements/emulator_service_spike/`, throwaway, with its own README. The pieces:

- `libretro.py`: a libretro frontend in `ctypes`: loads a core, answers its environment calls
  (pixel format, input descriptors, core options, memory maps), receives video and audio, feeds
  buttons, reads memory, resets, serializes. Runs only inside the worker.
- `worker.py`: the child process, one core, answering `(op, args)` messages on one end of a
  `socketpair`.
- `service.py`: `EmulatorService`, the parent-side API. Each call waits at most a timeout; on no
  reply it kills the worker by PID (`EmulatorHung`), on a broken pipe it reaps it (`EmulatorDied`).
  `restart(resume=True)` starts a new worker, reloads the game and restores the last crash snapshot.
- `mcp_server.py` / `mcp_demo.py`: an MCP server over `EmulatorService`, and a real MCP client.
- `check.py`, `bench.py`, `bench_stable_retro.py`, `parity.py`: the evidence below.

Cores: libretro buildbot nightly, macOS arm64, Last-Modified 2026-11-12: gambatte
`v0.5.0-netlink 77f2567`, sameboy `1.0.5 90e2899`, Genesis Plus GX `v1.7.4 b9c2316` (sha256s in the
spike README). Machine: hyperion, M1 Max, macOS 26.7.1, Python 3.12.15. hyperion's desktop apps
used about 2.5 of 10 cores during the runs (load average 9-16), so every benchmark ran one at a
time and the stable-retro comparison ran twice, interleaved; both runs are shown.

### 3.1 Headless speed

Frames per second, median of 3 runs of 3,600 frames each (run 1 / run 2 where run twice). The
per-frame rows (600 frames) and the turn row (100 turns) are single runs. A rerun after the review
fixes (the `settled` folder) gave gambatte 9,451, sameboy 625 and Genesis 2,512 frames per second
through the service, within the spread above.

| What | gambatte (buildbot) | gambatte (stable-retro's own build) | sameboy | Genesis Plus GX (Airstriker) |
|---|---|---|---|---|
| stable-retro, raw `em.step()` | — | **8,900 / 9,431** | — | — |
| stable-retro, pimlo's adapter `emu.step()` | — | 5,198 / 5,468 | — | — |
| stable-retro, pimlo's per-frame pattern (step + frame + audio; + memory) | — | 5,218 / 5,298 (4,474-5,041 with an 8 KiB memory read) | — | — |
| spike frontend, in-process | 8,776 / 8,636 | 7,417 / 7,444 | 601 | 2,441 |
| spike frontend, in-process, converting the picture and taking audio every frame | 4,959 / 5,257 | 4,742 / 4,772 | 292 | 1,533 |
| **through the service, one call for all frames** | **9,266 / 9,168** | 7,345 / 7,418 | 598 | 2,445 |
| through the service, one call per frame returning picture + audio (71 KB per call on Game Boy) | 2,794 / 2,407 calls/s | 2,959 / 2,342 | 426 | 1,048 (218 KB per call) |
| through the service, one "turn" (press 8 frames, wait 30, screenshot, read the whole system-RAM region: 8 KiB Game Boy, 64 KiB Genesis) | 4.8 ms (209 /s) | 5.7-6.0 ms | 61.5 ms | 17.1 ms |

Read: the core is the cost, the process boundary is not. One bulk call through the service runs as
fast as the same core in-process. A round trip per frame with the full picture and sound is 0.36-0.42
ms, so even pimlo's per-frame pattern would run 40 times faster than the 60 fps it needs. The same
gambatte binary is about 20% slower in the spike's Python frontend than in stable-retro's C++ one
(7,400 vs 9,400 fps): that is the Python callbacks, about 30 µs per frame (inferred). The buildbot
gambatte build is faster than stable-retro's own, so the service ends up as fast as stable-retro.

### 3.2 Video and audio delivered to a client

`check.py`, 10 calls of 60 frames each with picture and sound returned:

| | Game Boy (gambatte) | Genesis (Genesis Plus GX) |
|---|---|---|
| Video frames delivered | 600 of 600, every call 160×144 RGB (69,120 bytes) | 600 of 600, every call 320×224 RGB (215,040 bytes) |
| Audio stereo frames delivered / expected (sample rate ÷ fps × 600) | 329,431 / 329,175 (ratio 1.0008) at 32,768 Hz | 441,568 / 441,568.6 (ratio 1.0000) at 44,100 Hz |
| Files | `frame_600.png` (Pokémon intro), `audio_600.wav` | `frame_600.png` (Airstriker title), `audio_600.wav` |

### 3.3 A reset that leaves the cartridge save RAM alone, with read-only access

`check.py` step 3. The check writes a pattern file (`(i × 7 + 3) mod 256`) as the battery file. The
service copies it into the core's save RAM once, at power-on, as any frontend loads a `.srm`; no API
call writes memory. (Two internal paths do write core memory: this power-on battery load, and the
crash-recovery restore in `restart`. The battery load is exactly the harness write that D3 says
needs an owner ruling; pimlo does not need it, because its crash recovery restores a snapshot.)
Then: run 600 frames, read the save RAM, reset, run 600 frames, read it again.

| | gambatte, Pokémon Red | Genesis Plus GX, Airstriker |
|---|---|---|
| Save RAM size | 32,768 bytes | 65,536 bytes |
| First 16 bytes before reset | `030a11181f262d343b424950575e656c` | same pattern |
| First 16 bytes after reset | `030a11181f262d343b424950575e656c` | same |
| SHA-1 before / after / pattern file | `e80f0674…` / `e80f0674…` / `e80f0674…` | `a1cca882…` ×3 |
| Bytes different | 0 | 0 |
| Screen 120 frames after reset = screen 120 frames after power-on | yes | yes |
| Work RAM 600 frames after reset = 600 frames after power-on | yes (`67b4920f…`) | no (cause not investigated; the screen at 120 frames matches) |

Limit: neither game wrote its save RAM in these 600 frames, so this shows that `retro_reset`
neither clears nor reloads the save RAM; it does not show a save the game itself wrote surviving.
That would need an in-game save first.

The MCP demo shows the same reset from the agent side: the title screen, `reset`, and 120 frames
later the copyright screen that a power-on shows (`03_after_reset.png`).

### 3.4 The parent survives a dead or hung emulator

`check.py` steps 5 and 6. Before each, the service takes a crash snapshot (`retro_serialize`).

| | Game Boy | Genesis |
|---|---|---|
| `kill -9` of the worker: next call raises | `EmulatorDied`, "run: worker N exited (-9)" | same |
| … detected after | 1.4-1.6 ms | 1.7-1.9 ms |
| Worker hung (SIGSTOP): next call raises | `EmulatorHung`, "run: no reply in 2.0 s; worker N killed" | same |
| … detected after | 2.005-2.008 s (the timeout is 2 s) | 2.006-2.007 s |
| Old worker gone after the kill | yes | yes |
| Restart (new process, load game, restore snapshot) | 66-83 ms after the kill, 80-83 ms after the hang | 67-74 ms, 80-89 ms |
| Work RAM after restart = work RAM at the snapshot | yes, both times | yes, both times |

Ranges over two runs per console: before and after the review fixes (the `final` and `settled`
output folders).

SIGSTOP stands in for a core spinning in C: from the parent's side both are "no reply", and a
stopped process is killed by SIGKILL just the same. Inferred, not run: pimlo's own bot, admin and
stream would keep running through both, losing only the frames since the last snapshot (rule 5
allows snapshots for crash recovery).

Limits found in review (spike code, not fixed): the parent's *send* has no deadline, only its wait
for a reply. A request larger than the socket buffer (a restore blob, a battery file) sent to an
already-hung worker blocked for more than 8 s until the worker was killed from outside. After a
restart the worker's frame counter starts again at 0. The battery file is written only on
`unload_game`, so `stop()` or a crash loses an in-game save made since the last load. A load whose
battery file has the wrong size fails after the core already loaded the game.

### 3.5 MCP server, exercised by a real client

`mcp_demo.py` starts `mcp_server.py` over stdio with the official SDK (`mcp==1.30.0`), lists the
tools and calls each one. The tool list, as the client received it:

| Tool | Arguments | What it does |
|---|---|---|
| `list_games` | — | ROM file names in the server's ROM folder (names only, no paths) |
| `load_game` | `name` | Load one of those; unloads the current game first. Returns core, fps, screen size, buttons (with the core's labels) and readable memory regions. The battery file is always `<name>.srm`; the agent cannot choose it. |
| `unload_game` | — | Write the battery save, unload. |
| `press` | `buttons`, `frames` (1-600, default 8), `wait_frames` (0-600, default 30) | Hold the buttons for `frames`, then run `wait_frames` released. Returns the frame number. |
| `screenshot` | `scale` (1-4) | The screen as PNG, integer-scaled. |
| `audio_chunk` | `max_seconds` | The sound since the last call, as WAV (base64). |
| `read_memory` | `region` (`system_ram`, `save_ram`, `video_ram`), `offset`, `length` (≤ 4096) | Bytes as hex. Read only. |
| `reset` | — | The console's reset button; the battery save stays. Refused unless the server was started with `--allow-reset` (the demo passes it). |
| `status` | — | Frame number, worker pid, loaded game. |

One round trip, from `mcp_demo.json` (the client's request, the server's reply, 76 ms):

```text
→ tools/call load_game {"name": "pokemon_red.gb"}
← loaded pokemon_red.gb: Gambatte v0.5.0-netlink 77f2567
  fps: 59.72750056960583 (frames per second; one frame is 1/fps seconds of game time)
  screen: 160x144 pixels
  buttons for press(): LEFT (D-Pad Left), UP (D-Pad Up), DOWN (D-Pad Down), RIGHT (D-Pad Right),
    B (B), A (A), SELECT (Select), START (Start)
  readable memory regions for read_memory(): system_ram (8192 bytes), save_ram (32768 bytes)
```

The rest of the session: `press` [] 1+600 → "frame 601" (66 ms); `screenshot` → the intro
(`01_intro.png`, 8 ms); `press` START, `press` A → "frame 857"; `screenshot` → the title screen;
`read_memory` system_ram 0+32 → hex (2 ms); `audio_chunk` 2 s → 65,536 stereo frames at 32,768 Hz;
`reset`; `press` [] 1+120; `screenshot` → the copyright screen; `unload_game` → the 32,768-byte
`.srm` written. `load_game "../etc/passwd"` comes back as a tool error, and no tool name contains
write, poke, state, restore, rewind or save.

Two things the demo turned up:
- **A core can print to stdout**, which is the MCP stdio channel (gambatte prints "[Gambatte] Rumble
  environment not supported."), and the client failed to parse the stream. The server now moves the
  process's fd 1 to stderr before starting the worker and keeps a duplicate for the protocol.
- **Input descriptors include frontend features.** gambatte lists "Turbo B" and "Turbo A" on the X
  and Y ids. A turbo button is the harness pressing repeatedly, which the owner's ruling ("the
  harness never issues inputs") rules out. The first demo run offered them to the agent; the server
  now drops any descriptor whose label starts with "Turbo" and refuses those names in `press`. Genesis Plus GX labels its
  buttons by the console's names (A, B, C, X, Y, Z, Mode on the libretro ids Y, B, A, L, X, R,
  SELECT), so pimlo's button names should come from the descriptions, not the libretro ids.

Not exercised: the MCP server's crash path (`_guard` restarts the worker and returns an error to
the agent). The service-level crash and hang tests in 3.4 cover the same `restart`. Review found
that a restart after `unload_game` restored a snapshot into a core with no game and segfaulted the
worker, leaving every later call failing; `unload_game` now drops the snapshot (checked: unload,
load, restart, 60 frames run). Also fixed after review: unread sound is capped at 8 MiB (it grew
about 131 KB a second while nobody called `audio_chunk`), and `screenshot` before the first frame
is refused instead of returning an empty PNG.

**How the MCP surface keeps agents from rewinding (rule 5).** Save states exist only inside the
server, as crash recovery taken every 600 frames; no tool saves, loads, lists or names one. The
battery file is chosen by the server, not the agent, so an agent cannot swap saves. Memory is read
only. The one way back in time is the game's own: an in-game save followed by `reset`, which a
player on real hardware can also do. Because the owner decided "no reset for now" (D3), the server
refuses `reset` unless started with `--allow-reset`; if D3 is reopened, rate-limit it and show every
reset on stream, as D3 proposed. Persisting the battery file across `unload_game` / `load_game` is
the harness writing save RAM at power-on; D3 says that needs an owner ruling, so a version used for
pimlo's own play should run without a battery file until the owner rules.

### 3.6 Same core, same inputs: does the service match stable-retro?

`parity.py`. `record` runs pimlo's own `RetroEmulator` (stable-retro) from power-on through a fixed
script: 600 frames idle, START, 120 idle, A, 120 idle, A, 240 idle. It hashes all 8 KiB of work RAM
(0xC000-0xDFFF) and the screen at 7 checkpoints, and saves a stable-retro crash snapshot at frame
864. `replay` runs the same script through the service and compares.

| | service with stable-retro's gambatte binary | service with the buildbot gambatte |
|---|---|---|
| Work RAM equal at all 7 checkpoints (600 … 1104 frames) | **yes, 7 of 7** | **yes, 7 of 7** |
| Screen pixels equal | no: same picture, different colour expansion (see below) | no, same cause; the two cores' screens are identical to each other |
| stable-retro's snapshot (59,446 bytes) restores | **yes**; work RAM then equals the snapshot's, and 240 frames later equals stable-retro's frame 1104 | **no**: `retro_unserialize` refuses it (this build's states are 59,650 bytes) |

Three things this pinned down:
- **stable-retro runs 3 frames before pimlo's first step** (one in `RetroEnv.__init__`, one in
  `env.reset()`, one more inside; measured: the service's frame 603 equals stable-retro's 600). The
  replay starts with a 3-frame offset; with `--offset 0` the work RAM differs at all 7 checkpoints.
- **The colours differ.** The same white is (248, 252, 248) from stable-retro and (255, 251, 255)
  from the spike (measured from the two PNGs at frame 1104); every pixel differs by at most 7 per
  channel. The cause is not isolated: the pixel format each frontend asks the core for, or how each
  widens it to 8 bits. pimlo hashes exact pixels (the "screen changed" signal, action memory), so a
  production service must reproduce stable-retro's values exactly, or a run switched to it sees
  every screen as new.
- **The spike's first `read_address` was wrong** for an 8 KiB read: it treated the banked 32 KiB
  cartridge-RAM descriptor (0xA000, with a select mask) as linear, which overlaps work RAM, and
  returned its bytes instead. Fixed: linear descriptors win and a read may span two of them; a
  banked descriptor is read only within its first window. `check.py` now also compares an 8 KiB
  `read_address(0xC000)` with the work-RAM region (equal).

## 4. Recommendation

**Build the service: option E, a Python worker using `ctypes`, with pimlo calling it directly and an
MCP server as a second, thin client. Keep stable-retro as the default until parity and a 24-hour run
pass.**

Why E over the others:
- It fixes the four real costs (#10 and crash isolation, the source build, one emulator per process,
  core options) where B and C fix one or two, and it is the only option that gives the owner the MCP
  play the owner asked for without breaking rules 1 and 5 (option I).
- Python is enough: the core does the work, and the Python callbacks cost about 30 µs a frame at a
  need of 60 frames a second. No second language or build in the repo (F); no C++ fork to carry (C).
- It is small: the spike's frontend, worker and service are 666 lines, and the parts most likely to
  bite (environment callbacks, pixel formats, memory maps, crash handling) have now been met once.
- libretro.py (D) may replace our `libretro.py`; evaluate it for an hour before writing ours.

If the owner wants only issue #10 gone, option 0 (an external watchdog on the frame bus sequence)
does it in hours and nothing else changes. If the owner wants no MCP and no new consoles, option 0 is the
right answer and the rest of this section can wait.

### 4.1 API (frozen names)

pimlo-facing, `src/pimlo/libretro/service.py` (from the spike):

```python
class EmulatorDied(RuntimeError): ...        # the worker exited or the pipe broke
class EmulatorHung(EmulatorDied): ...        # no reply in time; the worker was killed

class EmulatorService:
    def __init__(self, core_path: str, options: dict[str, str] | None = None, timeout_s: float = 5.0,
                 system_dir: str | None = None)
    pid: int | None
    def start(self) -> None
    def stop(self) -> None
    def restart(self, resume: bool = True) -> float            # seconds; restores the last snapshot
    def load_game(self, rom_path: str, save_ram_path: str | None = None) -> dict
    def unload_game(self) -> None                              # writes the battery file atomically
    def run(self, frames: int, buttons: list[str] = (), video: bool = False, audio: bool = False,
            memory: tuple[tuple[int, int], ...] = ()) -> dict  # new: memory ranges returned with the frame
    def screenshot(self) -> dict                               # {"width", "height", "rgb"}
    def audio(self) -> bytes                                   # int16 stereo since the last take
    def read_memory(self, region: str, offset: int, length: int) -> bytes
    def read_address(self, address: int, length: int) -> bytes
    def reset(self) -> None                                    # unused by pimlo while D3 stands
    def snapshot(self) -> bytes                                # crash recovery only
    def restore(self, blob: bytes) -> None                     # new: pimlo's resume at startup
    def status(self) -> dict
```

Adapter, `src/pimlo/emulator_service.py`: `class ServiceEmulator`, the same duck type as
`RetroEmulator` (`buttons`, `fps`, `audio_rate`, `platform`, `step(pressed)`, `frame()`, `audio()`,
`read_memory(address, length)`, `snapshot()`, `restore(blob)`, `close()`). `step` makes one `run(1,
…, video=True, audio=True, memory=platform.regions)` round trip and caches the result, so
`GameLoop`'s per-frame `frame()`, `audio()` and memory snapshot cost no extra round trips. The
service API keeps libretro's joypad names (`B`, `Y`, `SELECT`, …, as the spike does); the adapter
maps the console's own labels from the core's descriptors (`A`, `B`, `C`, `MODE` on a Genesis) to
them, so `Platform.buttons` and everything the model sees use the console's labels.

What the spike lacks and the build must add (from review): a deadline on every send as well as every
reply; the frame counter carried across a restart; the battery file written on `stop` and
periodically, not only on unload (if the owner ever allows battery files); a failed load that
unloads the core; and the two marked "new" above.

MCP, `python -m pimlo.mcp_emulator`: tools `list_games`, `load_game`, `unload_game`, `press`,
`screenshot`, `audio_chunk`, `read_memory`, `status`, and `reset` only with `--allow-reset`.

### 4.2 How pimlo switches without touching game logic

- A run setting `emulator_service` (default off) chooses `ServiceEmulator` over `RetroEmulator` in
  `bot.py` where the emulator is built (`bot.py:803`). Unlike the other switches it is read once at
  start: a flip applies on the next restart. The admin says so.
- Everything above the emulator stays: `GameLoop`, `Platform`, presses, the stuck flag, game facts
  and the integrations (`rom.sha` matching, game ids, facts plug-ins). `Platform` is built from the
  core's descriptors (buttons named by their descriptions, turbo dropped), `av` (fps, size) and the
  same `MEMORY_MAPS` table.
- Which core runs which console is data, the same kind as today's `emulator.MEMORY_MAPS` (keyed by
  stable-retro system name): a table `CORES` (`GameBoy` → gambatte, `Genesis` → genesis_plus_gx, …)
  with the sha256 of each pinned build and per-core options (for example
  `genesis_plus_gx_addr_error`), the binaries in `<data_dir>/cores/`. Nothing in it reaches a
  model. Downloading is a separate, explicit step.
- **The first switch uses stable-retro's own core binaries** (they sit in the venv), not the
  buildbot's. Measured in 3.6: with the same binary the work RAM matches and stable-retro's crash
  snapshots restore, so a running game can move across without losing its place. Buildbot builds
  come later, for consoles stable-retro lacks, or for new runs, which start from power-on anyway.
- One new event, `emulator_restart` (reason `died|hung`, pid, restart_s, resumed_frame), logged
  only; the overlay need not read it.

### 4.3 Migration steps

1. Move the spike into `src/pimlo/libretro/` with tests. Tests use stable-retro's bundled gambatte
   and Genesis dylibs and the bundled free Airstriker ROM, so CI needs no download.
2. `ServiceEmulator`, the `CORES` table, button naming, and the `emulator_service` switch.
3. A parity test: same ROM, same core binary, same scripted presses, both backends → identical work
   RAM **and identical screen pixels** at every checkpoint (3.6 is its first run: RAM passes,
   pixels do not yet).
4. A 24-hour run on apple with the switch on; compare turns per hour, stuck trips and restarts with
   the previous day.
5. Flip the default; later, drop the stable-retro source build from `pyproject.toml` once nothing
   imports it (the integrations' data folders stay).
6. The MCP entry point, last; it adds nothing pimlo's own bot needs.

Effort (inferred, agent time): steps 1-2 about three days (including the hardening list in 4.1),
step 3 half a day (including matching stable-retro's pixel values), step 4 half a day plus the 24
hours, step 6 half a day plus its own crash and restart tests: **about four and a half working days,
±50%**.

### 4.4 Risks

- **Crash snapshots do not carry over between core builds.** stable-retro's own gambatte restores
  a stable-retro snapshot (59,446 bytes); the buildbot gambatte refuses it (its states are 59,650
  bytes). A run switched to the service resumes only if the service loads the same core binary
  stable-retro used (hence 4.2's first switch); otherwise it starts from power-on.
- **Exact pixels must match stable-retro's** (3.6), or a switched run's screen memory and action
  memory see every screen as new.
- **Cores that need a GPU context** (N64, hardware PS1 renderers) do not run in this frontend.
  Software cores do. Adding a GL context is its own project.
- **Banked memory.** libretro memory maps describe banking with select/disconnect masks; the spike
  decodes only the simple case. pimlo reads work RAM and high RAM today, which are linear.
- **Core quirks surface as ours.** Defaults (Genesis address errors), stdout chatter, unusual audio
  rates (sameboy at 2 MHz) were all met in one afternoon; more will come with each new core.
- **A second process to supervise.** The parent must never block without a deadline, on a send as
  well as a reply (review showed a large send to a hung worker blocking for 8 s or more); the
  pattern (deadline, kill by PID, restart, resume) is the rule.
- **Battery files need an owner ruling** (D3) before pimlo's own play uses them; until then the
  service runs pimlo without one, and crash recovery is by snapshot, as today.
- **Licences** as above: unchanged from today while pimlo is private.

## Discovered issues

- AGENTS.md's gotcha "`env.reset()` wipes the save" is not what happens with pimlo's `State.NONE`
  env: measured, `env.reset()` neither restarts the console nor touches the save bank (row 4). The
  framework-mode spec's D3 repeats it. Not changed here (outside this stream's files).
- stable-retro's macOS installation page says gambatte is not supported on Apple Silicon; the pinned
  source build builds and runs it.

## Commands

From the repo root on hyperion; `CORES` is where the buildbot cores were unzipped (one new directory
each, see the spike README), `OUT` a temp directory, `ROM=~/.local/share/pimlo/roms/pokemon_red.gb`,
`GEN=.venv/lib/python3.12/site-packages/stable_retro/data/stable/Airstriker-Genesis-v0/rom.md`,
and `P=docs/measurements/emulator_service_spike`. The stable-retro commands need the repo's own
environment (`uv sync`, which builds stable-retro from source). `export PYTHONDONTWRITEBYTECODE=1`
keeps `__pycache__` out of the spike folder.

```sh
# 3.2-3.4: delivery, reset, crash and hang (Game Boy, then Genesis)
uv run --isolated --no-project --with numpy python -I $P/check.py --core $CORES/gambatte/gambatte_libretro.dylib --rom $ROM --out $OUT/check_gambatte
uv run --isolated --no-project --with numpy python -I $P/check.py --core $CORES/genesis_plus_gx/genesis_plus_gx_libretro.dylib --rom $GEN --out $OUT/check_genesis --option genesis_plus_gx_addr_error=disabled
# 3.1: speed, twice, interleaved
for i in 1 2; do
  uv run python $P/bench_stable_retro.py --rom $ROM --out $OUT/stable_retro_$i
  uv run --isolated --no-project --with numpy python -I $P/bench.py --core $CORES/gambatte/gambatte_libretro.dylib --rom $ROM --out $OUT/bench_gambatte_$i
  uv run --isolated --no-project --with numpy python -I $P/bench.py --core .venv/lib/python3.12/site-packages/stable_retro/cores/gambatte_libretro.dylib --rom $ROM --out $OUT/bench_srb_$i
done
uv run --isolated --no-project --with numpy python -I $P/bench.py --core $CORES/sameboy/sameboy_libretro.dylib --rom $ROM --out $OUT/bench_sameboy
uv run --isolated --no-project --with numpy python -I $P/bench.py --core $CORES/genesis_plus_gx/genesis_plus_gx_libretro.dylib --rom $GEN --out $OUT/bench_genesis --option genesis_plus_gx_addr_error=disabled
# 3.5: MCP
uv run --isolated --no-project --with numpy --with mcp==1.30.0 python -I $P/mcp_demo.py --core $CORES/gambatte/gambatte_libretro.dylib --rom $ROM --out $OUT/mcp
# 3.6: parity (record with stable-retro, replay through the service)
uv run python $P/parity.py record --rom $ROM --out $OUT/parity
uv run --isolated --no-project --with numpy python -I $P/parity.py replay --core .venv/lib/python3.12/site-packages/stable_retro/cores/gambatte_libretro.dylib --rom $ROM --out $OUT/parity
mkdir -p $OUT/parity_buildbot && cp $OUT/parity/record.json $OUT/parity/stable_retro_state.bin $OUT/parity_buildbot/
uv run --isolated --no-project --with numpy python -I $P/parity.py replay --core $CORES/gambatte/gambatte_libretro.dylib --rom $ROM --out $OUT/parity_buildbot
# Row 2: cores in the PyPI wheel (download into an empty directory; listing only)
curl -sSfLo $OUT/w.whl https://files.pythonhosted.org/packages/68/fa/281c7370d176f98979fb7ab0739c8eb88fb1a0086237983f13d741f880af/stable_retro-1.0.1-cp312-cp312-macosx_11_0_arm64.whl && unzip -l $OUT/w.whl | grep 'cores/.*dylib'
# 3.6: the 3-frame offset matters (all 7 checkpoints differ without it)
mkdir -p $OUT/parity_offset0 && cp $OUT/parity/record.json $OUT/parity/stable_retro_state.bin $OUT/parity_offset0/
uv run --isolated --no-project --with numpy python -I $P/parity.py replay --core .venv/lib/python3.12/site-packages/stable_retro/cores/gambatte_libretro.dylib --rom $ROM --out $OUT/parity_offset0 --offset 0
# Row 5: a second stable-retro emulator while the first is open is refused; after close() it works
uv run python -c "
from pathlib import Path; import tempfile
from pimlo.emulator import RetroEmulator
from pimlo.games.pokemon_red import INTEGRATION_DIR
t = Path(tempfile.mkdtemp()); rom = Path('$ROM').expanduser()
a = RetroEmulator('PokemonRed-GameBoy', INTEGRATION_DIR, rom, t / 'a')
try: RetroEmulator('PokemonRed-GameBoy', INTEGRATION_DIR, rom, t / 'b')
except RuntimeError as e: print('while open:', e)
a.close(); RetroEmulator('PokemonRed-GameBoy', INTEGRATION_DIR, rom, t / 'c'); print('after close: ok')"
# Row 6: stable-retro's own Genesis Plus GX build shows Airstriker's title screen at frame 600
uv run python -c "
import stable_retro, numpy as np; from PIL import Image
env = stable_retro.make('Airstriker-Genesis-v0', state=stable_retro.State.NONE, render_mode=None); env.reset()
for _ in range(600): env.em.step()
Image.fromarray(np.asarray(env.em.get_screen())).save('$OUT/sr_airstriker_600.png')"
```

Each script prints its JSON and writes it, with PNG and WAV files, under its `--out` directory.
