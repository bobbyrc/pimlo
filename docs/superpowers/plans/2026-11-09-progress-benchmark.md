# Plan: progress benchmark (stream `progress-benchmark`)

Goal: measure real game progress per run (time, looks, presses, steps, location, areas, badges,
key enemies, party, Pokédex, money) live and offline, and compare runs. The model never sees any
of it (owner rule 1).

## Rulings

- **R1 — how game code reaches the collector.** The game declares its progress probe in its
  integration folder: `<integration_dir>/progress_probe.json` = `{"module": "<python module>"}`.
  The generic collector loads that module by the name read from the file (like a plugin entry
  point). Product code never names a game module, so `tests/test_no_game_knowledge.py` stays
  strict. — why: every entry point (bot, service) is a product module; this is the only in-process
  route with no game name in product code, and it needs no extra process on apple. — cost if wrong:
  replace `load_probe` with a sidecar process that reads a RAM dump (about half a day; file format
  unchanged).
- **R2 — service wiring waits for phase 2.** `bot.main` wires the probe now; `service.py` (owned
  by PR #11 until it merges) passes `progress_probe=` in phase 2. Without it the service still
  records the generic totals. — cost if wrong: none; one line.
- **R3 — runs that predate the collector** get milestones from their saved snapshots (only the
  newest 3 are kept, 5 min apart). A milestone first seen in a snapshot is reported as "≤" that
  snapshot's looks and wall time (an upper bound).
- **R4 — emulated time before the collector** is estimated as wall time (the service runs in real
  time) and flagged `emulated_estimated: true`.
- **R5 — steps** = changes of the probe's `position`, sampled every 8 frames. A walking step takes
  16 frames; cycling (8 frames) can undercount.
- **R6 — ROM test fixtures** are gzip copies of two apple snapshots (`.state.gz` sidesteps the
  `*.state` gitignore rule). Save states in tests are allowed (AGENTS rule 5).
- **R7 — `data.json` play-clock variables are one byte off** (`game_time_hours` at 0xDA40; pret's
  symbols put `wPlayTimeHours` at 0xDA41). Nothing reads them; not fixed here, reported.

Reference: pret/pokered at commit `0dbf95cd12f5b1511c62ce69efe283000f780a8f` (constants) and the
`symbols` branch commit `bd77855a9f6407f47d61d94c5eefff7ac83c05a5` (`pokered.sym`, addresses).

## Frozen interface 1 — the game probe module

`src/pimlo/games/pokemon_red/progress.py` exports exactly:

```python
CATALOG: list[dict]   # [{"id": str, "label": str, "kind": "story"|"area"|"badge"|"enemy"}], game order
def probe(memory: Mapping[int, int]) -> dict: ...
```

`memory` maps address -> byte for 0xC000-0xDFFF and 0xFF80-0xFFFE (`pimlo.memory.REGIONS`). The
probe is pure and stateless. It returns (all JSON-serialisable):

```python
{
  "state": {...},                       # game-defined, see below
  "display": [{"key": str, "label": str, "value": str}, ...],
  "position": [map_id, x, y],           # list[int]
  "area": {"id": str, "label": str},    # current map: id = str(map_id), label = map name
  "phase": str,                         # "overworld" | "wild_battle" | "trainer_battle" | "blacked_out" | "unknown"
  "reached": [str, ...],                # ids from CATALOG reached in this state
}
```

## Frozen interface 2 — the collector (`src/pimlo/progress.py`)

```python
PROGRESS_FILE = "progress.json"; HISTORY_FILE = "progress.jsonl"; PROBE_DECL = "progress_probe.json"
VERSION = 1; PROBE_EVERY_FRAMES = 8; WRITE_EVERY_S = 10.0; SAMPLE_EVERY_S = 60.0

@dataclass(frozen=True)
class Probe:
    fn: Callable[[Mapping[int, int]], dict]
    catalog: list[dict]

@dataclass
class Counts:
    looks: int = 0; look_failures: int = 0; escalations: int = 0; presses: int = 0
    fast_presses: int = 0; stuck: int = 0; sessions: int = 0; wall_s: float = 0.0

def read_events(run_dir: Path) -> Iterator[dict]   # events.jsonl.1 then events.jsonl; bad lines skipped
def count_events(events: Iterable[dict]) -> Counts
def load_probe(integration_dir: Path | None) -> Probe | None

class ProgressCollector:
    def __init__(self, run_dir: Path, probe: Probe | None,
                 on_error: Callable[[str], None] = lambda msg: None, clock=time.time): ...
    def on_event(self, kind: str, fields: dict) -> None
    def observe(self, frame_no: int, memory: Mapping[int, int]) -> None
    def flush(self) -> None
```

## Frozen interface 3 — the per-run files (consumed by admin panel, overlay, benchmark)

`runs/<id>/progress.json` — one JSON object, rewritten atomically (temp file + `os.replace`) at
most every 10 s wall time while the bot plays, at once when a milestone is first reached, and at
exit. `runs/<id>/progress.jsonl` — appended, one sample per line, every 60 s wall time and at each
first milestone. Field list and reader rules: see the `ask` sent to the coordinator (copied into
`docs/measurements/2026-11-progress-benchmark.md`).

## Units

| Unit | Files | Depends on |
|---|---|---|
| A game probe | `src/pimlo/games/pokemon_red/{progress,tables,gen_tables}.py`, `integration/PokemonRed-GameBoy/progress_probe.json`, `tests/games/pokemon_red/test_progress.py`, `tests/games/pokemon_red/data/*.state.gz` | interface 1 |
| B collector + bot wiring | `src/pimlo/progress.py`, `src/pimlo/bot.py`, `tests/test_progress.py`, `tests/test_bot.py` | interfaces 1-3 |
| C benchmark CLI | `src/pimlo/benchmark.py`, `tests/test_benchmark.py` | B |
| D measurement doc | `docs/measurements/2026-11-progress-benchmark.md` | A, B, C |
| Phase 2 admin panel | `admin.py`, `admin_static/**`, `service.py`, tests | PR #11 merged, design approved |
