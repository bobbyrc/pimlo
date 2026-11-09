# pimlo Plan 2a — Learning-loop building blocks and the two de-risking experiments

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Build the generic pieces the learning loop needs (memory watcher, button presses, fast-brain
questions) and use them to answer the two questions the research says decide everything else: can
Bonsai work out what unlabelled memory bytes mean from change diffs, and does Laya still choose well
on yes/no questions Bonsai writes itself?

**Architecture:** Three small product modules (`memory.py`, `buttons.py`, `fast_brain.py`) plus a
Laya batch call, all game-agnostic. A recorder replays a fixed button script from the integration's
start state and saves raw memory before and after each press. Two experiment runners
(`pimlo.experiments.ram_naming`, `pimlo.experiments.laya_authored`) call Bonsai and Laya and score
against the observation-only labels. Results and a go/no-go go in `docs/measurements/2026-11-plan-2a.md`;
Plan 2b (the full learning loop) is written from them.

**Tech Stack:** Python 3.12, stable-retro (source-built), laya-coreml, Bonsai 2 27B via LM Studio, pytest.

**Spec:** `docs/superpowers/specs/2026-11-08-pimlo-emulator-bot-design.md` (revision 2 + owner
decisions). Background: `reports/LLM agents playing Pokémon.md`, `docs/measurements/2026-11-plan-1.md`,
`docs/measurements/2026-11-laya-styles.md`.

## Roadmap

| Plan | Delivers |
|---|---|
| **2a** (this) | memory watcher, button presses, fast-brain questions, Laya yes/no batch; experiments 1 and 2 with go/no-go |
| 2b | notebook (verified, voted, capped, expiring), slow-brain loop, fast-brain loop, stuck flag, reviewer pass, crash snapshots incl. notebook; headless 24 h dry run — written from 2a's results |
| 3 | stream + supervisor |
| 4 | admin web UI |

## Global Constraints

- Python `==3.12.*`; Apple Silicon macOS. Run everything on hyperion; Bonsai at `Settings.planner_url` with `Settings.planner_model`.
- Game memory is read-only: use `RetroEmulator.read_memory`; never `set_value`, `set_variable`, `add_cheat`, `assign` (enforced by `tests/test_read_only.py`).
- **Nothing the bot sees may contain game knowledge.** Product modules (`memory.py`, `buttons.py`, `fast_brain.py`) must not import `pimlo.games.*` or mention any game. The labelled map (`pimlo.games.pokemon_red`) may be used only for scoring inside `pimlo/experiments/`.
- Prompts sent to Bonsai never name the game, its characters, places or mechanics. The experiment prompts below are exact copy.
- A button press is `(buttons, hold frames 1–60, wait frames 0–120)` (spec "My calls").
- Console memory regions are console facts, not game knowledge: Game Boy = work RAM `0xC000–0xDFFF` and high RAM `0xFF80–0xFFFE`.
- Save states may be loaded only in tests and experiment tooling, never by the bot.
- Tests write only to `tmp_path`; experiment outputs go to `<data_dir>/experiments/` except the committed measurements doc.
- Secrets never printed, logged or committed.

## Review Focus

1. **A Bonsai-authored template with an unknown slot or broken braces** → `TemplateError` naming the slot, never a crash or a silently blank state. (Task 3, `test_unknown_slot_rejected`, `test_unbalanced_braces_rejected`)
2. **Bonsai writes addresses in varied forms** (`0xD362`, `D362`, `$d362`, `55138`, an unknown masked token) → parsed to an int or counted as unparseable, never a crash. (Task 4, `test_parse_address_forms`)
3. **An idle window where a byte changes on every frame, or where nothing changes** → the first is filtered as noise, the second leaves everything eligible. (Task 1, `test_noise_filter_extremes`)
4. **A press whose `hold`/`wait` is out of range or names an unknown button** → `ValueError` before any frame is stepped. (Task 2, `test_press_validation`)
5. **A filled yes/no state that exceeds Laya's 96 tokens** → `LayaBudgetError` from `yes_no_batch`, which the experiment counts as a failed question, not a crash. (Task 3, `test_yes_no_batch_budget`; Task 5 scoring)

---

### Task 1: Memory watcher

**Files:**
- Create: `src/pimlo/memory.py`
- Test: `tests/test_memory.py`

**Interfaces:**
- Consumes: `RetroEmulator.read_memory(address: int, length: int) -> bytes` (exists).
- Produces:
  - `REGIONS: dict[str, list[tuple[int, int]]] = {"GameBoy": [(0xC000, 0x2000), (0xFF80, 0x7F)]}` (start, length)
  - `snapshot_memory(read: Callable[[int, int], bytes], regions: list[tuple[int, int]]) -> dict[int, int]` — address → byte value
  - `ByteChange(address: int, old: int, new: int)` frozen dataclass
  - `diff_memory(before: dict[int, int], after: dict[int, int]) -> list[ByteChange]` — sorted by address
  - `class NoiseFilter(threshold: float = 0.5)` with `observe(snapshots: list[dict[int, int]]) -> None` (consecutive idle snapshots) and `is_noise(address: int) -> bool` (fraction of consecutive pairs in which the byte changed > threshold)
  - `format_changes(changes: list[ByteChange], cap: int = 200, labels: dict[int, str] | None = None) -> str` — one line per change, sorted by address, `0xD362: 5 → 6`, or `<label>: 5 → 6` when `labels` maps the address; appends `… and N more` beyond `cap`

- [ ] **Step 1: Write the failing tests**

```python
def test_snapshot_reads_each_region():
    mem = {a: a & 0xFF for a in range(0xC000, 0xE000)} | {a: 7 for a in range(0xFF80, 0xFFFF)}
    read = lambda addr, n: bytes(mem[addr + i] for i in range(n))
    snap = snapshot_memory(read, REGIONS["GameBoy"])
    assert len(snap) == 0x2000 + 0x7F and snap[0xC001] == 1 and snap[0xFF80] == 7

def test_diff_lists_only_changes_sorted():
    assert diff_memory({1: 0, 2: 5, 3: 9}, {1: 0, 2: 6, 3: 8}) == [ByteChange(2, 5, 6), ByteChange(3, 9, 8)]

def test_noise_filter_extremes():
    idle = [{1: i % 256, 2: 4} for i in range(10)]          # byte 1 changes every frame, byte 2 never
    f = NoiseFilter(); f.observe(idle)
    assert f.is_noise(1) and not f.is_noise(2) and not f.is_noise(99)

def test_format_changes_cap_and_labels():
    ch = [ByteChange(0xD362, 5, 6), ByteChange(0xD361, 3, 4)]
    assert format_changes(ch).splitlines()[0] == "0xD361: 3 → 4"
    assert format_changes(ch, labels={0xD362: "m0417"}).splitlines()[1] == "m0417: 5 → 6"
    assert format_changes([ByteChange(a, 0, 1) for a in range(5)], cap=2).splitlines()[-1] == "… and 3 more"
```

- [ ] **Step 2:** `uv run pytest tests/test_memory.py -v` → FAIL (module missing).
- [ ] **Step 3: Implement `src/pimlo/memory.py`** with exactly the interfaces above; no imports from `pimlo.games`.
- [ ] **Step 4:** `uv run pytest tests/test_memory.py tests/test_read_only.py -v` → PASS.
- [ ] **Step 5: Commit** — `git commit -m "feat: generic memory watcher (snapshots, diffs, noise filter)"`

---

### Task 2: Button presses and the session recorder

**Files:**
- Create: `src/pimlo/buttons.py`, `src/pimlo/experiments/__init__.py`, `src/pimlo/experiments/record.py`
- Test: `tests/test_buttons.py`, `tests/experiments/test_record.py`

**Interfaces:**
- Consumes: `RetroEmulator` (`buttons`, `step`, `frame`, `read_memory`, `restore`), `snapshot_memory`, `REGIONS` (Task 1), `pimlo.games.pokemon_red.INTEGRATION_DIR` (recorder only).
- Produces:
  - `Press(buttons: frozenset[str], hold: int, wait: int)` frozen dataclass; `validate(valid_buttons: tuple[str, ...]) -> None` raises `ValueError` for unknown buttons, `hold` outside 1–60, `wait` outside 0–120
  - `apply_press(emu, press: Press) -> None` — validates, then `hold` frames with the buttons held, then `wait` frames with none
  - `RecordedStep(press: Press, before: dict[int, int], after: dict[int, int], screenshot_png: bytes)` dataclass
  - `Recording(idle: list[dict[int, int]], steps: list[RecordedStep])` dataclass with `save(path: Path)` / `Recording.load(path: Path)` (JSON; memory as hex strings per region, screenshots as base64)
  - `SCRIPT: list[Press]` — RIGHT, RIGHT, LEFT, LEFT, DOWN, DOWN, UP, UP, A, B, each `hold=16, wait=16`
  - `record_session(emu, script: list[Press], idle_frames: int = 60) -> Recording` — snapshots every idle frame first (no buttons), then before/after each press, with the screenshot after each press (3× nearest-neighbour PNG)
  - CLI: `uv run python -m pimlo.experiments.record --out <path>` restores the integration's `start.state` (gunzipped; experiment tooling only), records `SCRIPT`, saves to `<data_dir>/experiments/recording.json` by default

- [ ] **Step 1: Write the failing tests**

```python
def test_press_validation():
    ok = ("A", "B", "UP", "DOWN", "LEFT", "RIGHT", "START", "SELECT")
    for bad in [Press(frozenset({"TURBO"}), 4, 0), Press(frozenset({"A"}), 0, 0),
                Press(frozenset({"A"}), 61, 0), Press(frozenset({"A"}), 4, 121)]:
        with pytest.raises(ValueError): bad.validate(ok)
    Press(frozenset({"A", "B"}), 60, 120).validate(ok)

def test_apply_press_steps_hold_then_wait(fake_emu):        # fixture in this file: .buttons = the 8 GB buttons, step(pressed) appends to .steps
    apply_press(fake_emu, Press(frozenset({"A"}), 2, 3))
    assert fake_emu.steps == [frozenset({"A"})] * 2 + [frozenset()] * 3

def test_recording_round_trip(tmp_path):
    r = Recording(idle=[{0xC000: 1}], steps=[RecordedStep(Press(frozenset({"A"}), 1, 0), {0xC000: 1}, {0xC000: 2}, b"png")])
    r.save(tmp_path / "r.json")
    assert Recording.load(tmp_path / "r.json") == r

@pytest.mark.rom
def test_record_session_real_rom(emu_at_start):           # tests/experiments/conftest.py: RetroEmulator in tmp_path, gunzipped start.state restored; skips without ROM
    rec = record_session(emu_at_start, SCRIPT[:2], idle_frames=10)
    assert len(rec.idle) == 10 and len(rec.steps) == 2
    assert len(rec.steps[0].before) == 0x2000 + 0x7F and rec.steps[0].screenshot_png[:4] == b"\x89PNG"
```

- [ ] **Step 2:** `uv run pytest tests/test_buttons.py tests/experiments -v` → FAIL; `uv run pytest -m rom tests/experiments -v` → FAIL.
- [ ] **Step 3: Implement** `buttons.py` (no `pimlo.games` import) and `experiments/record.py`.
- [ ] **Step 4:** Both commands → PASS. Then run the CLI once and confirm the file exists and has 10 steps.
- [ ] **Step 5: Commit** — `git commit -m "feat: button presses and session recorder"`

---

### Task 3: Fast-brain questions and Laya yes/no batches

**Files:**
- Create: `src/pimlo/fast_brain.py`
- Modify: `src/pimlo/laya_client.py` (add `yes_no_batch`)
- Test: `tests/test_fast_brain.py`, `tests/test_laya_client.py` (new tests)

**Interfaces:**
- Consumes: `Decider`, `LayaBudgetError`, `_raise_if_cut` (existing `laya_client.py`).
- Produces:
  - `Decider.yes_no_batch(states: list[str], question: str) -> list[float]` — one `predict_batch` call with `{"q": {"type": "noul", "instructions": question}}`; returns P(yes) per state in order; raises `LayaBudgetError` if any result's `usage` shows a cut
  - `class TemplateError(ValueError)`
  - `fill(template: str, values: dict[str, int]) -> str` — slots are `{name}`, `{name+N}`, `{name-N}` (N a non-negative integer); anything else inside braces, an unknown name, or unbalanced braces → `TemplateError`
  - `FastQuestion(question: str, options: dict[str, str])` frozen dataclass — option key = button name, value = state template
  - `decide(fq: FastQuestion, values: dict[str, int], decider) -> tuple[str, dict[str, float]]` — fills every option, one `yes_no_batch`, returns the button with the highest P(yes) and all P(yes); ties → first in `fq.options` order

- [ ] **Step 1: Write the failing tests**

```python
def test_fill_slots_and_offsets():
    assert fill("x {x}→{x+1}, target {tx}", {"x": 5, "tx": 9}) == "x 5→6, target 9"
    assert fill("{y-2}", {"y": 3}) == "1"

def test_unknown_slot_rejected():
    with pytest.raises(TemplateError, match="hp"): fill("{hp}", {"x": 1})

def test_unbalanced_braces_rejected():
    for bad in ["{x", "x}", "{x*2}", "{ x }"]:
        with pytest.raises(TemplateError): fill(bad, {"x": 1})

def test_decide_picks_highest_yes():
    class Fake:
        def yes_no_batch(self, states, q): return [0.1 if "LEFT" in s else 0.9 for s in states]
    fq = FastQuestion("Closer?", {"LEFT": "LEFT x {x}", "RIGHT": "RIGHT x {x}"})
    assert decide(fq, {"x": 1}, Fake())[0] == "RIGHT"

@pytest.mark.laya
def test_yes_no_batch_live():
    d = Decider("aac6fef/laya-multilingual-coreml-ane")
    p = d.yes_no_batch(["Considering RIGHT. RIGHT moves toward the target.",
                        "Considering LEFT. LEFT moves away from the target."],
                       "Does the move considered get closer to the target?")
    assert len(p) == 2 and p[0] > p[1]

@pytest.mark.laya
def test_yes_no_batch_budget():
    d = Decider("aac6fef/laya-multilingual-coreml-ane")
    with pytest.raises(LayaBudgetError):
        d.yes_no_batch(["word " * 200], "Is this fine?")
```

- [ ] **Step 2:** `uv run pytest tests/test_fast_brain.py -v` → FAIL; `uv run pytest -m laya tests/test_fast_brain.py tests/test_laya_client.py -v` → FAIL.
- [ ] **Step 3: Implement** `fill` with a single regex for slots (`\{([a-z_][a-z0-9_]*)([+-]\d+)?\}`), rejecting any other brace; `decide`; `yes_no_batch` (the ANE bundle runs batch 1 — if `predict_batch` is unsupported there, loop `predict` per state and say so in the report).
- [ ] **Step 4:** Both commands → PASS.
- [ ] **Step 5: Commit** — `git commit -m "feat: fast-brain questions (slot templates) and Laya yes/no batches"`

---

### Task 4: Experiment 1 — can Bonsai name memory bytes from diffs?

**Files:**
- Create: `src/pimlo/experiments/ram_naming.py`, `docs/measurements/2026-11-plan-2a.md` (section 1)
- Test: `tests/experiments/test_ram_naming.py`

**Interfaces:**
- Consumes: `Recording` (Task 2), `NoiseFilter`, `diff_memory`, `format_changes` (Task 1), `PlannerClient`, `load_settings`; the observation-only map `pimlo.games.pokemon_red` integration `data.json` **for scoring only**.
- Produces:
  - `build_prompt(rec: Recording, labels: dict[int, str] | None) -> str` — the user text below, with diffs filtered by a `NoiseFilter` fitted on `rec.idle`
  - `parse_address(text: str, masks: dict[str, int]) -> int | None` — accepts `0xD362`, `D362`, `$d362`, decimal `55138`, or a mask token
  - `score(hypotheses: list[dict], truth: dict[str, int]) -> dict[str, bool]` — `truth = {"x": 0xD362, "y": 0xD361}` from `data.json` (`player_x`, `player_y`); a hit needs the exact address and a meaning containing one of `x`→{"x", "horizontal", "left", "right", "column"}, `y`→{"y", "vertical", "up", "down", "row"} (case-insensitive, word match)
  - `make_masks(addresses: Iterable[int], seed: int = 7) -> dict[int, str]` — stable random tokens `m0000`–`m9999`
  - CLI `uv run python -m pimlo.experiments.ram_naming --recording <path> --trials 3` running two variants (raw addresses, masked addresses), 3 trials each

**Exact prompt copy (system):** `You are learning to play an unknown video game by watching its console's memory. You have not been told anything about the game. Reply in JSON.`
**User text:** `Below is what changed in the console's memory. First, bytes that change on their own were removed (they changed while no button was pressed). Then, for each button press, the bytes that changed and their old → new values.` then, per step, `Press <buttons> (held <hold> frames):` followed by `format_changes(...)` (or `(no change)`), then `Which bytes do you think mean something, and what? Give at most 8 hypotheses, most confident first.`
**Schema:** `{"type":"object","properties":{"hypotheses":{"type":"array","maxItems":8,"items":{"type":"object","properties":{"address":{"type":"string"},"meaning":{"type":"string"},"confidence":{"type":"string","enum":["low","medium","high"]},"evidence":{"type":"string"}},"required":["address","meaning","confidence","evidence"]}}},"required":["hypotheses"]}`

- [ ] **Step 1: Write the failing tests**

```python
def test_parse_address_forms():
    m = {"m0417": 0xD362}
    for t in ["0xD362", "D362", "$d362", "55138", "m0417"]:
        assert parse_address(t, m) == 0xD362
    assert parse_address("m9999", m) is None and parse_address("near the top", m) is None

def test_score_needs_address_and_axis_word():
    truth = {"x": 0xD362, "y": 0xD361}
    hyps = [{"address": "0xD362", "meaning": "horizontal position"}, {"address": "0xD361", "meaning": "a timer"}]
    assert score(hyps, truth) == {"x": True, "y": False}

def test_prompt_has_no_game_words(tiny_recording):   # tests/experiments/conftest.py: idle [{0xC000: 0}, {0xC000: 0}], one RIGHT step changing 0xC000 0→1
    text = build_prompt(tiny_recording, labels=None).lower()
    for word in ["pokemon", "pokémon", "red", "player", "map", "trainer", "x position"]:
        assert not re.search(rf"\b{re.escape(word)}\b", text)

def test_masked_prompt_hides_addresses(tiny_recording):
    masks = make_masks([0xC000]); text = build_prompt(tiny_recording, labels=masks)
    assert "0xC000" not in text and masks[0xC000] in text
```

- [ ] **Step 2:** `uv run pytest tests/experiments/test_ram_naming.py -v` → FAIL.
- [ ] **Step 3: Implement**; scoring reads `player_x`/`player_y` addresses from the committed `data.json`.
- [ ] **Step 4:** Tests → PASS. Then run: `uv run python -m pimlo.experiments.record` and `uv run python -m pimlo.experiments.ram_naming --trials 3`. Save raw responses to `<data_dir>/experiments/ram_naming-<variant>-<n>.json`.
- [ ] **Step 5: Write section 1 of `docs/measurements/2026-11-plan-2a.md`:** prompt size (tokens), latency per call, hits for x and y per trial and variant, the full hypothesis lists of one raw and one masked trial, how many changed bytes survived the noise filter, and a note that the model may recall addresses from pretraining (which the masked variant controls for). **Go** for Plan 2b's memory discovery if the masked variant hits both x and y in ≥ 2 of 3 trials; otherwise **no-go** with the observed failure.
- [ ] **Step 6: Commit** — `git commit -m "feat: experiment 1 (memory naming from diffs) with results"`

---

### Task 5: Experiment 2 — Laya on questions Bonsai writes

**Files:**
- Create: `src/pimlo/experiments/laya_authored.py`, section 2 of `docs/measurements/2026-11-plan-2a.md`
- Test: `tests/experiments/test_laya_authored.py`

**Interfaces:**
- Consumes: `FastQuestion`, `fill`, `decide`, `TemplateError` (Task 3), `Decider.yes_no_batch`, `LayaBudgetError`, `PlannerClient`, `load_settings`.
- Produces:
  - `CASES: list[tuple[int, int, int, int]]` — the 20 `(x, y, target_x, target_y)` cases from `docs/measurements/laya_styles.py` minus its "blocked" field (copy the values)
  - `valid_moves(x, y, tx, ty) -> set[str]` — buttons among UP/DOWN/LEFT/RIGHT that reduce Manhattan distance, with DOWN = y+1 and RIGHT = x+1
  - `parse_fast_question(data: dict) -> FastQuestion` — requires keys `question` and `options` with exactly UP, DOWN, LEFT, RIGHT; each template must `fill` with sample values `{x:0,y:0,target_x:0,target_y:0}` else `TemplateError`
  - CLI `uv run python -m pimlo.experiments.laya_authored --questions 3`: asks Bonsai for 3 independent questions, scores each on all 20 cases with `decide`, and also scores the hand-built C-batch style from the Laya-styles experiment as the baseline

**Exact prompt copy (system):** `You are writing instructions for a fast, simple yes/no model that will choose your next button press while you think. Reply in JSON.`
**User text:** `Your notebook says: the byte you named "x" increases when you press RIGHT and decreases when you press LEFT; the byte you named "y" increases when you press DOWN and decreases when you press UP. You want to reach the place where x equals target_x and y equals target_y. Write one yes/no question and, for each of UP, DOWN, LEFT and RIGHT, a short state description the fast model reads before answering for that button. Descriptions may use the slots {x}, {y}, {target_x}, {target_y}, optionally with +N or -N (for example {x+1}). Each description plus the question must stay under about 60 words. The fast model presses the button whose description gets the most confident "yes".`
**Schema:** `{"type":"object","properties":{"question":{"type":"string"},"options":{"type":"object","properties":{"UP":{"type":"string"},"DOWN":{"type":"string"},"LEFT":{"type":"string"},"RIGHT":{"type":"string"}},"required":["UP","DOWN","LEFT","RIGHT"]}},"required":["question","options"]}`

- [ ] **Step 1: Write the failing tests**

```python
def test_valid_moves():
    assert valid_moves(5, 6, 9, 6) == {"RIGHT"}
    assert valid_moves(5, 6, 1, 9) == {"LEFT", "DOWN"}
    assert valid_moves(3, 3, 3, 3) == set()

def test_parse_fast_question_rejects_bad_slot():
    with pytest.raises(TemplateError):
        parse_fast_question({"question": "q", "options": {"UP": "{hp}", "DOWN": "d", "LEFT": "l", "RIGHT": "r"}})

def test_parse_fast_question_requires_all_buttons():
    with pytest.raises(ValueError):
        parse_fast_question({"question": "q", "options": {"UP": "u"}})
```

- [ ] **Step 2:** `uv run pytest tests/experiments/test_laya_authored.py -v` → FAIL.
- [ ] **Step 3: Implement.** A question that raises `TemplateError` or `LayaBudgetError` on any case scores 0 for that question and is reported with the error.
- [ ] **Step 4:** Tests → PASS. Run `uv run python -m pimlo.experiments.laya_authored --questions 3`; save the three Bonsai questions verbatim to `<data_dir>/experiments/laya_authored.json`.
- [ ] **Step 5: Write section 2 of `docs/measurements/2026-11-plan-2a.md`:** each Bonsai question verbatim, its valid-move score /20, mean P(yes) of the chosen button, latency per decision, budget/template failures; the baseline score. **Go** if the best Bonsai-written question scores ≥ 15/20; otherwise **no-go**, plus what the failing questions had in common.
- [ ] **Step 6: Add the "Go / no-go for Plan 2b" summary** at the top of the doc (both verdicts, one line each).
- [ ] **Step 7: Commit** — `git commit -m "feat: experiment 2 (Laya on Bonsai-written questions) with results"`

---

## Order and parallelism

Tasks 1 → 2 → 4 form one chain; Task 3 → 5 is independent of it. Run {1, 3} in parallel, then {2}, then {4, 5} in parallel (4 and 5 both call Bonsai on aspen — run them one after the other if latency figures matter, otherwise in parallel).

## Done when

- `uv run pytest`, `uv run pytest -m rom`, `uv run pytest -m laya` pass on hyperion.
- `docs/measurements/2026-11-plan-2a.md` has both experiments and a go/no-go line for each.
- The owner has the results, and Plan 2b is written from them.

---

## Addendum (2026-11-09, after the first Experiment 1 run)

First run (2 of 6 trials, then stopped): each Bonsai call took 19–25 min (15,412 prompt tokens,
23–29k completion tokens — LM Studio does not honour `reasoning_effort`), and 0/2 trials found the
position bytes; 13–306 non-noise bytes changed per press. Owner decisions: show a **per-byte summary**
instead of press-by-press lists, and **measure thinking-control options** before choosing one.

### Task 4a: Thinking control for Bonsai on LM Studio (measurement)
- Try, on one fixed mid-size prompt (~3k tokens, JSON schema answer): (a) current settings,
  (b) `reasoning_effort: "low"`, (c) thinking disabled through the chat template
  (`chat_template_kwargs: {"enable_thinking": false}` or LM Studio's documented equivalent),
  (d) `max_tokens` 4096 and 8192 with current settings. Three calls each.
- Record latency, completion tokens, whether the JSON parsed, and a one-line judgement of answer
  sense. Write `docs/measurements/2026-11-bonsai-thinking.md` with a recommendation.
- Add the chosen control to `PlannerClient.complete_json` as keyword arguments with defaults that
  keep current behaviour (`reasoning_effort: str = "medium"`, `enable_thinking: bool | None = None`),
  with tests on the request body.

### Task 4b: Per-byte press summary
- `pimlo.memory.press_table(steps: list[tuple[str, dict[int, int], dict[int, int]]], noise: NoiseFilter, cap: int = 150, labels: dict[int, str] | None = None) -> str`
  — `steps` are `(press_name, before, after)`. Header line lists press names in order. One line per
  address that changed in at least one press and is not idle-noise:
  `0xD362: RIGHT +1 | RIGHT +1 | LEFT -1 | LEFT -1 | DOWN 0 | …` (signed delta, wrapping to −128..127).
  Drop addresses that changed in **every** press. Order lines by number of presses with a non-zero
  change (fewest first), then address. Cap with `… and N more`.
- Experiment 1's prompt uses `press_table` instead of per-step lists; the user text's second sentence
  becomes: `Then a table: one line per byte that changed when buttons were pressed, showing its change
  under each press in order (0 = unchanged). Bytes that changed under every press were also removed.`
- Rerun Experiment 1 (3 raw + 3 masked trials) with the Task 4a control; same go/no-go rule.

## Addendum 2 (2026-11-09): Experiment 1b — guess-test loop

Experiment 1 rerun: no-go for both models (one-shot reading of a 150-line press table). Owner
decision: test the RAM-search style **guess → test → check** loop instead.

### Task 4c: Discovery loop and Experiment 1b

**Files:** Create `src/pimlo/discovery.py`, `src/pimlo/experiments/guess_test.py`,
`docs/measurements/2026-11-plan-2a-exp1b.md`; tests `tests/test_discovery.py`,
`tests/experiments/test_guess_test.py`. Do not edit `docs/measurements/2026-11-plan-2a.md`.

**Interfaces (product code, game-agnostic, no `pimlo.games` import in `discovery.py`):**
- `Test(address: int, press: Press, predicted_delta: int)` frozen dataclass
- `TestResult(test: Test, actual_delta: int, held: bool, screen_changed: bool)` — delta signed, wrapping to −128..127; `held = actual_delta == predicted_delta`; `screen_changed` = any pixel differs between the frames before and after the press
- `run_test(emu, test: Test) -> TestResult` — reads the byte with `read_memory`, applies the press with `apply_press`
- `confirmed(results: list[TestResult]) -> set[int]` — an address is confirmed when ≥ 2 of its tests held with a **non-zero** prediction, using ≥ 2 different buttons
- `format_history(results: list[TestResult], labels: dict[int, str] | None) -> str` — one line each: `#3: pressed RIGHT, predicted 0xD362 +1, actual +1 (held); screen changed: yes`

**Experiment (`pimlo.experiments.guess_test`, CLI `--model --reasoning off --trials 3 --rounds 12 [--masked]`):**
each trial restores the integration's start state (experiment tooling only), builds the press table
from the saved recording (top 150 lines, same as Experiment 1), then for up to 12 rounds asks the
model for one experiment + current beliefs, runs it, appends the result. Stop early when both scored
addresses are confirmed. Masked runs use `make_masks` over every address in the table and accept
masked tokens in answers.

**Exact prompt copy.** System: `You are learning to play an unknown video game by experimenting with its console's memory. You have not been told anything about the game. Reply in JSON.`
User (every round): `Below is a table of bytes that changed when buttons were pressed earlier (0 = unchanged; bytes that change on their own were removed). You can run one experiment per turn: choose a byte, a button to press, and the change you predict in that byte. After each experiment you will be told the actual change. Your goal is to discover what bytes mean. A belief counts as confirmed only after at least two of your predictions about the same byte held, using two different buttons.` + `\n\nTable:\n` + table + `\n\nExperiments so far:\n` + history (or `(none)`) + `\n\nChoose your next experiment and list your current beliefs.`
Schema: `{"type":"object","properties":{"experiment":{"type":"object","properties":{"address":{"type":"string"},"button":{"type":"string","enum":["UP","DOWN","LEFT","RIGHT","A","B","START","SELECT"]},"predicted_change":{"type":"integer"}},"required":["address","button","predicted_change"]},"beliefs":{"type":"array","maxItems":8,"items":{"type":"object","properties":{"address":{"type":"string"},"meaning":{"type":"string"}},"required":["address","meaning"]}}},"required":["experiment","beliefs"]}`
Presses use `hold=16, wait=16`. An unparseable address or a model error counts as a wasted round.

**Scoring:** x hit = 0xD362 confirmed and the model's final belief for it contains an x-axis word;
y likewise for 0xD361 (word lists as in Experiment 1). Also report: rounds used, confirmed addresses
that are not x/y (with the model's belief), wasted rounds, median latency per round.

**Runs:** 9B raw ×3, 9B masked ×3, 27B masked ×3. **Go** if the 9B masked runs hit both x and y in
≥ 2 of 3 trials; otherwise report whether the 27B does.

## Addendum 3 (2026-11-09): Experiment 3 — screen-first navigation with the 9B

Experiments 1, 1b and 2 were no-go (results in `docs/measurements/2026-11-plan-2a.md` and
`…-exp1b.md`). Owner decision: **screen-first**. Test whether the 9B can move around purposefully
from screenshots before building on it.

### Task 6: Screen aids and Experiment 3

**Files:** Create `src/pimlo/screen.py`, `src/pimlo/experiments/screen_nav.py`,
`docs/measurements/2026-11-plan-2a-exp3.md`; tests `tests/test_screen.py`,
`tests/experiments/test_screen_nav.py`.

**Interfaces (product code, game-agnostic, no `pimlo.games` import in `screen.py`):**
- `grid_png(frame: np.ndarray, scale: int = 3, every: int = 16) -> bytes` — nearest-neighbour upscale,
  then faint 1-px grid lines every `every` source pixels (16 = two 8×8 Game Boy hardware tiles),
  drawn as a 50 % blend toward mid-grey so the image stays readable
- `changed(a: np.ndarray, b: np.ndarray) -> bool` — any pixel differs

**Experiment (`pimlo.experiments.screen_nav`, CLI `--model --trials 3 --steps 100 [--random]`):**
restore the integration start state (experiment tooling only); each step: send the grid screenshot
and the last 5 steps (`pressed RIGHT×2, UP → screen changed: yes`) to the model; it returns up to 4
presses; run them with `hold=16, wait=16` each, checking `changed` per press. `--random` replaces
the model with uniformly random presses from UP/DOWN/LEFT/RIGHT/A/B (same step budget, 4 presses per
step). Scoring reads the observation-only labels (never shown to the model): distinct
`(current_map, player_x, player_y)` tuples visited, distinct maps visited, steps until the first map
change.

**Exact prompt copy.** System: `You are playing an unknown video game on a handheld console. You have not been told anything about the game. Explore, find your way around, and make progress. Reply in JSON.`
User: `This is the current screen (a faint grid is drawn every 16 pixels). Your last moves:\n` + history (or `(none yet)`) + `\n\nChoose your next 1 to 4 button presses. Buttons: UP, DOWN, LEFT, RIGHT, A, B, START, SELECT.`
Schema: `{"type":"object","properties":{"thought":{"type":"string"},"presses":{"type":"array","minItems":1,"maxItems":4,"items":{"type":"string","enum":["UP","DOWN","LEFT","RIGHT","A","B","START","SELECT"]}}},"required":["thought","presses"]}`
Model `ternary-bonsai-2-9b`, reasoning "off". A failed call counts as a step with no presses.

**Runs:** 9B ×3 and random ×3, 100 steps each. **Go** for screen-first if the 9B (a) leaves the
starting map in ≥ 2 of 3 trials and (b) visits more distinct tiles than random on average; report
median seconds per step and a sample of the model's `thought` text.
