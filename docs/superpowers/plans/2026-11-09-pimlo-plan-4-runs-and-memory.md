# pimlo Plan 4: runs (swap games/saves/learning) and memory tooling

> **For agentic workers:** REQUIRED SUB-SKILL: superpowers:subagent-driven-development. Steps use `- [ ]`.

**Goal:**
- (A) The owner can create, switch, rename and archive *runs* from the admin page. A run is one
  game plus everything pimlo has learned and saved for it. Switching changes all of it.
- (B) pimlo gets better tools to maintain its own memory, so it stops repeating mistakes.

**Spec:** `docs/superpowers/specs/2026-11-08-pimlo-emulator-bot-design.md`. Binding rules: `AGENTS.md`
(game-agnostic, no game knowledge to the model, interface docs allowed, never-raise boundaries).

## Evidence (live run, 2026-11-09)

- **Duplicates crowd out real lessons.** Dozens of near-duplicate lessons exist; the cap dropped
  327 entries in about 5 h.
- **Failed votes.** 1,206 votes were rejected for missing ids, because the entries had been
  evicted already.
- **Superstition.** A wrong belief reached 104 votes ("rapid alternating presses are required").
- **Repeated mistakes.** In battles the bot keeps picking RUN against a trainer. It invents a wrong
  rule ("SELECT before A") instead of noticing the game's refusal: it never sees what it expected
  next to what happened.

## Rulings

- R1: Switching runs restarts the service (save, exit 4, the watchdog restarts into the new run),
  about 1 min off air. This is far simpler and safer than hot-swapping the emulator. Cost: a short
  stream gap per switch.
- R2: Games come from integration folders that contain `rom.sha`, under two roots: pimlo's
  `src/pimlo/games` (as a path, never imported) and stable-retro's bundled `data` dir. A game is
  playable when a ROM in `data_dir/roms` matches its SHA-1. Only `*-GameBoy` games are marked
  `supported`, because the button set is still the Game Boy's (`notebook.BUTTONS`); other consoles
  need a follow-up. Cost: other consoles are listed but greyed out.
- R3: Archive (move to `runs/.archive/`) rather than delete. It is reversible; the owner deletes by
  hand if wanted.
- R4: Votes are capped at 20, so a wrong belief can be voted out. Adding a near-duplicate (word
  Jaccard ≥ 0.6, same kind) counts as a vote instead of a new entry. Cost: two genuinely different
  but wordy-similar lessons merge.

## Frozen interfaces

### runs.py (Task 1)
```python
@dataclass(frozen=True)
class Game:
    id: str                 # integration folder name, e.g. "PokemonRed-GameBoy"
    integration_dir: Path   # folder containing rom.sha
    rom_path: Path | None   # matching ROM in roms_dir, None if absent
    supported: bool         # id ends with "-GameBoy" (R2)

@dataclass(frozen=True)
class Run:
    id: str; name: str; game: str; created: float; dir: Path

def list_games(roms_dir: Path, roots: list[Path]) -> list[Game]   # sorted: playable first, then by id
class RunStore:
    def __init__(self, data_dir: Path) -> None          # runs live in data_dir/"runs"; pointer file data_dir/"runs"/"current"
    def list(self) -> list[Run]                          # not archived, oldest first
    def get(self, run_id: str) -> Run                    # KeyError if unknown
    def create(self, game: str, name: str) -> Run        # id = f"{slug(name)[:24]}-{time.strftime('%Y%m%d-%H%M%S')}"; writes run.json
    def current(self) -> Run | None
    def set_current(self, run_id: str) -> None           # KeyError if unknown; atomic write
    def rename(self, run_id: str, name: str) -> Run
    def archive(self, run_id: str) -> None               # ValueError if it is the current run
    def migrate_legacy(self, legacy_dir: Path, game: str) -> Run | None
        # if legacy_dir exists and there are no runs yet: move it to runs/<new id> (name "First run"),
        # write run.json and make it current; otherwise None
```
`run.json` holds `{"id", "name", "game", "created"}`. Every write is atomic (temp file + `os.replace`).
Names are 1–60 printable chars (ValueError otherwise). Game ids are checked by the caller, not by
RunStore.

### Controller additions (admin ↔ service; Tasks 4 and 5)
```python
def list_runs(self) -> list[dict]       # [{"id","name","game","created","current": bool}]
def list_games(self) -> list[dict]      # [{"id","playable": bool (rom found), "supported": bool}]
def create_run(self, game: str, name: str) -> dict   # ValueError if game unknown/unplayable/unsupported or bad name
def switch_run(self, run_id: str) -> None            # KeyError unknown; saves, then restarts into it
def rename_run(self, run_id: str, name: str) -> None # KeyError / ValueError
def archive_run(self, run_id: str) -> None           # KeyError / ValueError (current)
```
`status()` gains `"run": {"id", "name", "game"}`.

Admin endpoints:
- `GET /runs`, `GET /games`;
- `POST /runs` with `{"game", "name", "switch": bool}`;
- `POST /runs/switch` with `{"id"}`, `POST /runs/rename` with `{"id", "name"}`,
  `POST /runs/archive` with `{"id"}`;
- errors: KeyError → 404, ValueError → 400, both as `{"error": str}`.

### Notebook (Task 2)
- New op `{"op": "edit", "id", "text", "evidence"}`: replaces the text and evidence, keeps the votes,
  and sets confirmed = now.
- New op `{"op": "merge", "ids": [≥2 existing ids of one kind], "text", "evidence"}`: the first id
  keeps the new text, its votes become min(sum of votes, 20), and the other ids are deleted.
- `add` with a near-duplicate of the same kind (Jaccard over lowercase word sets, using words of 3+
  letters, ≥ 0.6) creates nothing. Instead it counts as a vote +1 on the best match and returns the
  message `"add: already known as <id>; counted as a vote"`.
- Votes are capped at 20 (R4).
- A missing id in vote/forget/edit/merge gives the error
  `"<op>: no entry '<id>' (merged or dropped?); current ids: <up to 40 ids, comma-separated>"`.
- `def describe_op(op: dict) -> str` (module-level): a short human summary, at most 80 chars. Examples:
  - `"add lesson: <text…>"`
  - `"vote l3 +1"`
  - `"edit l3: <text…>"`
  - `"merge l3,l7 → l3"`
  - `"forget l3"`
  - `"goal: <text…>"`
  - `"routine <name>"`
  - `"name x = C0F3"`
  - `"fast: <question…>"`
  - `"clear fast"`
  - `"?"` for anything else.

### Slow brain (Task 3)
```python
@dataclass(frozen=True)
class Turn:
    thought: str
    buttons: list[str]        # e.g. ["A", "B+UP"]
    expect: str
    screen_changed: bool | None   # did the screen change between this look and the next? None = not known yet
    notebook: list[str]       # describe_op strings of the ops sent that turn
```
- `LookInput` gains `recent_turns: list[Turn] = field(default_factory=list)`; `SlowDecision` gains
  `expect: str = ""`.
- `SCHEMA` gains an optional `"expect": {"type": "string"}`.
- `parse` reads `expect` as a string; a non-string or missing value becomes "".
- `build_prompt` puts this section after the notebook, when `recent_turns` is non-empty (the last 6):
  ```
  Your recent turns (oldest first):
  - thought: <≤160 chars> | pressed: A, B+UP | expected: <≤120 chars or "-"> | screen changed after: yes/no/not yet | notebook: <joined or "-">
  ```

### Bot (Task 6)
- Keep `self._turns: deque[Turn]` (maxlen 6).
- In `_start_look`, before building the input: if the newest turn's `screen_changed` is None, replace
  it with `self._last_sig != self._last_look_sig` (the same value as `screen_changed` for this look).
  Then pass `recent_turns=list(self._turns)`.
- In `_finish_look`, after applying ops: append `Turn(d.thought, buttons, d.expect, None,
  [describe_op(o) for o in d.ops])`.
- The `look` event gains `expect` and `notebook_ops` (that list of strings).

---

### Task 1: runs.py
**Files:** create `src/pimlo/runs.py`, `tests/test_runs.py`. Only stdlib. Tests use tmp_path.
- [ ] Implement the frozen interface.
  - `list_games` walks each root recursively for `rom.sha` files. The first token of each file is the
    SHA-1. It hashes each file in `roms_dir` (non-recursive, skipping files over 64 MB) at most once
    per call. A duplicate id across roots keeps the first root's entry.
- [ ] Tests:
  - create/list/get/current/set_current/rename/archive (archiving the current run raises ValueError;
    an unknown id raises KeyError);
  - id format; bad names;
  - migrate_legacy moves the dir, sets current, and is a no-op the second time;
  - list_games with two fake integration dirs and one matching ROM gives playable/supported flags
    and the sort order;
  - every file write is atomic: there is no partial `run.json` (check with a monkeypatched
    `os.replace` that records calls).

### Task 2: notebook memory tools
**Files:** `src/pimlo/notebook.py`, `tests/test_notebook.py`. Implement the frozen Notebook items.
- [ ] Every new failure is a ValueError message through `apply()`, with no state change on failure.
  merge validates everything before mutating.
- [ ] Tests:
  - edit and merge, including the vote sum cap;
  - merge errors: fewer than 2 ids, mixed kinds, missing id;
  - dedupe-as-vote and its message;
  - a non-duplicate is still added;
  - vote cap;
  - the missing-id message lists current ids;
  - describe_op for every op kind plus junk input (never raises).

### Task 3: slow brain turns + brief
**Files:** `src/pimlo/slow_brain.py`, `src/pimlo/brief.py`, `tests/test_slow_brain.py`, `tests/test_brief.py`.
- [ ] Implement the frozen Slow brain items.
- [ ] In brief.py's player brief, insert these lines verbatim directly after the `{"op": "forget", ...}` line:
  `{"op": "edit", "id": "l3", "text": "...", "evidence": "..."} rewrites an entry you got partly wrong; it keeps its votes.`
  `{"op": "merge", "ids": ["l3", "l7"], "text": "...", "evidence": "..."} combines entries that say the same thing into the first one.`
- [ ] Append to the sentence ending "New entries start with 2 votes." (same line):
  ` Adding something you already know counts as a vote for it instead. Votes stop at 20, so a belief that keeps failing can always be voted out.`
- [ ] Replace the final reply line with exactly:
  `Reply in JSON with "thought" (one or two sentences), "presses", "expect" (what you expect the screen to show after your presses), and optionally "notebook" and "read". Your recent turns show what you expected and whether the screen changed; when something did not work, try something different and fix or vote down the notebook entry that misled you.`
- [ ] Tests:
  - the schema has `expect`; parse handles expect present, missing and non-string;
  - build_prompt shows the turns section with the exact format, limited to the last 6 and truncated;
  - no section when `recent_turns` is empty;
  - the brief contains the new lines;
  - the game-agnostic word test still passes.

### Task 4: admin + overlay for runs
**Files:** `src/pimlo/admin.py`, `src/pimlo/overlay.py`, `tests/test_admin.py`, `tests/test_overlay.py`.
- [ ] Admin: the endpoints in "Controller additions", with error mapping. Bodies keep the existing
  Content-Length limits and JSON checks.
- [ ] Page: a "Runs" panel.
  - A table of runs: name, game, created (local time), and the current one marked. Per row:
    Switch, Rename (prompt()) and Archive, each with confirm().
  - A "New run" form: a game `<select>` from /games (only playable+supported games enabled; others
    shown disabled with the reason "no ROM" or "console not supported yet"), a name input, a
    "switch now" checkbox, and a Create button.
  - After a switch, show "Switching — back in about a minute" and keep polling /status.
- [ ] Overlay: the RUN panel's first row is `run <name>`, from `run_dir/run.json` if present (reloaded
  when its mtime changes). It is an extra row; keep every existing row.
- [ ] Tests: each endpoint with a fake controller (success, 404, 400), the page contains the Runs
  panel, and the overlay reads run.json and survives it missing or malformed.

### Task 5: service runs + switching
**Files:** `src/pimlo/service.py`, `tests/test_service.py`. Depends on Task 1. Implements the
Controller additions.
- [ ] At start:
  - `store = RunStore(s.data_dir)` and `store.migrate_legacy(s.data_dir / "run", s.game)`;
  - `run = store.current()`, or if None `store.create(s.game, "First run")` made current;
  - `games = list_games(s.data_dir / "roms", [Path(pimlo.__file__).parent / "games", <stable_retro data dir>])`.
    The stable-retro dir is `Path(stable_retro.__file__).parent / "data"`; import stable_retro
    inside the function;
  - find the run's game; if it is missing or unplayable, log a clear error and exit 2;
  - `s = dataclasses.replace(s, game=run.game, rom_path=game.rom_path)`;
  - `build_parts(s, no_laya, integration_dir=game.integration_dir)`;
  - `run_dir = args.run_dir or run.dir`. With `--run-dir` given, runs are ignored (tests and dev).
- [ ] `switch_run(id)`: validate the id via `store.get`, `store.set_current(id)`, log the event
  `run_switch{from, to}`, set `self.exit_code = 4` and call `bot.stop()`. After `bot.run` returns,
  `main` exits with `exit_code`; the finally block still takes the final snapshot and stops the
  streamer.
- [ ] `create_run(game, name)` validates against list_games (playable and supported).
- [ ] `list_runs` and `list_games` return the dict shapes above.
- [ ] Tests:
  - fresh data dir: a "First run" is created and current;
  - legacy `run/` is migrated;
  - switch_run sets current and makes main exit 4 (fake emulator, port 0, `--no-stream --no-laya`;
    call switch via the controller in the `ready` hook);
  - create_run rejects an unknown or unsupported game.

### Task 6: bot turns
**Files:** `src/pimlo/bot.py`, `tests/test_bot.py`. Depends on Tasks 2 and 3. Implement "Bot" in the
frozen interfaces.
- [ ] Tests:
  - the second look's `recent_turns` has one Turn with screen_changed set and the notebook strings;
  - maxlen is 6;
  - the look event has `expect` and `notebook_ops`.

### Task 7: deploy and observe (controller)
- [ ] Push the branch and open a PR. Deploy to apple from the branch (`git checkout`, then
  `launchctl kickstart -k`), and check that the legacy run was migrated with nothing lost
  (notebook, snapshots).
- [ ] Use the admin page from hyperion to create a second run of the same game, switch to it (fresh
  start), then switch back. Verify the first run resumes from its snapshot with its notebook intact.
- [ ] Watch 30 min: whether duplicate adds, failed votes, cap drops, use of edit/merge, and repeated
  failed actions go down, compared with `docs/measurements/2026-11-mvp-live.md`. Record the
  results in `docs/measurements/2026-11-memory-tools.md`.
