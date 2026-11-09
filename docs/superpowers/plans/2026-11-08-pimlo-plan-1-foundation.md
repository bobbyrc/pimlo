# pimlo Plan 1 — Foundation and risk retirement

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** A Python project that boots Pokémon Red headless, reads correct game facts from RAM,
asks Laya a question, and gets a plan from Bonsai 2 on aspen — plus a probe that measures all of it
on apple, so the design's five risks are retired with numbers before Plans 2–4 are written.

**Architecture:** A `pimlo` package with four independent leaf modules (config, emulator adapter,
Laya client, planner client) and one game module (`games/pokemon_red`) that only reads facts. A
`probe` CLI wires them together once. Bonsai 2 runs on aspen under PrismML's llama.cpp fork,
reached over HTTP with an API key.

**Tech Stack:** Python 3.12, uv, stable-retro (gambatte core), laya-coreml, numpy, Pillow, pytest;
PrismML-Eng/llama.cpp `llama-server` on aspen.

**Spec:** `docs/superpowers/specs/2026-11-08-pimlo-emulator-bot-design.md`

## Roadmap (this plan is 1 of 4)

| Plan | Delivers | Written after |
|---|---|---|
| **1. Foundation** (this) | Adapters, facts, model clients, probe, measurements on apple/aspen | — |
| 2. Bot learns offline | *(Superseded by spec revision 2.)* Memory watcher (diffs, raw reads, named values), the bot's own notebook, slow-brain loop (Bonsai looks, edits notebook, presses buttons, writes Laya's context with live slots), fast-brain loop (Laya), crash snapshots incl. notebook; plays headless with no game knowledge | Plan 1 measurements |
| 3. Stream + supervisor | Cockpit overlay process, ffmpeg → Twitch with audio, crash snapshots, `launchd` LaunchDaemon on apple | Plan 2 |
| 4. Admin web UI | Visual design mockups first, then live view, status and tools | Plan 3 |

Plan 2 onward depends on numbers this plan produces (Bonsai latency sets planner cadence; Laya
latency and apple memory set what can run in-frame).

## Global Constraints

- Python `==3.12.*` (Laya-CoreML supports 3.11–3.13; stable-retro 3.11–3.14). Apple Silicon macOS only.
- Game memory is **read-only**: no code calls stable-retro's `set_value`, `set_variable`, `add_cheat`, or memory `assign`/`__setitem__`.
- Save states (`snapshot`/`restore`) exist only for crash recovery; nothing in this plan loads one except tests.
- ROMs are never committed. The Pokémon Red ROM must have SHA-1 `ea9bcae617fdf159b045185467ae58b2e4a48b9a`.
- Secrets live in `~/.config/pimlo/secrets.env` (mode 600, `KEY=value`); the environment variable wins over the file. Keys named in full: `BONSAI_SERVER_API_KEY`, `TWITCH_STREAM_KEY`.
- aspen runs LLM serving only. The Bonsai endpoint must require the API key and must not be port-forwarded to the internet.
- On macOS, Local Network privacy blocks per-user LaunchAgents from reaching LAN hosts; long-running services that use the LAN run as root LaunchDaemons with a `UserName` key.
- Never write a secret into the repository, a log, or command output.

## Review Focus

1. **Wrong or missing ROM** → a clear error naming the expected SHA-1 and the path checked, not a stable-retro stack trace. (Task 2, `test_wrong_rom_hash_names_expected_sha`)
2. **aspen down, slow, or thinking forever** → `PlannerError` within the timeout, never a hang. (Task 5, `test_timeout_raises_within_deadline`, `test_connection_refused`)
3. **Bonsai returns empty or non-JSON content** (its known "thinks forever" and malformed-structure issues) → `PlannerError`, never a crash or a half-parsed goal. (Task 5, `test_empty_content`, `test_non_json_content`)
4. **Laya input over its 96-token budget** → `LayaBudgetError` raised by our wrapper, not a raw library error the caller can't catch. (Task 4, `test_oversized_question_raises_budget_error`)
5. **Gen 1 HP is big-endian; the upstream integration declares `<u2`** → our integration copy reads HP correctly. (Task 3, `test_party_hp_is_plausible`)

---

### Task 1: Project skeleton and settings

**Files:**
- Create: `pyproject.toml`, `.gitignore`, `secrets.env.example`, `src/pimlo/__init__.py`, `src/pimlo/config.py`
- Test: `tests/test_config.py`

**Interfaces:**
- Produces:
  - `Settings` (frozen dataclass): `game: str = "PokemonRed-GameBoy"`, `data_dir: Path = ~/.local/share/pimlo`, `rom_path: Path = data_dir / "roms/pokemon_red.gb"`, `planner_url: str = "http://aspen.local.example.com:8080"`, `planner_timeout_s: float = 180.0`, `laya_bundle: str = "aac6fef/laya-multilingual-coreml-ane"`, `bonsai_server_api_key: str | None`, `twitch_stream_key: str | None`.
  - `load_settings(env: Mapping[str, str] = os.environ, secrets_path: Path = Path("~/.config/pimlo/secrets.env").expanduser()) -> Settings`
  - Env overrides: `PIMLO_GAME`, `PIMLO_DATA_DIR`, `PIMLO_ROM_PATH`, `PIMLO_PLANNER_URL`, `PIMLO_PLANNER_TIMEOUT_S`, `PIMLO_LAYA_BUNDLE`; secrets `BONSAI_SERVER_API_KEY`, `TWITCH_STREAM_KEY` (env first, then file).

- [ ] **Step 1: Write `pyproject.toml`** — uv project, `requires-python = "==3.12.*"`, src layout, deps `stable-retro`, `laya-coreml`, `numpy`, `pillow`; dev group `pytest`. Pytest markers: `rom` (needs the ROM), `laya` (needs the Laya bundle), `aspen` (needs the live Bonsai server). `addopts = "-m 'not rom and not laya and not aspen'"` so plain `pytest` runs offline.
- [ ] **Step 2: Write `.gitignore`** with `.venv/`, `__pycache__/`, `.superpowers/`, `*.gb`, `*.gbc`, `*.state` (except the tracked integration file — add `!src/pimlo/games/*/integration/**/*.state`), `data/`. Write `secrets.env.example` with `BONSAI_SERVER_API_KEY=` and `TWITCH_STREAM_KEY=`.
- [ ] **Step 3: Write the failing tests** in `tests/test_config.py`:

```python
def test_defaults_without_env_or_file(tmp_path):
    s = load_settings(env={}, secrets_path=tmp_path / "missing.env")
    assert s.game == "PokemonRed-GameBoy"
    assert s.planner_url == "http://aspen.local.example.com:8080"
    assert s.bonsai_server_api_key is None

def test_secrets_file_parsed_skipping_blanks_and_comments(tmp_path):
    p = tmp_path / "secrets.env"
    p.write_text("# c\n\nBONSAI_SERVER_API_KEY=abc\nTWITCH_STREAM_KEY=live_x=y\n")
    s = load_settings(env={}, secrets_path=p)
    assert s.bonsai_server_api_key == "abc"
    assert s.twitch_stream_key == "live_x=y"   # split on first '=' only

def test_env_beats_secrets_file(tmp_path):
    p = tmp_path / "secrets.env"; p.write_text("BONSAI_SERVER_API_KEY=file\n")
    s = load_settings(env={"BONSAI_SERVER_API_KEY": "env"}, secrets_path=p)
    assert s.bonsai_server_api_key == "env"

def test_env_overrides_paths_and_numbers(tmp_path):
    s = load_settings(env={"PIMLO_DATA_DIR": str(tmp_path), "PIMLO_PLANNER_TIMEOUT_S": "5"},
                      secrets_path=tmp_path / "x")
    assert s.data_dir == tmp_path and s.rom_path == tmp_path / "roms/pokemon_red.gb"
    assert s.planner_timeout_s == 5.0

def test_empty_secret_value_is_none(tmp_path):
    p = tmp_path / "secrets.env"; p.write_text("TWITCH_STREAM_KEY=\n")
    assert load_settings(env={}, secrets_path=p).twitch_stream_key is None
```

- [ ] **Step 4:** `uv sync && uv run pytest tests/test_config.py -v` → FAIL (`load_settings` not defined).
- [ ] **Step 5: Implement `load_settings` in `src/pimlo/config.py`.** `rom_path` defaults relative to the *resolved* `data_dir`.
- [ ] **Step 6:** `uv run pytest tests/test_config.py -v` → PASS.
- [ ] **Step 7: Commit** — `git add pyproject.toml uv.lock .gitignore secrets.env.example src tests && git commit -m "feat: project skeleton and settings loader"`

---

### Task 2: Emulator adapter

**Files:**
- Create: `src/pimlo/emulator.py`
- Test: `tests/test_emulator.py`, `tests/test_read_only.py`

**Interfaces:**
- Consumes: nothing from other tasks (takes paths directly).
- Produces:
  - `class RomError(Exception)` — message names the expected SHA-1, the actual SHA-1 (or "missing"), and the path.
  - `RetroEmulator(game: str, integration_dir: Path, rom_path: Path, work_dir: Path)` where `integration_dir` holds `data.json`, `metadata.json`, `rom.sha`, `scenario.json`.
    - `buttons: tuple[str, ...]` (the core's button names, `None` entries dropped)
    - `fps: float` (from `em.get_screen_rate()`)
    - `audio_rate: float`
    - `step(pressed: frozenset[str] = frozenset()) -> None` — one frame; unknown name → `ValueError`
    - `frame() -> np.ndarray` — `(H, W, 3)` uint8 (Game Boy: `(144, 160, 3)`)
    - `audio() -> np.ndarray` — int16 `(n, 2)` samples produced by the last `step`
    - `ram(name: str) -> int` — integration variable, read-only
    - `ram_names() -> list[str]`
    - `snapshot() -> bytes` / `restore(blob: bytes) -> None` — crash recovery only
    - `close() -> None`

- [ ] **Step 1: Write the failing tests.** ROM-backed tests carry `@pytest.mark.rom` and use a fixture that builds `RetroEmulator` from `load_settings()` and the Pokémon Red integration dir from Task 3 (`src/pimlo/games/pokemon_red/integration/PokemonRed-GameBoy`); until Task 3 lands, point it at a copy of the upstream experimental integration.

```python
def test_wrong_rom_hash_names_expected_sha(tmp_path):
    bad = tmp_path / "rom.gb"; bad.write_bytes(b"not a rom")
    with pytest.raises(RomError) as e:
        RetroEmulator("PokemonRed-GameBoy", INTEGRATION, bad, tmp_path / "work")
    assert "ea9bcae617fdf159b045185467ae58b2e4a48b9a" in str(e.value)
    assert str(bad) in str(e.value)

def test_missing_rom(tmp_path):
    with pytest.raises(RomError, match="missing"):
        RetroEmulator("PokemonRed-GameBoy", INTEGRATION, tmp_path / "nope.gb", tmp_path / "w")

@pytest.mark.rom
def test_boots_and_steps(emu):
    assert emu.frame().shape == (144, 160, 3)
    assert {"A", "B", "START", "SELECT", "UP", "DOWN", "LEFT", "RIGHT"} <= set(emu.buttons)
    before = emu.ram("vblank_frame_counter")
    for _ in range(30): emu.step()
    assert emu.ram("vblank_frame_counter") != before
    assert 59 < emu.fps < 61

@pytest.mark.rom
def test_audio_is_stereo_int16(emu):
    emu.step(); a = emu.audio()
    assert a.dtype == np.int16 and a.ndim == 2 and a.shape[1] == 2 and emu.audio_rate > 0

@pytest.mark.rom
def test_snapshot_restore_roundtrip(emu):
    for _ in range(300): emu.step()
    blob, counter = emu.snapshot(), emu.ram("vblank_frame_counter")
    for _ in range(60): emu.step()
    first = emu.frame().copy()
    emu.restore(blob)
    assert emu.ram("vblank_frame_counter") == counter   # restore refreshes ram()
    for _ in range(60): emu.step()
    assert np.array_equal(emu.frame(), first)           # emulation is deterministic

@pytest.mark.rom
def test_unknown_button_rejected(emu):
    with pytest.raises(ValueError): emu.step(frozenset({"TURBO"}))
```

`tests/test_read_only.py` (no ROM needed) scans every `.py` under `src/pimlo` and fails if any contains `set_value(`, `set_variable(`, `add_cheat(`, `.assign(`, or `memory[` followed by `] =`.

- [ ] **Step 2:** `uv run pytest tests/test_emulator.py tests/test_read_only.py -v` → FAIL (`RetroEmulator` not defined). Then `uv run pytest -m rom tests/test_emulator.py -v` with the ROM present → FAIL the same way.
- [ ] **Step 3: Implement `RetroEmulator`.** Constructor: hash the ROM (SHA-1) against `integration_dir/rom.sha` → `RomError`; copy the four integration files (and any `*.state`) into `work_dir/<game>/`, symlink the ROM there as `rom.gb`; `stable_retro.data.Integrations.add_custom_path(str(work_dir))`; `stable_retro.make(game, state=stable_retro.State.NONE, inttype=stable_retro.data.Integrations.CUSTOM_ONLY, use_restricted_actions=stable_retro.Actions.ALL, render_mode=None)`. `step` builds the MultiBinary mask from `env.buttons` and calls `env.step(mask)`; `ram` uses `env.data.lookup_value`; `snapshot`/`restore` use `env.em.get_state()` / `env.em.set_state()` followed by `env.data.update_ram()`; `audio` is `env.em.get_audio()`.
- [ ] **Step 4:** Both commands from Step 2 → PASS. If `stable-retro` fails to install or build on this Mac, stop and report the exact error (risk 1).
- [ ] **Step 5: Commit** — `git commit -m "feat: stable-retro emulator adapter (read-only RAM, crash snapshots)"`

---

### Task 3: Pokémon Red integration copy and facts

**Files:**
- Create: `src/pimlo/games/__init__.py`, `src/pimlo/games/pokemon_red/__init__.py`, `src/pimlo/games/pokemon_red/facts.py`, `src/pimlo/games/pokemon_red/integration/PokemonRed-GameBoy/{data.json,metadata.json,rom.sha,scenario.json,start.state}` (copied from stable-retro `stable_retro/data/experimental/PokemonRed-GameBoy/`)
- Test: `tests/games/pokemon_red/test_facts.py`

**Interfaces:**
- Consumes: `RetroEmulator.ram` (Task 2) — but `read_facts` takes a plain lookup function so it is testable without a ROM.
- Produces:
  - `INTEGRATION_DIR: Path` (in `pokemon_red/__init__.py`)
  - `PartyMon(species_id: int, level: int, hp: int, max_hp: int)` frozen dataclass
  - `BattleFacts(kind: int, enemy_species_id: int, enemy_level: int, enemy_hp: int)` frozen dataclass
  - `Facts(map_id: int, x: int, y: int, badges: int, money: int, party: tuple[PartyMon, ...], battle: BattleFacts | None)` frozen dataclass
  - `read_facts(ram: Callable[[str], int]) -> Facts`

- [ ] **Step 1: Copy the upstream integration and fix HP endianness.** Gen 1 stores multi-byte stats big-endian; upstream declares them `<u2`. In our `data.json`, change the type to `>u2` for every `partyN_current_hp`, `partyN_max_hp`, `partyN_attack`, `partyN_defense`, `partyN_speed`, `partyN_special`, `battle_enemy_hp`, `battle_player_current_hp`, `battle_player_max_hp`, `battle_player_attack`, `battle_player_defense`, `battle_player_speed`, `battle_player_special`. Leave every other variable unchanged.
- [ ] **Step 2: Write the failing tests:**

```python
def fake(values): return lambda name: values.get(name, 0)

def test_money_is_bcd():
    f = read_facts(fake({"money_byte1": 0x01, "money_byte2": 0x23, "money_byte3": 0x45}))
    assert f.money == 12345
    assert read_facts(fake({"money_byte1": 0x99, "money_byte2": 0x99, "money_byte3": 0x99})).money == 999999

def test_badges_counts_bits():
    assert read_facts(fake({"badges": 0b00000011})).badges == 2

def test_party_reads_only_party_count_slots():
    f = read_facts(fake({"party_count": 1, "party1_species": 176, "party1_level": 5,
                         "party1_current_hp": 19, "party1_max_hp": 19, "party2_level": 99}))
    assert f.party == (PartyMon(176, 5, 19, 19),)

def test_party_count_clamped_to_six():
    assert len(read_facts(fake({"party_count": 255})).party) == 6

def test_no_battle_when_kind_zero():
    assert read_facts(fake({"battle_kind": 0})).battle is None

def test_battle_facts_when_in_battle():
    f = read_facts(fake({"battle_kind": 1, "battle_enemy_species_internal": 36,
                         "battle_enemy_level": 3, "battle_enemy_hp": 13}))
    assert f.battle == BattleFacts(1, 36, 3, 13)

def test_position_and_map():
    f = read_facts(fake({"current_map": 38, "player_x": 5, "player_y": 6}))
    assert (f.map_id, f.x, f.y) == (38, 5, 6)

@pytest.mark.rom
def test_party_hp_is_plausible(emu_at_start_state):
    f = read_facts(emu_at_start_state.ram)
    for m in f.party:
        assert 0 <= m.hp <= m.max_hp <= 999 and 1 <= m.level <= 100
```

`emu_at_start_state` restores the integration's `start.state` (test-only use of a save state). If that state has `party_count == 0`, the HP test cannot run yet: mark it `xfail(reason="no party in start.state; verified in Plan 2 after starter")` and say so in the task report.

- [ ] **Step 3:** `uv run pytest tests/games/pokemon_red -v` → FAIL (`read_facts` not defined).
- [ ] **Step 4: Implement `read_facts`** — money is 3 bytes of BCD (`money_byte1` most significant); badges is popcount of `badges`; party is slots `1..min(party_count, 6)`; battle is present when `battle_kind != 0`.
- [ ] **Step 5:** `uv run pytest tests/games/pokemon_red -v` and `uv run pytest -m rom tests/games/pokemon_red -v` → PASS (or the documented xfail). Point Task 2's test fixture at `INTEGRATION_DIR` and rerun `uv run pytest -m rom tests/test_emulator.py` → PASS.
- [ ] **Step 6: Commit** — `git commit -m "feat: Pokémon Red integration copy (big-endian stats) and facts reader"`

---

### Task 4: Laya client

**Files:**
- Create: `src/pimlo/laya_client.py`, `tests/fixtures/laya_choice_result.json`
- Test: `tests/test_laya_client.py`

**Interfaces:**
- Produces:
  - `class LayaBudgetError(ValueError)`
  - `Decision(choice: str, probs: dict[str, float], low_confidence: bool, latency_ms: float, prompt_tokens: int | None)` frozen dataclass
  - `parse_choice(result: dict, key: str) -> tuple[str, dict[str, float], bool, int | None]` — pure, fixture-tested
  - `Decider(bundle: str, min_confidence: float = 0.6, local_files_only: bool = False)` with `choose(state: str, question: str, options: dict[str, str]) -> Decision`

- [ ] **Step 1: Capture a real result.** On this Mac: `uv run python -c` script that loads `aac6fef/laya-multilingual-coreml-ane` with `min_confidence=0.6`, asks one `choice` question under the key `"q"` (`state="Charmander Lv6 HP 20/20 vs wild Pidgey Lv3 HP 13/13"`, question `"Which move should Charmander use?"`, options `{"Scratch": "Normal-type damaging move", "Growl": "Lowers enemy attack, no damage"}`), and writes `json.dumps(result, default=str, indent=2)` to `tests/fixtures/laya_choice_result.json`. Also try a 300-word state with the same question and note the exception class raised.
- [ ] **Step 2: Write the failing tests:**

```python
FIX = json.loads((Path(__file__).parent / "fixtures/laya_choice_result.json").read_text())

def test_parse_choice_from_real_result():
    choice, probs, low, tokens = parse_choice(FIX, "q")
    assert set(probs) == {"Scratch", "Growl"}
    assert abs(sum(probs.values()) - 1.0) < 1e-3
    assert choice == max(probs, key=probs.get)
    assert isinstance(low, bool)

@pytest.mark.laya
def test_live_choice_is_fast_and_valid():
    d = Decider("aac6fef/laya-multilingual-coreml-ane")
    args = ("Charmander Lv6 vs Pidgey Lv3", "Which move?", {"Scratch": "damage", "Growl": "no damage"})
    d.choose(*args)  # warm-up
    r = d.choose(*args)
    assert r.choice in {"Scratch", "Growl"} and r.latency_ms < 50

@pytest.mark.laya
def test_oversized_question_raises_budget_error():
    d = Decider("aac6fef/laya-multilingual-coreml-ane")
    opts = {f"option{i}": "a long description " * 10 for i in range(8)}
    with pytest.raises(LayaBudgetError):
        d.choose("x", "Pick one", opts)
```

- [ ] **Step 3:** `uv run pytest tests/test_laya_client.py -v` → FAIL; `uv run pytest -m laya tests/test_laya_client.py -v` → FAIL.
- [ ] **Step 4: Implement.** `choose` calls `agent.predict(state, {"q": {"type": "choice", "instructions": question, "criteria": options}})`, times it with `time.perf_counter`, and maps the library's oversize exception (class noted in Step 1) to `LayaBudgetError`. `parse_choice` reads the field names seen in the fixture; `prompt_tokens` comes from `result["usage"]` if present.
- [ ] **Step 5:** Both commands → PASS. If p50 latency on this Mac is above 50 ms, report it rather than loosening the assertion.
- [ ] **Step 6: Commit** — `git commit -m "feat: Laya decision client"`

---

### Task 5: Planner client

**Files:**
- Create: `src/pimlo/planner_client.py`
- Test: `tests/test_planner_client.py` (stdlib `http.server` fake in a thread; no network)

**Interfaces:**
- Produces:
  - `class PlannerError(Exception)`
  - `PlanResult(data: dict, reasoning: str | None, latency_s: float, prompt_tokens: int | None, completion_tokens: int | None, tokens_per_s: float | None)` frozen dataclass
  - `PlannerClient(base_url: str, api_key: str | None, timeout_s: float)` with `complete_json(system: str, user_text: str, image_png: bytes | None, schema: dict, max_tokens: int = 16384) -> PlanResult`

- [ ] **Step 1: Write the failing tests:**

```python
def test_request_shape(fake_server):  # fake records the last request, replies with valid JSON
    c = PlannerClient(fake_server.url, "k", 5)
    c.complete_json("sys", "hi", b"\x89PNG..", {"type": "object"})
    req = fake_server.last
    assert req.path == "/v1/chat/completions"
    assert req.headers["Authorization"] == "Bearer k"
    body = req.json
    assert body["reasoning_effort"] == "medium"
    assert body["response_format"]["type"] == "json_schema"
    assert body["response_format"]["json_schema"]["schema"] == {"type": "object"}
    assert (body["temperature"], body["top_p"], body["top_k"], body["min_p"]) == (1.0, 0.95, 20, 0.0)
    img = body["messages"][1]["content"][1]["image_url"]["url"]
    assert img.startswith("data:image/png;base64,")

def test_parses_content_usage_and_timings(fake_server):
    fake_server.reply({"choices": [{"message": {"content": '{"goal": "x"}', "reasoning_content": "because"}}],
                       "usage": {"prompt_tokens": 900, "completion_tokens": 120},
                       "timings": {"predicted_per_second": 31.5}})
    r = PlannerClient(fake_server.url, None, 5).complete_json("s", "u", None, {})
    assert r.data == {"goal": "x"} and r.reasoning == "because"
    assert (r.prompt_tokens, r.completion_tokens, r.tokens_per_s) == (900, 120, 31.5)

def test_no_image_sends_text_only(fake_server):
    PlannerClient(fake_server.url, None, 5).complete_json("s", "u", None, {})
    parts = fake_server.last.json["messages"][1]["content"]
    assert [p["type"] for p in parts] == ["text"]

def test_empty_content(fake_server):      # content "" -> PlannerError
def test_non_json_content(fake_server):   # content "Sure! goal: x" -> PlannerError
def test_http_500(fake_server):           # -> PlannerError
def test_timeout_raises_within_deadline(fake_server):  # server sleeps 2 s, timeout 0.3 s
    start = time.monotonic()
    with pytest.raises(PlannerError): PlannerClient(fake_server.url, None, 0.3).complete_json("s", "u", None, {})
    assert time.monotonic() - start < 1.5
def test_connection_refused():            # port with nothing listening -> PlannerError
```

- [ ] **Step 2:** `uv run pytest tests/test_planner_client.py -v` → FAIL.
- [ ] **Step 3: Implement with stdlib `urllib.request`** (no new dependency). Body: `model: "bonsai"`, `messages: [{"role": "system", ...}, {"role": "user", "content": [{"type": "text", ...}, {"type": "image_url", "image_url": {"url": data-URL}}]}]`, `response_format: {"type": "json_schema", "json_schema": {"name": "plan", "schema": schema}}`, `reasoning_effort: "medium"`, `max_tokens`, and the sampling values asserted above (PrismML's thinking-mode recommendation, with `min_p=0.0`). Every failure path raises `PlannerError` with the cause.
- [ ] **Step 4:** `uv run pytest tests/test_planner_client.py -v` → PASS.
- [ ] **Step 5: Commit** — `git commit -m "feat: Bonsai planner client"`

---

### Task 6: Bonsai 2 27B in LM Studio on aspen

**Revised 2026-11-08:** aspen already runs LM Studio; the owner chose to add Bonsai 2 27B (GGUF +
vision file) there instead of PrismML's llama-server. The owner approved the download.

**Files:**
- Create: `deploy/aspen/README.md` (exact steps and settings used, for repeatability)
- Modify: `src/pimlo/config.py` (default `planner_url` → `http://aspen.local.example.com:1234`), `tests/test_config.py` (the default assertion)
- Test: `tests/test_planner_live.py` (`@pytest.mark.aspen`), `tests/fixtures/screen.png`

**Interfaces:**
- Produces: an OpenAI-compatible endpoint at `http://aspen.local.example.com:1234/v1/chat/completions` serving Bonsai 2 27B with image input; the model id LM Studio reports is recorded in the README and becomes `Settings.planner_model` (add the field, env `PIMLO_PLANNER_MODEL`, default = that id) and is sent as `model` by `PlannerClient` (replace the hard-coded `"bonsai"`).

- [ ] **Step 1: Engine check (read-only).** On aspen (`ssh aspen`), record `~/.lmstudio/bin/lms runtime ls` and find which llama.cpp build the selected engine (`llama.cpp-mac-arm64-apple-metal-advsimd@2.68.0`) contains. Bonsai 2's `Q2_0` file needs stock llama.cpp **b11556 or later**; older builds load it silently and output garbage. If you can't determine it, continue — Step 3's output check decides.
- [ ] **Step 2: Download** `Ternary-Bonsai-2-27B-Q2_0.gguf` and `Ternary-Bonsai-2-27B-mmproj-Q8_0.gguf` from `prism-ml/Ternary-Bonsai-2-27B-gguf` into LM Studio's models directory so LM Studio pairs the vision file with the model (via `lms get` or by placing both files in one model folder under `~/.lmstudio/models/`). Do not touch or delete existing models.
- [ ] **Step 3: Load and sanity-check.** Load it with context length 65536 (`lms load ... --context-length 65536`), send one text prompt ("What is 17 × 23? Answer with the number.") and one image prompt with a small test PNG. Output must be coherent (391; a plausible image description). Garbage or a load error → stop and report (fallback to Bonsai 2 9B is the owner's call).
- [ ] **Step 4: Serve on the LAN with auth.** Start LM Studio's server on port 1234 reachable from the LAN, and require an API token if this LM Studio version supports it; store the token as `BONSAI_SERVER_API_KEY` in `~/.config/pimlo/secrets.env` (mode 600) on aspen and on hyperion without printing it. If LM Studio cannot require a token, stop and report — the global constraints require one. Make the server and the model come back after aspen reboots (LM Studio's headless/login service option); record exactly how in the README.
- [ ] **Step 5: Code changes** — `planner_url` default to port 1234, `planner_model` setting, `PlannerClient` sends `model` from its constructor argument `model: str` (new required parameter, after `base_url`). Update the affected tests.
- [ ] **Step 6: Live test** — `tests/fixtures/screen.png`: a 480×432 PNG made with Pillow showing the text "PRESS START" on a light background. `tests/test_planner_live.py`:

```python
@pytest.mark.aspen
def test_live_plan_with_screenshot():
    s = load_settings()
    png = (Path(__file__).parent / "fixtures/screen.png").read_bytes()
    r = PlannerClient(s.planner_url, s.planner_model, s.bonsai_server_api_key, s.planner_timeout_s).complete_json(
        "You look at a game screen. Reply in JSON.", "What text is on screen?",
        png, {"type": "object", "properties": {"text": {"type": "string"}}, "required": ["text"]})
    assert "START" in r.data["text"].upper()

@pytest.mark.aspen
def test_rejects_missing_key():
    s = load_settings()
    with pytest.raises(PlannerError):
        PlannerClient(s.planner_url, s.planner_model, None, 30).complete_json("s", "u", None, {})
```

- [ ] **Step 7:** `uv run pytest` and `uv run pytest -m aspen -v` from hyperion → PASS. Record latency and tokens/s (or "not reported by LM Studio") for both calls in the README.
- [ ] **Step 8: Commit** — `git commit -m "feat: Bonsai 2 27B on LM Studio (aspen) + model setting"`

---

### Task 7: Probe and measurements on apple

**Files:**
- Create: `src/pimlo/probe.py`, `docs/measurements/2026-11-plan-1.md`, `tests/fixtures/title.png`
- Test: `tests/test_probe.py`

**Interfaces:**
- Consumes: `load_settings`, `RetroEmulator`, `INTEGRATION_DIR`, `read_facts`, `Decider`, `PlannerClient` (Tasks 1–5).
- Produces: `uv run python -m pimlo.probe [--frames N] [--laya-calls N] [--no-laya] [--no-planner] [--save-screenshot PATH]` printing one JSON object with keys `emulator_fps`, `rss_mb`, `facts`, `laya_p50_ms`, `laya_p95_ms`, `planner_latency_s`, `planner_tokens_per_s`, `planner_prompt_tokens`, `planner_response`, `screenshot_bytes`. Disabled parts report `null`.

- [ ] **Step 1: Write the failing test:**

```python
@pytest.mark.rom
def test_probe_offline_keys(capsys):
    main(["--frames", "120", "--no-laya", "--no-planner"])
    out = json.loads(capsys.readouterr().out)
    assert out["emulator_fps"] > 60          # headless runs faster than real time
    assert out["laya_p50_ms"] is None and out["planner_response"] is None
    assert out["rss_mb"] > 0 and out["screenshot_bytes"] > 0
```

- [ ] **Step 2:** `uv run pytest -m rom tests/test_probe.py -v` → FAIL.
- [ ] **Step 3: Implement `main(argv: list[str] | None = None) -> None`.** Boots, steps `--frames` frames with no input (default 600 = title screen) timing headless fps; screenshot is the frame scaled 3× nearest-neighbour as PNG (Pillow); Laya runs the Task 4 question `--laya-calls` times (default 50, after one warm-up); planner call uses the Task 6 test's prompt and schema; `rss_mb` from `resource.getrusage(RUSAGE_SELF).ru_maxrss / 2**20` (bytes on macOS).
- [ ] **Step 4:** `uv run pytest -m rom tests/test_probe.py -v` → PASS. Save the fixture: `uv run python -m pimlo.probe --no-laya --no-planner --save-screenshot tests/fixtures/title.png`.
- [ ] **Step 5: Run on apple.** Push the branch; on apple clone it, `uv sync`, place the ROM at `~/.local/share/pimlo/roms/pokemon_red.gb`, run `uv run pytest` and `uv run pytest -m "rom or laya or aspen"`, then `uv run python -m pimlo.probe` three times. Also record apple's free memory from the Beszel hub during the run.
- [ ] **Step 6: Write `docs/measurements/2026-11-plan-1.md`** — a table of every probe key (min/median/max of the three runs), apple memory headroom, whether the HP test passed or was xfailed, and one line per design risk (1–5) saying retired / still open with the number that decided it.
- [ ] **Step 7: Commit** — `git commit -m "feat: probe CLI and Plan 1 measurements"`

---

## Done when

- `uv run pytest` passes offline; `uv run pytest -m "rom or laya or aspen"` passes on apple.
- `docs/measurements/2026-11-plan-1.md` exists with real numbers from apple and aspen.
- The owner has the measurements, and Plan 2 is written from them.
