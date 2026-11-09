# pimlo Plan 3: MVP (stream, overlay, admin, supervisor on apple) Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** pimlo plays unattended on apple, streams to Twitch with the Cockpit overlay, and has a LAN admin page with live video, restart stream, model hot-swap, reset emulator, pause/resume and look-now.

**Architecture:** One service process on apple runs the game loop, the bot and the admin HTTP server.
It writes each new game frame into a small memory-mapped file (the frame bus), and the bot's
events into events.jsonl. A separate streamer process reads the frame bus and follows events.jsonl.
It composes 1920×1080 Cockpit frames and pipes them to ffmpeg, which pushes them to Twitch over RTMP.
The streamer can crash or be restarted without touching the bot. A watchdog shell loop restarts the
service; the LaunchDaemon install waits for the owner, because it needs sudo.

**Tech Stack:** Python 3.12, numpy, Pillow, stdlib `http.server`/`subprocess`/`mmap`, ffmpeg (Homebrew)
with `h264_videotoolbox`, stable-retro.

**Spec:** `docs/superpowers/specs/2026-11-08-pimlo-emulator-bot-design.md` (sections 7, 8, and "The
stream: Cockpit overlay"). Overlay mockup: `.superpowers/brainstorm/67325-1794178089/content/cockpit-v2.html`.

## Global Constraints

- Game-agnostic: no module outside `pimlo/games` or `pimlo/experiments` names a game. The guard test
  `tests/test_no_game_knowledge.py` must pass, and the overlay shows only what the bot itself
  knows or does (no ground-truth labels in v1 MVP).
- RAM is read-only. The bot never writes memory.
- Secrets: the Twitch key and Bonsai key are never logged, printed or written to a file. The RTMP URL
  (which contains the key) is never logged; log `rtmp://live.twitch.tv/app/<redacted>` instead.
- Tests and scripts write only under `tmp_path` or a run dir passed in, never `~/.local/share/pimlo`.
- Never `pkill`/`killall`; stop child processes by the PID you started.
- Player name rule, no rewinds, and save states only for crash recovery (unchanged from Plan 2b).
- Commits end with a blank line and `Co-Authored-By: Claude Opus 5.5 <noreply@anthropic.com>`.

## Review Focus

1. The streamer dies (ffmpeg crash, Twitch drop, BrokenPipe). The bot keeps playing, and the stream
   comes back within about 60 s.
2. A slow overlay render (Pillow text) must not stall the game. Rendering lives in the streamer process.
3. Admin commands arrive on HTTP threads. Only the bot's main thread may act on them.
4. events.jsonl rotates (Plan 2b: it is renamed to events.jsonl.1 at 50 MB). The event follower must
   re-open the file, not stop.
5. Reset emulator must keep the battery save (cartridge RAM), or the bot loses its in-game save.

## Rulings made unattended (owner asleep; logged in the ledger)

- R12: Plan 2b Task 7 (30-min dry run on hyperion) is superseded by Task 7 here, the live run on apple
  with a kill/resume. Cost if wrong: loop bugs surface on apple instead of hyperion.
- R13: The stream is 1920×1080 at **30 fps** with a **silent** audio track (`anullsrc`). Game audio
  is deferred. Cost: no game sound on stream until added.
- R14: The admin page is a functional page using the Cockpit colour tokens, built without a mockup
  round (the spec asked for mockups; the owner is asleep). Cost: a redesign later.
- R15: The supervisor is a watchdog shell loop started over SSH (`nohup`). A LaunchDaemon plist is
  committed, and the owner installs it with sudo in the morning. Cost: the bot does not survive an
  apple reboot until then.
- R16: The overlay omits LAN round-trip, energy per call and observation-only ground truth. Cost:
  fewer numbers on stream.
- R17: Model overrides set in the admin page persist in `run_dir/models.json` and are applied at
  service start. Cost: none significant.

---

## Frozen interfaces (every task uses these names exactly)

### Event schema (events.jsonl, one JSON object per line, always `t` (unix time) and `kind`)
Existing (Plan 2b): `start{resumed, fast}`, `resume{snapshot}`, `resume_fresh`, `restore_failed{file,error}`,
`notebook_load_failed{error}`, `snapshot{file,bytes}`, `snapshot_failed{error}`, `look_failed{error,retry_in_s}`,
`fast{buttons, probs, latency_ms}`, `handback{reason}`, `stuck`, `escalate`, `notebook_drop{ids}`, `fatal{error,...}`.
Changed or new in Task 1:
- `look_start{model, escalated}`, written when a look is submitted.
- `look{thought, presses, buttons, ops, model, latency_s, prompt_tokens, completion_tokens, problems, escalated, goal}`:
  `buttons` is a list of strings, one per press, `"+".join(sorted(press.buttons))` (e.g. `"A"`,
  `"B+UP"`). `goal` is `notebook.goal` after the ops were applied (str or null).
- `command{name, args}` for every admin command the bot applies.
- `reset`, after a console reset completes.
- `paused` / `resumed_play`.

### Frame bus (`src/pimlo/framebus.py`)
```python
class FrameBus:
    MAX_H, MAX_W = 480, 640
    def __init__(self, path: Path, create: bool) -> None: ...   # create=True: writer (creates/truncates)
    def write(self, frame: np.ndarray) -> None: ...             # uint8 HxWx3, H<=MAX_H, W<=MAX_W
    def read(self) -> tuple[int, np.ndarray | None]: ...         # (seq, copy of latest frame or None)
    def close(self) -> None: ...
```
File layout: a 16-byte header, `struct "<QII"` (seq, h, w), then `MAX_H*MAX_W*3` bytes. The file is
memory-mapped with `mmap`. Write protocol: seq += 1 (odd), copy pixels, update h/w, seq += 1 (even).
Read protocol: s1 = seq; if odd, retry; copy; s2 = seq; retry if s2 != s1. After 5 retries, return
the last good frame. seq == 0 means no frame yet, so return `(0, None)`.

### Overlay (`src/pimlo/overlay.py`)
```python
W, H = 1920, 1080
@dataclass
class OverlayState:
    slow_model: str | None = None; goal: str | None = None; thought: str = ""
    thinking_since: float | None = None   # t of the open look_start, None when idle
    last_latency_s: float | None = None; prompt_tokens: int | None = None; tok_per_s: float | None = None
    escalated: bool = False
    fast_question: str | None = None; fast_probs: dict[str, float] = field(default_factory=dict)
    fast_latency_ms: list[float] = field(default_factory=list)   # last 30, for the sparkline
    fast_calls_per_min: int = 0
    actions: list[str] = field(default_factory=list)              # last 12, e.g. "A (slow)", "UP (fast)"
    named: dict[str, int] = field(default_factory=dict)           # name -> address, from notebook.json
    lessons: list[str] = field(default_factory=list)              # last 3 lesson texts
    uptime_s: float = 0.0; decisions: int = 0; fast_share: float = 0.0
    notebook_entries: int = 0; stuck_recent: int = 0               # stuck events in last 10 min
    status: str = ""                                               # e.g. "paused", "resetting", "" normally

class EventFollower:
    def __init__(self, run_dir: Path) -> None: ...
    def poll(self, now: float) -> OverlayState: ...   # reads new lines of events.jsonl (re-opens on rotation/shrink),
                                                       # reloads notebook.json when its mtime changes, returns current state
def render_panels(state: OverlayState, now: float, look_png: bytes | None) -> np.ndarray: ...   # (H, W, 3) uint8, no game
def compose(panels: np.ndarray, frame: np.ndarray | None) -> np.ndarray: ...                    # paste scaled game into panels copy
GAME_BOX = (560, 24, 800, 720)   # x, y, w, h; the game is scaled by the largest integer that fits, centred in the box
```

### Bot control (Task 1, used by admin and service)
```python
class Bot:   # additions only
    def __init__(..., frame_sink: Callable[[np.ndarray], None] | None = None): ...
    def command(self, name: str, **args) -> None: ...   # thread-safe enqueue; applied at the top of the next _tick
    def status(self) -> dict: ...                        # thread-safe snapshot, keys below
# command names: "pause", "resume", "look_now", "reset", "set_models" (args: slow: str, escalation: str)
# status keys: frame_no, paused, look_in_flight, fails, slow_model, escalation_model, fast_enabled, started_t
class GameLoop:   # addition
    def request_reset(self) -> Future: ...   # console reset on the game thread (battery RAM kept)
class RetroEmulator:   # addition
    def reset(self) -> None: ...
class SlowDecision:   # addition
    completion_tokens: int | None
```
The bot also writes `run_dir/look.png` atomically (temp file + `os.replace`): the `grid_png` of the
frame each look was given, at look start.

### Admin (`src/pimlo/admin.py`)
```python
class Controller(Protocol):
    def command(self, name: str, **args) -> None: ...
    def status(self) -> dict: ...
    def latest_frame(self) -> np.ndarray | None: ...
    def restart_stream(self) -> None: ...
    def list_models(self) -> list[str]: ...
    run_dir: Path
def serve(controller: Controller, host: str, port: int) -> ThreadingHTTPServer: ...   # starts a daemon thread, returns server
```
Endpoints: `GET /` (the page), `GET /frame.png`, `GET /stream.jpg` (serves `run_dir/stream.jpg`,
404 if missing), `GET /look.png`, `GET /status` (JSON: `controller.status()` plus `stream_alive`
from status), `GET /notebook` (raw notebook.json), `GET /events?n=50` (last n lines as a JSON
list), `GET /models` (JSON list), `POST /command` (JSON body `{"name": ..., "args": {...}}`; names
as above, plus `"restart_stream"` which calls `controller.restart_stream()`; unknown name → 400).

### Streamer (`src/pimlo/streamer.py`)
```python
def ffmpeg_args(out: str, fps: int, encoder: str) -> list[str]: ...
def main(argv: list[str] | None = None) -> None: ...
# CLI: python -m pimlo.streamer --run-dir D --fps 30 [--out PATH_OR_URL | --twitch] [--encoder h264_videotoolbox|libx264] [--seconds N]
```

### Service (`src/pimlo/service.py`)
`python -m pimlo.service [--minutes N] [--fast] [--no-laya] [--no-stream] [--port 8787] [--run-dir D] [--encoder E]`

---

### Task 1: Bot control surface

**Files:** Modify `src/pimlo/bot.py`, `src/pimlo/runtime.py`, `src/pimlo/emulator.py`, `src/pimlo/slow_brain.py`.
Tests: `tests/test_bot.py`, `tests/test_runtime.py`, `tests/test_emulator.py`, `tests/test_slow_brain.py`.

- [ ] `RetroEmulator.reset()`: a console reset through stable-retro's emulator (`self._env.em.reset()` if it
  exists; check with `dir()` first). If stable-retro has no console reset that keeps cartridge RAM,
  STOP and report; do not invent one. Rom-marked test: step 600 frames, read cartridge RAM
  (`read_memory` over the mapped block covering 0xA000 if one is mapped, otherwise the largest block
  not starting at 0xC000; report which), call reset, and check that the bytes are unchanged and the
  next frames differ from the pre-reset frame.
- [ ] `GameLoop.request_reset() -> Future`, served on the game thread like snapshot/restore. After stop
  it raises `RuntimeError("game loop not running")`, the same as the others. Test with the existing fakes.
- [ ] `SlowDecision.completion_tokens` filled from the planner result (None on failure). Update every
  constructor call site.
- [ ] Bot: `frame_sink` is called with `obs.frame` whenever `frame_no` changes; an exception there is
  logged once as `frame_sink_failed` and the sink is disabled. Add `command()` (queue.SimpleQueue)
  and `status()`, both drained and applied at the top of `_tick`:
  - pause stops looks and fast steps, clears the queue and logs `paused`;
  - resume logs `resumed_play`;
  - look_now makes `_want_look` true on the next tick;
  - reset calls `loop.request_reset().result(timeout=30)`, clears the queue, and logs `reset`;
  - set_models replaces `slow_brain.settings` with `dataclasses.replace(settings, slow_model=..., escalation_model=...)`
    for whichever args are given, then writes `run_dir/models.json` atomically.
  Each applied command also logs `command{name,args}`. Add the `look_start` event, the
  `look.buttons/prompt_tokens/completion_tokens/goal` fields, and `look.png`. Tests cover each
  command with the existing fakes, the event fields, and look.png existing after a look.

### Task 2: Frame bus

**Files:** Create `src/pimlo/framebus.py`, `tests/test_framebus.py`.
- [ ] Implement the frozen interface. Tests:
  - round-trip of a 144×160×3 frame;
  - `read()` before any write returns `(0, None)`;
  - a frame bigger than MAX raises ValueError;
  - a second `FrameBus(path, create=False)` sees the writer's frames and seq increases;
  - a writer in a `multiprocessing` child process writing 200 frames, read concurrently by the
    parent, never yields a torn frame. Each frame is filled with a single value, so a torn read
    shows two values.

### Task 3: Overlay renderer

**Files:** Create `src/pimlo/overlay.py`, `tests/test_overlay.py`.
Layout (pixels, 1920×1080; colours from the mockup):
- background `#0e0f14`; panel fill `#171923`; border `#2a2d3a`, 1 px; panel radius 8;
  text `#d8dbe6`; dim text `#8a90a6`.
- Panel headings in caps, 18 px: slow `#c9a2ff`, fast `#5fd4c4`, memory `#ffd84d`, others `#8a90a6`.
- Font: `/System/Library/Fonts/Menlo.ttc` (fall back to `ImageFont.load_default(size)`). Body 20 px,
  goal 24 px bold-ish (render twice with a 1 px x offset), headings 18 px.
- Game box `GAME_BOX = (560, 24, 800, 720)`, nearest-neighbour integer scale, centred. When there is
  no frame, a `#9bbc0f` box with "waiting for game".
- Left column x 24..540:
  - Panel A, y 24..424: heading "PLANNER · {slow_model}" (add " · ESCALATED" when escalated); goal
    (wrapped, max 2 lines); thought (wrapped, max 8 lines, dim).
  - Panel B, y 444..744: heading "WHAT IT SAW". The look.png thumbnail scaled to 200 px wide at
    (40, 490). Rows on the right of it: "thinking" (live seconds since thinking_since, or the last
    latency), "speed" (tok/s), "prompt" (tokens).
- Right column x 1380..1896:
  - Panel C, y 24..424: heading "FAST LAYER"; fast_question wrapped (max 3 lines); one bar per option,
    sorted by probability: label 120 px, bar up to 280 px wide in `#5fd4c4`, value as ".81". When
    there is no question: dim "the planner is driving".
  - Panel D, y 444..744: heading "DECISION SPEED"; rows "last call" (ms), "calls / min"; a sparkline
    of fast_latency_ms (30 bars) in the bottom 60 px.
- Bottom row y 764..1056:
  - Panel E, x 24..800: heading "WHAT PIMLO HAS FIGURED OUT"; up to 5 named values ("name @ 0xC0F3"),
    then up to 3 lessons (dim, one line each, truncated with "…").
  - Panel F, x 820..1500: heading "ACTION LOG"; the last 12 actions on two wrapped lines, newest last.
  - Panel G, x 1520..1896: heading "RUN"; rows "uptime" (e.g. "14h 22m"), "decisions", "fast share"
    (percentage), "notebook" (entries), "stuck (10 min)". If status is non-empty, show it in large
    `#ffd84d` text at the top of the panel.
- [ ] `EventFollower`:
  - It starts at the beginning of the current events.jsonl.
  - On each poll it reads only new complete lines (keeping a partial last line for next time) and
    ignores bad JSON.
  - When the file's inode changes or its size shrinks, it re-opens from the start.
  - uptime comes from the latest `start` event's t.
  - decisions = count(fast events) + sum(len(look.buttons)); fast_share = fast / decisions.
  - fast_calls_per_min counts fast events in the last 60 s.
  - stuck_recent counts stuck events in the last 600 s.
  - status: "paused" after `paused` until `resumed_play`; "resetting" for 10 s after `command{name:"reset"}`.
  - actions record "BTN (slow)" per look button and "BTN (fast)" per fast event.
  - thinking_since is set on look_start and cleared on look or look_failed.
  - tok_per_s = completion_tokens / latency_s when both are present.
  - fast_question and the named values come from notebook.json (`fast.question`, `named`), and
    lessons come from its `entries` of kind "lesson". notebook_entries counts all entries.
  - Every field of OverlayState stays game-agnostic.
- [ ] Tests:
  - follower over a synthetic events.jsonl: each field is computed, rotation is handled (rename,
    then a new file), and a partial line is held;
  - render_panels returns a (1080, 1920, 3) uint8 array;
  - compose puts the game scaled ×5 inside GAME_BOX: check a pixel at the box centre equals the
    frame centre pixel;
  - render with an empty state does not raise;
  - write one example PNG to tmp_path (the controller will look at it; save one under
    `.superpowers/` only in the report step, not in tests).

### Task 4: Streamer

**Files:** Create `src/pimlo/streamer.py`, `tests/test_streamer.py`. Depends on Tasks 2 and 3.
- [ ] `ffmpeg_args(out, fps, encoder)` returns exactly:
  `["ffmpeg","-hide_banner","-loglevel","warning","-f","rawvideo","-pix_fmt","rgb24","-s","1920x1080","-r",str(fps),"-i","-",
  "-f","lavfi","-i","anullsrc=r=44100:cl=stereo","-c:v",encoder,"-b:v","4500k","-maxrate","4500k","-bufsize","9000k",
  "-g",str(fps*2),"-pix_fmt","yuv420p","-c:a","aac","-b:a","128k","-shortest","-f","flv",out]`.
  With `encoder == "libx264"`, add `"-preset","veryfast"` right after the encoder name.
- [ ] `main`:
  - Resolve the output: `--twitch` builds `rtmp://live.twitch.tv/app/{key}` from
    `load_settings().twitch_stream_key` (exit 2 with "no TWITCH_STREAM_KEY" if missing);
    otherwise use `--out`.
  - Open `FrameBus(run_dir/"frame.bin", create=False)`, waiting up to 30 s for the file to exist,
    and an `EventFollower(run_dir)`.
  - Each tick at `fps`:
    - poll the follower at most every 0.5 s, and re-render panels only when the state changed or
      once a second while thinking;
    - compose with the latest frame and write bytes to ffmpeg's stdin;
    - every 2 s, save the composed frame to `run_dir/stream.jpg` (JPEG quality 80, atomic via temp
      + os.replace).
  - Pace with `time.monotonic()`; never sleep a negative amount.
  - If ffmpeg's stdin write raises BrokenPipeError/OSError or ffmpeg exits: log
    `ffmpeg exited <code>`, wait (backoff 2, 4, 8 … max 60 s, reset after 5 minutes of healthy
    streaming), and start a new ffmpeg.
  - Log to `run_dir/streamer.log` (append, with timestamps) and never log the output URL when
    `--twitch` is set.
  - `--seconds N` stops after N seconds (for tests).
- [ ] Tests:
  - `ffmpeg_args` is exact for both encoders;
  - a 3-second run with `--out tmp/out.flv --encoder libx264`, fed by a FrameBus writer, produces a
    playable file: `ffprobe` shows 1920x1080 video plus an audio stream. Skip if ffmpeg is not on
    PATH;
  - stream.jpg is written;
  - if ffmpeg is killed mid-run (PID taken from a hook), the streamer restarts it and keeps writing
    (use `--out` to a file, and check streamer.log for a second start).
  Keep tests under 20 s.

### Task 5: Admin web

**Files:** Create `src/pimlo/admin.py`, `tests/test_admin.py`.
- [ ] Implement the `Controller` protocol and `serve()` with the stdlib `ThreadingHTTPServer`
  (daemon threads).
  - The page is one inline HTML string using the Cockpit colours.
  - Left: the live game `<img src=/frame.png>`, refreshed every 200 ms with a cache-buster, with
    `image-rendering: pixelated` at 480 px wide. Below it, the stream preview `/stream.jpg`,
    refreshed every 2 s, 480 px wide.
  - Right:
    - status (pretty JSON, polled every 1 s);
    - buttons: Pause, Resume, Look now, Restart stream, Reset emulator (with a `confirm()`
      dialog);
    - a models form: two `<select>`s filled from `/models` for slow and escalation, plus an Apply
      button that POSTs `set_models`;
    - the notebook (`<pre>`, refreshed every 5 s);
    - the last 50 events (`<pre>`, refreshed every 2 s).
  - LAN-only is the deployment's job (bind address); there is no login, as the spec says.
  - `/frame.png` encodes `controller.latest_frame()` with Pillow, and returns 503 when it is None.
- [ ] Tests start `serve()` on port 0 with a fake controller and use `urllib`. They check:
  - each GET's status and content type;
  - `POST /command` forwards name and args, and `restart_stream` calls the controller;
  - an unknown command gets 400, and a bad JSON body gets 400;
  - `/events?n=3` returns 3 lines;
  - `/stream.jpg` gives 404 when missing.

### Task 6: Service and deploy files

**Files:** Create `src/pimlo/service.py`, `tests/test_service.py`, `deploy/apple/run-forever.sh`,
`deploy/apple/com.bcraig.pimlo.plist`, `deploy/apple/README.md`. Depends on Tasks 1, 2, 4 and 5.
- [ ] `service.main`:
  - load settings and apply `run_dir/models.json` if present;
  - build the emulator (integration dir as in `bot.main`), GameLoop, SlowBrain, and FastLoop
    (unless `--no-laya`);
  - create `FrameBus(run_dir/"frame.bin", create=True)` and pass `frame_sink=bus.write`;
  - the `Controller` implementation:
    - `command`/`status` delegate to the bot;
    - `latest_frame` returns `loop.latest().frame`;
    - `list_models` GETs `{planner_url}/api/v0/models` with the bearer key and keeps entries whose
      `type == "vlm"`, falling back to `/v1/models` ids, and to `[]` on error;
    - `restart_stream` terminates the streamer child by PID (the monitor respawns it);
  - `admin.serve(controller, "0.0.0.0", port)`;
  - unless `--no-stream`, start the streamer child `[sys.executable, "-m", "pimlo.streamer",
    "--run-dir", D, "--fps", "30", "--twitch", "--encoder", E]`. A monitor thread respawns it when
    it exits, with backoff 2 … 60 s;
  - status gains `stream_alive` (child running) and `stream_restarts`;
  - `bot.run(minutes)`; in `finally`, terminate the child (by PID, wait 5 s, then kill) and shut
    down the server.
- [ ] `run-forever.sh`: `cd` to the repo, then loop `uv run python -m pimlo.service "$@" >>
  ~/.local/share/pimlo/service.log 2>&1; sleep 5`, logging each restart with a timestamp. It is
  meant to run under `nohup`. The plist runs it as a root LaunchDaemon with `UserName bcraig`,
  `KeepAlive` and `RunAtLoad`. The README explains how to start it now (`nohup …&`), how to install
  the plist (`sudo cp …; sudo launchctl bootstrap system …`) and how to stop it (kill the watchdog
  loop's PID, then the service).
- [ ] Tests: a fake-emulator service run for 2 game seconds with `--no-stream --no-laya` on port 0,
  using a fake planner (monkeypatch SlowBrain.look). Check that `/status` answers during the run,
  frame.bin gets frames, and the streamer monitor restarts a child that exits immediately (patch
  the child command to `[sys.executable, "-c", "pass"]`, then check `stream_restarts >= 1`).

### Task 7: Deploy to apple and go live (controller-run)

- [ ] Push the branch (own working branch). On apple: `git fetch`, check out the branch, `uv sync`,
  `brew install ffmpeg`. Check that the ROM and integration dir are present.
- [ ] Smoke on apple: `uv run python -m pimlo.streamer` to a file for 5 s with `h264_videotoolbox`
  (fall back to `libx264` if VideoToolbox fails from an SSH session; record which).
- [ ] Start `nohup deploy/apple/run-forever.sh --encoder <E> &`. Verify:
  - admin is reachable from hyperion (`curl http://apple.local:8787/status`);
  - streamer.log shows ffmpeg running, with no errors for 2 minutes;
  - stream.jpg looks right (the controller reads it);
  - events show looks.
  Then push a notification to the owner: "pimlo is live on Twitch".
- [ ] Kill/resume check: kill the service PID (not the watchdog). The watchdog restarts it, the bot
  logs `resume`, and the stream returns within 60 s.
- [ ] Watch 30 minutes: look failures, stuck events, memory on apple (Beszel), stream restarts.
  Record the results in `docs/measurements/2026-11-mvp-live.md`.
