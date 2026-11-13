# Learning aids: the three offline tests (2026-11-12)

Phase 1 of the learning-aids stream. The owner's ruling on `2026-11-learning-loop.md` section 4: "test all three
offline", then build the directions that pass behind switches that are off by default. This file holds the tests,
their pass bars as section 4 wrote them, and the results. No product code changed in phase 1. Scripts are in
`docs/measurements/2026-11-learning-aids/`; commands to rerun are at the end.

## Result

| Direction | Test | Bar | Gemma 4 26B | Haiku 5.5 | Verdict |
|---|---|---|---|---|---|
| D1 credit | simulation (a): barren share falls by half | pooled 0.173 recorded | P1 0.000 (by construction), P2 0.023 | | pass |
| D1 credit | simulation (b): kept 50 turns after a new screen ≥ 90% | pooled 0.899 recorded | P1 0.987 (378 / 383), P2 0.990 | | pass |
| D1 credit | `uses` replay: ≥ 90% of replies name an existing id | | 30 / 40 (75%) | 22 / 40 (55%) | **fail** |
| D2 `now` | copy misreads at most half of base | | 2 → 1 | 0 → 0 | pass (degenerate) |
| D2 `now` | correct name reads not below base | | 1 → 2 | 6 → 6 | pass |
| D3 enum | filled ≥ 95% | | 40 / 40 | 40 / 40 | pass |
| D3 enum | accuracy ≥ commonest-outcome guess + 15 points | baseline 42.5% | 25.0% (−17.5) | 27.5% (−15.0) | **fail** |

**D1 fails as written** (its second step), **D2 passes as written but on almost no signal**, **D3 fails clearly.**

Decision (coordinator, 2026-11-12, under the owner's ruling): build D2 only, as the run setting `screen_now`, off by
default. D1 and D3 are not built. Three things to read before relying on these numbers:

- **D1's bar (a) is not evidence.** It passes by construction: the same count (10 uses without a new screen)
  defines "barren" and triggers deletion, so the simulated notebook can never hold a barren entry.
- **D1 has costs the bars do not measure:** the notebook grows about 3 times (6.7 to 19.7 entries a turn), and 27%
  of the recorded new-screen events (128 of 470) relied on an entry the policy had already deleted.
- **D2's pass rests on 8 prompts with one sample each**, and replies that typed a wrong letter rose (Haiku 1 to 2,
  Gemma 2 to 5). It must be benched before anyone turns it on.

- **D1.** The simulated policy meets both bars, but (a) is met by construction: an entry starting at 2 votes that
  never precedes a new screen is deleted at its 10th use, the same count that defines "barren". Two costs the bars
  do not see: under P1 the notebook holds about three times as many entries (pooled 6.7 → 19.7 per turn, 1,419 →
  3,985 characters), because unused entries are no longer voted out and leave only through the cap; and 128 of the
  470 recorded new-screen events (27%; 32 of 108 entries) relied on an entry that P1 had already deleted, 110 of
  them by credit. The `uses` replay fails: both models fill the field every time and almost never invent an id
  (Gemma 0, Haiku 1), but they leave it empty in 10 and 17 of 40 replies. The empties look honest: in 9 of
  Gemma's 10 and 15 of Haiku's 17 the reply's thought names no entry and shares no 4-word run with one. The bar
  assumed nearly every turn relies on an entry; these models say most do not.
- **D2.** The bar compares copy misreads, and there were almost none to remove: Haiku copied the stale note 0 times
  in base, Gemma twice (both cursor). Name reads did not fall. Not in the bar but worth knowing: replies that typed a
  wrong letter rose from 1 to 2 (Haiku) and 2 to 5 (Gemma). One sample per prompt on 8 prompts: this neither shows
  that the slot helps nor rules out that it hurts.
- **D3.** Both models answer "changed" in 39 or 40 of 40 replies, whatever happens; accuracy is below always guessing
  the commonest outcome ("seen"). On the subset whose presses match the recorded ones (where the recorded outcome
  is really the outcome of the model's presses) it is still below: Gemma 26.7% against 33.3% (n 15), Haiku 28.6%
  against 35.7% (n 14).

Spend: **$0.064** of the $3.00 cap (Haiku 96 calls); Gemma 96 calls on aspen, already loaded by someone else, no
model loaded or unloaded. No errors.

## Method (fixed before any result was seen)

Data: the copies the learning-loop stream took read-only from apple (run folders, history archives, and the
per-turn tables `out/<run>.turns.jsonl` made by `2026-11-learning-loop/extract.py`). Outcome of a turn, as in
`entry_outcomes.py`: the screen at the start of the next turn is *new* (a fingerprint cluster never seen in the
run), *seen* (another known cluster), *changed* (same cluster, pixels differ) or *unchanged* (identical pixels).
The product measures the same four in `affordances.outcome` (new / other / changed / nothing).

### D1: harness credit assignment (`credit_sim.py`, no model calls)

The policy simulated, fixed before running:

- An entry starts at 2 votes. When a play turn relies on it (stand-in for `uses`: the thought names its id or
  shares a 4-word sequence with its text, as in `entry_outcomes.py`) and the next screen is new, it gains 2 votes
  (cap 20). Every 5 turns that rely on it without a new screen since its last gain cost 1 vote. At 0 it is deleted.
- **P1 (the variant to build):** the model's vote operations are ignored. **P2 (sensitivity):** they are applied
  as well.
- The model's adds, edits, forgets and merges are replayed as recorded (an entry the run removed by forget, merge
  or an unknown cause is removed at the same turn; one it voted out or dropped for space is not, because in the
  simulation those decisions belong to the policy and the cap). An entry the simulation removed never comes back.
- The cap is applied as `Notebook.enforce_cap` does: 6,000 characters, the 5 newest protected, then lowest votes
  and least recently confirmed first.
- Stuck halving is not simulated: under this policy votes come from measured outcomes, and halving exists because
  model votes did not track them.

Pass bars (section 4): (a) the mean share of prompt-notebook entries that are barren at a play turn (relied on in
10 or more earlier turns, none followed by a new screen) falls by at least half against the recorded run; (b) at
least 90% of entries relied on just before a new screen are still in the notebook 50 turns later. Checked per run
and pooled over the four runs.

Then a replay with a `uses` field: 40 recorded prompts (10 from each run, spread evenly over play turns with a
non-empty notebook, a known outcome, no operator message, one image), the vote line of the brief replaced by the
policy's sentence, `uses` added to the reply line and the schema as a required list of strings. Pass: at least 90%
of replies name an id that exists in that prompt's notebook.

### D2: a `now` slot (`now_replay.py`)

The 8 player-name prompts of the input-effects replay (records 84, 88, 92, 96, 100, 104, 110, 116 of
`qwen3-8-flash-next-20261112-120814`). In every one the notebook entry p5 states a name and cursor that no longer
match the screen. Variant `now`: the state sentences of p5 ("Name field shows ...", "Cursor ...", "UPPER CASE
mode", "(Screen shows ...)") move out of the entry into a paragraph "Your read of the previous screen, before your
last presses: ..." just above the notebook; the rest of p5 (its rules) stays. The brief gets one sentence about
`now`, the reply line and schema a required string `now`. Base: the archived prompt. Both on Gemma 4 26B and Haiku
5.5, plain schema (their profiles' form). Scored with `input_effects_score.analyse` (name and cursor claimed in
the thought against the true screen). A *copy misread* is a wrong name or cursor claim equal to p5's stale value.
Pass, per model: copy misreads in `now` at most half of `base`, and correct name reads in `now` not below `base`
("7 of 8 now" in section 4 was bt0's Qwen; for Gemma and Haiku the comparison is each model's own base).

### D3: scorable predictions (`ud_replay.py`)

The same 40 prompts as the `uses` replay, with a required enum `expect_outcome` (`unchanged` | `changed` | `seen`
| `new`), one brief sentence after "Judge a turn by your expect", and the reply line. Scored against the recorded
outcome. Pass: filled in at least 95% of replies, and accuracy at least 15 points above always guessing the
commonest outcome among those cases.

## Detail

### D1 simulation (`results/credit_sim.md` has every table)

| Run | Barren share: recorded / P1 / P2 | Kept 50 turns later: recorded / P1 / P2 | Entries per turn: recorded / P1 / P2 | Recorded new-screen events whose entry P1 had deleted |
|---|---|---|---|---|
| 2026-11-11 Pokémon | 0.169 / 0.000 / 0.071 | 9/11 / 2/2 / 5/5 | 4.2 / 24.0 / 4.7 | 9 of 11 |
| Phantasy Star II | 0.212 / 0.000 / 0.004 | 149/186 / 157/162 / 150/154 | 6.2 / 19.1 / 14.2 | 54 of 186 |
| Ornith pure | 0.119 / 0.000 / 0.000 | 131/139 / 99/99 / 115/115 | 11.8 / 17.2 / 15.2 | 57 of 141 |
| Qwen Flash 1,015 turns | 0.012 / 0.000 / 0.000 | 128/128 / 120/120 / 120/120 | 9.0 / 8.1 / 8.1 | 8 of 132 |

Removals under P1: by credit 62, 103, 24, 1; by the cap 0, 165, 31, 0. The recorded notebook itself misses bar (b)
pooled (0.899).

### D3 confusion (recorded outcome → predicted)

Gemma: changed→changed 10, new→changed 6, seen→changed 16, seen→unchanged 1, unchanged→changed 7. Haiku:
changed→changed 10, new→changed 6, seen→changed 17, unchanged→changed 6, unchanged→unchanged 1.

## Measured, inferred, not checked

- **Measured:** every count above.
- **Inferred:** that the empty `uses` lists are honest (from the reply's own thought, by the same id / 4-word rule
  the simulation uses); that the simulation's notebook growth would hold live (the recorded thoughts were written
  against the recorded notebook, not the simulated one).
- **Not checked:** how a model behaves once its notebook is run by credit (a closed-loop effect no recorded data
  can show); replays are one sample per case.

## Commands

`$OLD` is the learning-loop stream's scratch folder (copies of the runs, `out/<run>.turns.jsonl`, `out/episode.jsonl`;
see `2026-11-learning-loop.md` Commands to recreate it); `$M` is any output folder.

    uv run python docs/measurements/2026-11-learning-aids/credit_sim.py --selftest
    uv run python docs/measurements/2026-11-learning-aids/credit_sim.py --scr $OLD --out-json $M/credit_sim.json --out-md $M/credit_sim.md
    uv run python docs/measurements/2026-11-learning-aids/ud_replay.py build --scr $OLD --out $M/ud_cases.jsonl
    uv run python docs/measurements/2026-11-learning-aids/now_replay.py build --hist $OLD/hist/qwen3-8-flash-next-20261112-120814 --out $M/now_cases.jsonl
    # Gemma, from hyperion against aspen's loaded instance (refuses unless loaded; never loads or unloads):
    uv run python docs/measurements/2026-11-learning-loop/replay.py call --cases $M/ud_cases.jsonl --log $M/ud_gemma.jsonl --model google/gemma-4-26b-a4b-qat --gap 1
    uv run python docs/measurements/2026-11-learning-loop/replay.py call --cases $M/now_cases.jsonl --log $M/now_gemma.jsonl --model google/gemma-4-26b-a4b-qat --gap 1
    # Haiku, on apple in a mktemp folder holding replay.py, entry_outcomes.py, extract.py, metrics.py and the cases
    # (the product's venv reads the key through pimlo.config.secret; the folder is deleted afterwards):
    ~/code/pimlo/.venv/bin/python replay.py call --cases ud_cases.jsonl --log ud_haiku.jsonl --model anthropic/claude-haiku-5.5 --budget-usd 0.40 --gap 1
    ~/code/pimlo/.venv/bin/python replay.py call --cases now_cases.jsonl --log now_haiku.jsonl --model anthropic/claude-haiku-5.5 --budget-usd 0.20 --gap 1
    cat $M/ud_gemma.jsonl $M/ud_haiku.jsonl > $M/ud_log.jsonl; cat $M/now_gemma.jsonl $M/now_haiku.jsonl > $M/now_log.jsonl
    uv run python docs/measurements/2026-11-learning-aids/ud_replay.py score-uses --cases $M/ud_cases.jsonl --log $M/ud_log.jsonl --out $M/ud_uses_score.json
    uv run python docs/measurements/2026-11-learning-aids/ud_replay.py score-outcome --cases $M/ud_cases.jsonl --log $M/ud_log.jsonl --out $M/ud_outcome_score.json
    uv run python docs/measurements/2026-11-learning-aids/now_replay.py score --hist $OLD/hist/qwen3-8-flash-next-20261112-120814 --episode $OLD/out/episode.jsonl --cases $M/now_cases.jsonl --log $M/now_log.jsonl --out $M/now_score.json

Reply logs and scores are in `docs/measurements/2026-11-learning-aids/results/`.
