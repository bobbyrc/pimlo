# pimlo Plan 2b — The live learning loop (headless)

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** A bot that plays Pokémon Red from power-on, unattended and in real time, learning only
through its own notebook: the 9B looks at the screen and its notebook and presses buttons, the 27B
is called when it is stuck, Laya acts when the notebook holds a fast question, and the bot survives
restarts. Headless (no stream yet — that is Plan 3).

**Architecture:** One **game thread** owns the emulator and runs at the Game Boy's frame rate,
taking button presses from a queue and publishing an immutable observation (frame + memory) every
frame. A **slow-brain worker** turns observations + notebook into one Bonsai call at a time and
returns presses and notebook edits. A **fast loop** asks Laya when the notebook has a fast question.
A **stuck flag** forces fresh looks and escalation. The **bot** wires them, writes crash snapshots
(game state + notebook) and an event log for Plan 3's overlay.

**Tech Stack:** Python 3.12 threads (`threading`, `queue`, `concurrent.futures`), stable-retro,
laya-coreml, Bonsai 2 9B/27B via LM Studio, pytest.

**Spec:** `docs/superpowers/specs/2026-11-08-pimlo-emulator-bot-design.md` (rev 2 + owner decisions:
screen-first, 9B default / 27B when stuck, thinking off, stuck flag, text routines, grid + change
signal, stream the struggle). Evidence: `docs/measurements/2026-11-plan-2a*.md`,
`reports/LLM agents playing Pokémon.md`.

## Global Constraints

- Python `==3.12.*`. Product modules must pass `tests/test_no_game_knowledge.py` (no `pimlo.games` / `pimlo.experiments` imports, no `.ram(` / `.ram_names(`).
- **Only the game thread touches the emulator.** Everything else reads published observations or sends requests.
- Game Boy frame rate: **59.7275 fps**. Real-time mode paces to it; `realtime=False` runs as fast as possible (tests, dry runs).
- Presses: `Press(buttons, hold 1–60, wait 0–120)`; at most **12 presses** per slow-brain answer.
- Slow brain: model `Settings.slow_model` = `ternary-bonsai-2-9b`, escalation `Settings.escalation_model` = `ternary-bonsai-2-27b`, always `reasoning="off"`, per-call timeout `Settings.planner_timeout_s` (default stays 180 s).
- Raw memory reads requested by the model: at most **2048 bytes** per look, served from the published memory; addresses outside `REGIONS["GameBoy"]` are reported as unmapped, never raised.
- New game from power-on (`State.NONE`). Save states only for crash recovery (resume after a restart) and tests — **never** to undo.
- Prompts contain only owner rules and generic method text (exact copy below). No game words.
- Run data (notebook, snapshots, events) under `<data_dir>/run/`; tests use `tmp_path`.
- Secrets never printed, logged or committed.

## Review Focus

1. **Bonsai unreachable, slow or returning junk for a long stretch** → the game thread keeps running at frame rate, idle when the queue is empty; looks are retried with backoff; the event log records each failure. (Task 4 `test_failed_call_returns_empty_decision`, Task 6 `test_game_keeps_running_while_planner_hangs`)
2. **A model answer with invalid presses, unknown routine names, bad notebook ops or oversized reads** → each bad item is dropped and reported back in the next prompt; valid items still apply. (Task 4 `test_parse_drops_invalid_items_and_reports_them`)
3. **The process is killed mid-write** → notebook and snapshot files are written atomically (write temp, `os.replace`); on restart the bot resumes from the newest complete snapshot and its notebook. (Task 2 `test_save_is_atomic`, Task 6 `test_resume_from_snapshot`)
4. **The fast question goes bad** (template error, budget error, or no named value changes for 8 fast presses) → the fast question is cleared, a lesson is recorded, and a slow look is requested; no crash. (Task 5 `test_bad_question_cleared_and_handed_back`)
5. **The notebook grows past its cap** → lowest-vote, then oldest entries are dropped, and the drop is logged; the rendered notebook never exceeds the cap. (Task 2 `test_cap_drops_lowest_votes_first`)

---

### Task 1: Game thread

**Files:** Create `src/pimlo/runtime.py`; Test `tests/test_runtime.py`

**Interfaces:**
- Consumes: `RetroEmulator` (`step`, `frame`, `read_memory`, `snapshot`, `restore`, `buttons`), `Press`, `REGIONS`, `snapshot_memory`.
- Produces:
  - `FPS = 59.7275`
  - `Observation(frame_no: int, frame: np.ndarray, memory: dict[int, int], queued_frames: int)` frozen dataclass
  - `class GameLoop(emu, realtime: bool = True, publish_memory_every: int = 1)` with
    `start() -> None`, `stop() -> None` (joins), `submit(presses: list[Press], source: str) -> None` (validates against `emu.buttons`; appends to the queue), `clear_queue() -> None`, `latest() -> Observation`,
    `request_snapshot() -> concurrent.futures.Future[bytes]`, `request_restore(blob: bytes) -> Future[None]`,
    `pressed_log() -> list[tuple[int, str, Press]]` (frame_no, source, press; last 200); public attributes `emu` and `thread_ident: int | None` (set when the thread starts)
- Behaviour: each frame pops the next frame-level input (a press expands to `hold` frames with its buttons then `wait` frames with none); an empty queue steps with no buttons; snapshot/restore requests are served between frames; real-time mode sleeps to the next frame deadline and never sleeps negative (drift is not accumulated).

- [ ] **Step 1: Write the failing tests** (a `FakeEmu` in the test file records every `step(pressed)` and returns a frame whose first pixel is the step count):

```python
def test_presses_expand_to_hold_then_wait():
    g = GameLoop(FakeEmu(), realtime=False); g.start()
    g.submit([Press(frozenset({"A"}), 2, 1), Press(frozenset({"B"}), 1, 0)], "slow")
    wait_until(lambda: g.latest().frame_no >= 10); g.stop()
    assert g.emu.steps[:4] == [frozenset({"A"}), frozenset({"A"}), frozenset(), frozenset({"B"})]

def test_idle_when_queue_empty():
    g = GameLoop(FakeEmu(), realtime=False); g.start(); wait_until(lambda: g.latest().frame_no >= 5); g.stop()
    assert all(s == frozenset() for s in g.emu.steps)

def test_realtime_paces_to_fps():
    g = GameLoop(FakeEmu(), realtime=True); g.start(); time.sleep(1.0); g.stop()
    assert 54 <= g.latest().frame_no <= 66

def test_snapshot_served_between_frames():
    g = GameLoop(FakeEmu(), realtime=False); g.start()
    assert g.request_snapshot().result(timeout=2) == b"state"; g.stop()

def test_submit_rejects_unknown_button():
    g = GameLoop(FakeEmu(), realtime=False)
    with pytest.raises(ValueError): g.submit([Press(frozenset({"TURBO"}), 1, 0)], "slow")

def test_only_game_thread_touches_emulator():
    emu = FakeEmu(); g = GameLoop(emu, realtime=False); g.start()
    for _ in range(50): g.latest(); g.submit([Press(frozenset({"A"}), 1, 0)], "x")
    g.stop(); assert emu.threads == {g.thread_ident}

@pytest.mark.rom
def test_real_emulator_runs_and_publishes_memory(emu): ...  # 120 frames fast mode; memory has 0x2000+0x7F bytes
```

- [ ] **Step 2:** `uv run pytest tests/test_runtime.py -v` → FAIL.
- [ ] **Step 3: Implement** with one `threading.Thread`, a `collections.deque` of frame inputs guarded by a lock, a request queue for snapshot/restore served at the top of each frame, and `time.perf_counter` deadlines (`next += 1/FPS`; if behind by > 0.25 s, reset `next` to now).
- [ ] **Step 4:** `uv run pytest tests/test_runtime.py -v` and `-m rom` → PASS.
- [ ] **Step 5: Commit** — `feat: game thread with frame-paced press queue`

---

### Task 2: Notebook

**Files:** Create `src/pimlo/notebook.py`; Test `tests/test_notebook.py`

**Interfaces:**
- Produces:
  - `Entry(id: str, kind: str, text: str, evidence: str, votes: int, created: float, confirmed: float)` — `kind` ∈ `belief`, `lesson`, `place`
  - `class Notebook(cap_chars: int = 6000)` with attributes `entries: dict[str, Entry]`, `goal: str`, `routines: dict[str, list[Press]]`, `named: dict[str, int]` (name → address), `fast: FastQuestion | None`
  - `apply(ops: list[dict], now: float) -> list[str]` — returns error strings for rejected ops. Ops (field names exact): `{"op":"add","kind":…, "text":…, "evidence":…}` (new id `b1`, `l1`, `p1`…; votes start at **2**), `{"op":"vote","id":…, "delta": 1|-1}` (delta +1 also sets `confirmed=now`; entry deleted at **0**), `{"op":"forget","id":…}`, `{"op":"goal","text":…}`, `{"op":"routine","name":…, "presses":[…]}` (≤ 12 presses), `{"op":"name","name":…, "address":"0x…"}` (address must be inside `REGIONS["GameBoy"]`), `{"op":"fast","question":…, "options":{button: template}}` (validated with `fill` against the current `named` names), `{"op":"clear_fast"}`
  - `render() -> str` — goal, then entries grouped by kind with `id [votes] text (evidence)`, then routines, named values, fast question; never longer than `cap_chars`
  - `enforce_cap() -> list[str]` — drops lowest votes, then oldest, until `render()` fits; returns dropped ids
  - `save(path: Path)` atomic (temp file + `os.replace`); `Notebook.load(path) -> Notebook`

- [ ] **Step 1: Write the failing tests**

```python
def test_add_vote_delete():
    n = Notebook(); n.apply([{"op": "add", "kind": "belief", "text": "byte 0xC000 moves with RIGHT", "evidence": "look 3"}], 1.0)
    (bid,) = n.entries; assert n.entries[bid].votes == 2
    n.apply([{"op": "vote", "id": bid, "delta": -1}, {"op": "vote", "id": bid, "delta": -1}], 2.0)
    assert bid not in n.entries

def test_rejects_bad_ops_with_reasons():
    errs = Notebook().apply([{"op": "vote", "id": "nope", "delta": 1}, {"op": "name", "name": "x", "address": "0x0100"},
                             {"op": "fast", "question": "q", "options": {"UP": "{hp}"}}, {"op": "teleport"}], 1.0)
    assert len(errs) == 4

def test_cap_drops_lowest_votes_first():
    n = Notebook(cap_chars=300)
    for i in range(20): n.apply([{"op": "add", "kind": "lesson", "text": f"lesson {i} " * 3, "evidence": "e"}], float(i))
    n.apply([{"op": "vote", "id": "l20", "delta": 1}], 30.0)
    dropped = n.enforce_cap(); assert "l20" in n.entries and dropped and len(n.render()) <= 300

def test_save_is_atomic(tmp_path, monkeypatch):
    n = Notebook(); n.apply([{"op": "goal", "text": "explore"}], 1.0); p = tmp_path / "nb.json"; n.save(p)
    monkeypatch.setattr("os.replace", lambda *a: (_ for _ in ()).throw(OSError("killed")))
    n.apply([{"op": "goal", "text": "changed"}], 2.0)
    with pytest.raises(OSError): n.save(p)
    assert Notebook.load(p).goal == "explore"

def test_round_trip(tmp_path): ...  # entries, routines, named, fast question survive save/load
```

- [ ] **Step 2:** FAIL. **Step 3:** Implement (JSON; presses as `{"buttons": [...], "hold": n, "wait": n}`). **Step 4:** PASS. **Step 5: Commit** — `feat: notebook with votes, cap and atomic saves`

---

### Task 3: Stuck flag

**Files:** Create `src/pimlo/stuck.py`; Test `tests/test_stuck.py`

**Interfaces:**
- Produces `class StuckFlag(repeat_limit: int = 6, unchanged_limit: int = 20)` with
  `on_press(press: Press, screen_changed: bool, named_changed: bool) -> None`,
  `on_progress() -> None`, `tripped() -> bool` (and resets the trip), `escalate() -> bool`
  (True when it has tripped **twice in a row without `on_progress` in between**; resets after returning True),
  `signature(frame: np.ndarray) -> str` (sha1 of the frame bytes, for "new screen" checks by the bot).
- Trips when the same `Press` repeats `repeat_limit` times in a row, or `unchanged_limit` presses pass with neither screen nor named values changing.

- [ ] **Step 1: Failing tests** — repeat trip; unchanged trip; `on_progress` resets counters; `escalate` only after two trips without progress; `tripped()` is one-shot.
- [ ] **Step 2–4:** FAIL → implement → PASS. **Step 5: Commit** — `feat: stuck flag with escalation rule`

---

### Task 4: Slow brain

**Files:** Create `src/pimlo/slow_brain.py`; Modify `src/pimlo/config.py` (+ `tests/test_config.py`); Test `tests/test_slow_brain.py`

**Interfaces:**
- Consumes: `Notebook` (Task 2), `Observation` (Task 1), `NoiseFilter`, `diff_memory`, `format_changes`, `grid_png`, `PlannerClient`, `Press`.
- Produces:
  - Settings: replace `planner_model` with `slow_model: str = "ternary-bonsai-2-9b"` and `escalation_model: str = "ternary-bonsai-2-27b"` (env `PIMLO_SLOW_MODEL`, `PIMLO_ESCALATION_MODEL`); update every caller (`grep -rn planner_model src tests`).
  - `LookInput(obs: Observation, previous_memory: dict[int, int] | None, recent_memory: list[dict[int, int]], notebook: Notebook, actions: list[str], screen_changed: bool, stuck: bool, read_results: str, feedback: list[str])`
  - `build_prompt(inp: LookInput) -> tuple[str, bytes]` — user text and grid PNG
  - `SlowDecision(thought: str, presses: list[Press], ops: list[dict], reads: list[tuple[int, int]], problems: list[str], model: str, latency_s: float, prompt_tokens: int | None)`
  - `parse(data: dict, notebook: Notebook, valid_buttons) -> SlowDecision` — expands `{"routine": name}` items from `notebook.routines`; drops invalid presses/reads with a problem string; caps presses at 12 and reads at 2048 bytes total
  - `class SlowBrain(client: PlannerClient, settings)` with `look(inp: LookInput, escalate: bool) -> SlowDecision` (never raises: a `PlannerError` returns an empty decision whose `problems` holds the error)
  - `serve_reads(memory: dict[int, int], reads: list[tuple[int, int]]) -> str` — hex lines, `unmapped` for missing bytes

**Exact prompt copy — system:**
`You are playing an unknown video game on a handheld console. Nobody has told you anything about it; you learn only by playing and by keeping your own notebook. Rules: whenever the game asks for your name, use pimlo. Save your progress in the game regularly. Your mistakes stand; there are no do-overs. Keep your notebook truthful: write a belief only after you have tested it, vote it up when it holds again and down when it fails. To learn what a memory byte means, press one button, see which bytes changed, then press the opposite button and check they change back. Reply in JSON.`

**User text** (sections in this order, each omitted when empty): `Your notebook:\n<render()>` · `Your last actions:\n<actions, newest last, max 10>` · `Screen changed since your last look: yes|no` · `You seem stuck: try something different.` (only when `stuck`) · `Memory bytes that changed since your last look (old → new; bytes that change on their own are hidden):\n<format_changes(cap=80)>` · `Bytes you asked to read:\n<read_results>` · `Problems with your last answer:\n<feedback>` · `Choose up to 12 button presses (or run a saved routine), update your notebook, and optionally ask to read memory next time. The image is the current screen with a faint grid every 16 pixels.`

**Schema:** `{"type":"object","properties":{"thought":{"type":"string"},"presses":{"type":"array","maxItems":12,"items":{"type":"object","properties":{"buttons":{"type":"array","items":{"type":"string","enum":["UP","DOWN","LEFT","RIGHT","A","B","START","SELECT"]}},"hold":{"type":"integer"},"wait":{"type":"integer"},"routine":{"type":"string"}}}},"notebook":{"type":"array","items":{"type":"object"}},"read":{"type":"array","maxItems":4,"items":{"type":"object","properties":{"start":{"type":"string"},"length":{"type":"integer"}},"required":["start","length"]}}},"required":["thought","presses"]}`

- [ ] **Step 1: Failing tests** — `test_prompt_sections_and_no_game_words` (regex word check as in Plan 2a), `test_parse_drops_invalid_items_and_reports_them` (unknown button, hold 0, unknown routine, read of 4096 bytes → dropped with 4 problems; one valid press kept), `test_routine_expands`, `test_failed_call_returns_empty_decision` (fake client raising `PlannerError`), `test_escalate_uses_escalation_model` (fake client records `model`), `test_reasoning_always_off`, `test_serve_reads_unmapped`.
- [ ] **Step 2–4:** FAIL → implement → PASS (`uv run pytest`). **Step 5: Commit** — `feat: slow brain (9B default, 27B on escalation, thinking off)`

---

### Task 5: Fast loop

**Files:** Create `src/pimlo/fast_loop.py`; Test `tests/test_fast_loop.py`

**Interfaces:**
- Consumes: `Notebook.fast`, `Notebook.named`, `decide`, `TemplateError`, `LayaBudgetError`, `Press`.
- Produces `class FastLoop(decider, min_p: float = 0.6, no_change_limit: int = 8, hold: int = 16, wait: int = 4)` with
  `step(notebook: Notebook, memory: dict[int, int]) -> FastOutcome` where
  `FastOutcome(press: Press | None, probs: dict[str, float], handback: str | None, latency_ms: float)`.
  It reads the named values from `memory`, calls `decide`, and returns one `Press(frozenset({button}), hold, wait)` — or a hand-back reason: `"no fast question"`, `"low confidence"` (best P(yes) < `min_p`), `"no change"` (named values unchanged for `no_change_limit` consecutive fast presses), or `"bad question: <error>"` (also sets `notebook.fast = None` and adds a lesson entry via `apply`).

- [ ] **Step 1: Failing tests** with a fake decider: press chosen by highest P(yes); low confidence hand-back; no-change hand-back after 8; `test_bad_question_cleared_and_handed_back` (template referencing a name that was removed from `named` → cleared, lesson added).
- [ ] **Step 2–4:** FAIL → implement → PASS. **Step 5: Commit** — `feat: fast loop with hand-back rules`

---

### Task 6: Bot orchestrator, crash snapshots and event log

**Files:** Create `src/pimlo/bot.py`; Test `tests/test_bot.py`

**Interfaces:**
- Consumes: everything above; `RetroEmulator`, `load_settings`.
- Produces:
  - `class Bot(emu, slow_brain, fast_loop, run_dir: Path, realtime: bool = True, look_every_s: float = 30.0, snapshot_every_s: float = 300.0)` with `run(duration_s: float | None) -> None` and `stop()`
  - Run dir layout: `notebook.json`, `snapshot-<unix>.state` (keep newest 3), `events.jsonl` (one JSON object per event: `{"t", "kind", ...}` with kinds `look`, `look_failed`, `fast`, `handback`, `stuck`, `escalate`, `notebook_drop`, `snapshot`, `resume`)
  - CLI `uv run python -m pimlo.bot [--minutes N] [--fast] [--run-dir PATH]` — builds the emulator from settings with `State.NONE` (power-on, new game); if the run dir has a snapshot, restores the newest via `request_restore` and loads the notebook (`resume` event)
- Scheduling (one slow look in flight at most, run on a `ThreadPoolExecutor(1)`): start a look when (a) the press queue is empty and there is no fast question, (b) the stuck flag tripped, (c) `look_every_s` elapsed, or (d) the fast loop handed back. When a look returns: apply notebook ops (feed errors back next look), `enforce_cap` (log drops), serve reads for the next look, `submit` its presses as source `slow`, update the stuck flag. Escalate (27B) when `StuckFlag.escalate()`. Between looks, when the queue is empty and a fast question exists, call `FastLoop.step` and submit its press as source `fast`. A failed look backs off 5 s, 10 s, 20 s … up to 60 s. Progress for the stuck flag = a new screen signature or a named value change.

- [ ] **Step 1: Failing tests** with `FakeEmu`, a fake slow brain and a fake decider, `realtime=False`:
  `test_game_keeps_running_while_planner_hangs` (fake look blocks 2 s; frame count keeps rising), `test_look_presses_reach_emulator`, `test_fast_presses_between_looks`, `test_escalates_after_two_stuck_trips`, `test_snapshot_and_notebook_written_periodically`, `test_resume_from_snapshot` (run dir with a snapshot → `request_restore` called with its bytes, notebook loaded, `resume` event), `test_events_log_is_jsonl`.
- [ ] **Step 2–4:** FAIL → implement → PASS. Plus `@pytest.mark.rom test_bot_smoke_fast_mode` (real emulator, fake slow brain pressing START/A, 2 minutes of game time in fast mode, no exceptions).
- [ ] **Step 5: Commit** — `feat: bot orchestrator with crash snapshots and event log`

---

### Task 7: Dry run on hyperion

**Files:** Create `docs/measurements/2026-11-plan-2b.md`

- [ ] **Step 1:** `uv run python -m pimlo.bot --minutes 30 --run-dir <data_dir>/runs/dry-1` in real time with the real models (aspen up). Track the PID; stop it only by PID.
- [ ] **Step 2:** Kill it once at ~15 min (`kill <pid>`), restart the same command, confirm a `resume` event and that the notebook carried over.
- [ ] **Step 3: Write the doc** from `events.jsonl` and the observation-only labels (read after the run, never during): looks per minute and latency by model, fast-brain share of presses and hand-back reasons, stuck trips and escalations, notebook size over time and its final contents, frame pacing (frames per wall second, worst gap), distinct maps/tiles visited, crashes. **Done** if: 30 min with no crash, game thread within 2 % of 59.7275 fps, ≥ 1 look per minute, resume works, notebook non-empty. Progress in the game is reported, not required ("stream the struggle").
- [ ] **Step 4: Commit** — `docs: Plan 2b dry run`

---

## Order and parallelism

T1, T2, T3 in parallel (disjoint files). T4 after T2 (uses `Notebook`); T5 after T2 (fast question in the notebook) — T4 and T5 in parallel. T6 after T1–T5. T7 after T6. T4 is the only task touching `config.py`.

## Done when

- `uv run pytest` and `-m rom` pass; the 30-minute dry run meets Task 7's bar; the owner has the dry-run doc. Plan 3 (overlay + stream + supervisor on apple) is written next.

---

## Addendum (2026-11-09, owner directive before an unattended night)

The goal is game-agnostic real-time play. Fast-layer rule: screenshot → input in ~0.5 s → the fast
layer reads screenshots; otherwise add generic RAM monitoring for Laya. Task 8 measures it; Task 7's
dry run uses whichever fast layer Task 8 selects (default: Laya as planned).

### Task 8: Experiment 4 — fast vision decisions

**Files:** Create `src/pimlo/experiments/fast_vision.py`, `docs/measurements/2026-11-fast-vision.md`;
test `tests/experiments/test_fast_vision.py`. Ops on aspen: add Bonsai 2 **4B** and **2B** GGUF + Q8_0
mmproj to LM Studio exactly as the 9B was added (`deploy/aspen/README.md`), context 8192.

**Decision call (exact copy).** System: `You play an unknown video game. Reply with the single next button in JSON.`
User: `Last button: <B or none>. Screen changed after it: <yes|no|unknown>. Which button now?` +
the screenshot (plain, no grid, nearest-neighbour scale `--scale`, default 2).
Schema: `{"type":"object","properties":{"button":{"type":"string","enum":["UP","DOWN","LEFT","RIGHT","A","B","START","SELECT","NONE"]}},"required":["button"]}`.
`reasoning="off"`, `max_tokens=16`.

**Measure, per model (9B, 4B, 2B) and scale (1, 2):** 60 calls on varied frames from a recorded
session (latency p50/p95, prompt tokens, image size bytes, JSON validity); then a navigation run from
the integration start state: 300 decisions, one press each (`hold=16, wait=0`), scored by distinct
tiles and maps via the observation-only labels, against the seeded random baseline from Experiment 3
(same 300-press budget).

**Go (screen-based fast layer):** some model/scale has p50 ≤ 0.5 s **and** p95 ≤ 0.8 s **and** visits
more distinct tiles than random. Otherwise **no-go → RAM monitoring for Laya** (next plan). Record which
model/scale wins, and write a one-paragraph recommendation for the fast layer in Plan 3.

**Rules:** run after the Task 2/Task 4 Bonsai work so timings are clean; track PIDs and kill only by PID;
never leave an experiment process running; no game words in prompts (guard test as in Plan 2a).
