# Evidence over belief: contradiction marks, entry hygiene, near-blank screens (2026-11-10)

## Question

Overnight runs showed notebook text winning over fresher evidence. In the TREATMENT bench, the
affordance line said "SELECT → nothing changed" while entries said SELECT confirms a selection,
and the model kept pressing SELECT.

Three candidates were checked against data:

1. contradiction marks (a note on an entry that the screen has contradicted),
2. entry hygiene (refusing junk notebook text),
3. a suspected blank-screen merge in the screen fingerprints.

## Data

- Night-bench TREATMENT run `first-run-20261110-024112` (affordances on), turn archive, about 754
  turns at analysis time.
- CONTROL run `first-run-20261110-003012` (affordances off), 1,866 turns.
- Both are under night-bench's scratchpad on hyperion.
- Live apple run `first-run-20261109-070832`: `screens.json` and `notebook.json` copied read-only,
  plus its history archive from `/Volumes/Data/pimlo/history/`.
- The analysis scripts were one-off scratchpad scripts. The replay script is committed:
  `docs/measurements/evidence_replay.py`.

## 1. Evidence is ignored, and more evidence means more pressing

TREATMENT turns where an entry names the button, and the button's single-press record on this
screen is only "nothing changed". SELECT was pressed alone.

| "nothing changed" count | SELECT pressed alone |
|---|---|
| 0-2 | 35/136 (26%) |
| 3-5 | 28/94 (30%) |
| 6-8 | 18/79 (23%) |
| 9-11 | 12/35 (34%) |
| 12+ | 60/73 (82%) |

The count grows because the model keeps pressing. The affordance line naming SELECT did not stop
it. That suggests priming: naming a button in the prompt may make a small model press it.

Contradiction-mark fire rate, if marks required N "nothing" presses and nothing else:

- N=3: 54% of turns (about 4 entries marked per firing turn).
- N=5: 41%.
- N=8: 30%.

Chosen: N=5 (`affordances.MARK_MIN`).

## 2. Entry hygiene: what the junk really is

- The brief's original patterns ("?", "wait", "let me", "maybe I should") hit 2 of 126 TREATMENT
  adds, edits and merges, and 9 of 630 CONTROL ones.
- 4 of the 9 CONTROL hits were false. "A then wait, then SELECT" uses wait as the press verb. So the
  rule now refuses only a sentence-initial "wait" followed by punctuation.
- A 140-character cap would refuse 58/126 (46%) of TREATMENT texts and 205/630 (33%) of CONTROL
  texts, mostly real facts. Median text length was 140 and 127 characters; p90 was 207 and 177.
  So there is no cap.
- The real junk:
  - The render prefix copied into the text ("p6 [2] White room…"): 11/126 (9%) TREATMENT,
    94/630 (15%) CONTROL.
  - Bare identifiers as text ("p2_cabinet_x_minus_1_y_plus_0"), and snake_case ids inside text:
    14/126 TREATMENT.
  - The "Wait — notebook says… Let me re-read" in entry l26 was in the evidence field. So evidence
    is checked too.
- Now: the prefix is stripped with a note. A one-word text is refused. Thinking aloud is refused in
  text and evidence. Text inside quotes is ignored, because on-screen text may hold a "?".

## 3. Near-blank screens merged into one

- The fingerprint is a 9x8 difference hash: one bit per horizontal neighbour pair, set when the
  right cell is brighter.
- Flat white or black screens, letterbox transitions (black bands above and below white), and real
  screens with horizontal stripes and a dark right half have almost no left-to-right brightness
  rise. So they hash to 0 or to a few bits.
- Any fingerprint within 4 bits of a stored 0 matched it.
- Live `screens.json`: bucket 0 had 777 of 2,748 visits.
- Bench: 11/754 (TREATMENT) and 21/1,867 (CONTROL).
- In the live archive, real room positions hashed to 3-4 bits (for example 0000401000002000 and
  0040000040300000), within reach of bucket 0.
- One exact frame of 123.9 grey-level standard deviation (a letterbox) hashed to exactly 0. So a
  pixel-variance test would not catch it.
- Fix: a fingerprint with at most 4 bits set matches only an identical fingerprint. A stored
  near-blank key matches only an identical one (`screens.nearest`). File formats are unchanged.
- A larger hash (128, 256 or 512 bits) changed screen counts on the archived frames by under 15%,
  and would reset screen memory. So it was not used.
- This is not the cause of the live "vending machines for hours". That run's busiest bucket in the
  archive window (396 visits) held 3 near-identical frames, so the bot really stood at one spot.

## 4. Replay: marks vs untried-first wording

Results (30 records, 90 calls, 0 errors):

| Variant | Pressed a failed button alone | In any press | Median latency |
|---|---|---|---|
| a: archived prompt | 15/30 (50%) | 15/30 (50%) | 3.7 s |
| b: contradiction marks | 15/30 (50%) | 17/30 (57%) | 5.0 s |
| c: untried-first wording | 19/30 (63%) | 19/30 (63%) | 4.1 s |
| archived answers (same records) | 14/30 (47%) | 15/30 (50%) | - |

- Variant a matches what the bot actually did on those turns (50% vs 47%), so the replay reproduces the baseline.
- Marks did not help. Against a, record by record: 6 records pressed the failed button only with marks and 6 only without (sign test p = 1.0).
- Untried-first wording did not help and leaned the wrong way: 9 records pressed the failed button only with it and 5 only without (p = 0.42, not significant at n = 30). By button: SELECT was the failed button on 19 records, pressed alone on 11 (a), 12 (b) and 16 (c) of them.
- So removing the failed button's name from the affordance line did not reduce pressing it. The priming worry is not supported here. What is left naming SELECT is the notebook entries themselves, which is consistent with notebook text winning over evidence.
- Decision: both switches stay default off. Not tried: a mechanical belief update, for example an automatic down-vote of an entry whose named button is contradicted on the current screen, instead of a prompt nudge. It would need the owner's approval.

Replay log: kept outside the repo (scratchpad `replay.jsonl`, 90 lines). Rerun with the commands in Rerun.

Method: 30 archived TREATMENT turns where a button was contradicted (single-press "nothing changed"
at least 5 times, and nothing else), and an entry named it. The turns are evenly spaced in time.
Each is replayed 3 times to the 9B (ternary-bonsai-2-9b, thinking off) on aspen:

- a: the archived prompt.
- b: with contradiction marks and the brief's mark sentence.
- c: with the affordance line in untried-first wording.

Variant order rotates per record. Calls are 20 s apart, at most 90. The run stops if a call takes
more than twice the live bot's median turn latency, or after 2 errors in a row.

Metric: share of answers that press a contradicted button alone, or in any press. Run 2026-11-10 06:46-07:22 local, with night-bench's ARM4 arm sharing aspen and the live bot paused; no call errored or took over 20 s (slowest 10.8 s).

Limitation: the archive shows at most 8 press sets per screen. So the replay can only see
contradictions among the shown rows. Variant c's "changed nothing" count covers the shown rows only.

## Rerun

```
uv run python docs/measurements/evidence_replay.py selftest
uv run python docs/measurements/evidence_replay.py select <TREATMENT run dir> --n 30
uv run python docs/measurements/evidence_replay.py run <TREATMENT run dir> --n 30 --gap 20 --max-calls 90 --pause-latency 20 --pause-s 120 --max-latency 180 --log <log.jsonl>
uv run python docs/measurements/evidence_replay.py summarize <log.jsonl> --run <TREATMENT run dir>
```

## Switches

`contradiction_marks` and `affordance_untried_first`, both default off, are on the admin page under
run settings.

Replay result: no benefit from either (section 4), so both stay off.
