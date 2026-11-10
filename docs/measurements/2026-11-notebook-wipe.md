# Notebook wipe at 1:20 in the 9B facts bench (2026-11-10)

Run `9b-facts-2h-bench-20261110-122605` (slow `ternary-bonsai-2-9b`, escalation
`google/gemma-4-26b-a4b-qat`) lost most of its notebook twice: 24 entries at 0:50 fell to 10 by 0:55, and
13 at 1:15 fell to 2 at 1:20. This note says what removed them.

## Answer

No harness bug. Every removal was an op the model sent, applied exactly as the brief describes. A replay of
all 2,335 archived answers through the current `Notebook` class reproduces the run's 7 cap drops and its
final saved notebook entry for entry.

The two collapses come from three things working together:

1. **The stuck line asks for deletions.** On a stuck turn the prompt says: "The goal and notebook entries
   you followed in your recent turns got you here: vote them down or forget them." (`prompts.py`,
   `turn_stuck`; fix A4 from `2026-11-stuck-analysis.md`, owner-approved). The escalation model runs on
   exactly these turns. Three times it took the line as "delete the notebook":
   - turn 946 (0:54:07): sixteen `{"op": "vote", "id": …, "delta": -1}` ops, one per place entry. 14
     entries were deleted. Thought: "Testing movement directions from (4,4) to find the path to the
     top-left furniture."
   - turn 1385 (1:19:13): `goal` plus seven `{"op": "forget", "id": …}`, one for every place entry; 7 of 8
     entries deleted. Thought: "Testing UP to see if I can move north into the open area." This is the
     "1:20" wipe.
   - turn 1539 (1:27:18): nine forgets, every entry plus the goal (`"g1"`, refused); all 8 entries deleted.
     Thought: "I am stuck on a black screen."
2. **Almost every entry is one vote from deletion.** New entries start at 2 votes. Over the run, of
   the entries shown in prompts, 64% were at 1 vote, 35% at 2 and 1% at 3. The bot almost never votes
   up: 342 -1 votes against 24 +1 (slow model 302 against 24, escalation model 40 against 0). Stuck
   escalations halve votes (`halve_votes`, at least 1): 17 halvings acted and lowered 64 entries, nearly
   all from 2 to 1. Of the run's 161 removals, 50 were entries that a halving had brought to 1. So a
   "vote it down" works the same as "forget it".
3. **The slow model drips the rest away.** Between the two wipes the 9B voted out entries one at a time
   (110 voted out by the slow model over the run). In 1:15–1:20, five single -1 votes (four by the 9B,
   one by gemma) each deleted an entry before turn 1385 removed 7 more.

Classification: (b), the model deliberately clearing its notebook with tools the brief allows. The
harness prompts it on stuck turns, and the vote balance means every -1 deletes.

What was lost was mostly low-value. Turn 946 deleted, among others, seven place entries that put the same
laptop at seven different cells ((5,3), (0,2), (3,2), (2,1), (2,0), (2,5), (2,4)). The notebook grew
back to 21 entries by 2:00 and 27 by 2:10.

## What changed (2026-11-10)

- The stuck line (`turn_stuck`, same id, so overrides still load) now asks for an audit of the one or two
  entries the bot relied on, says to leave every other entry as it is, and states that one -1 deletes an
  entry at [1].
- Run setting `show_removed` (default off): under the notebook, the turn prompt lists the last 5 entries
  that left it, newest first, with how and when, so the bot can see what it lost and add it again.
- Run setting `halve_keeps_start` (default off): a stuck halving never lowers an entry below the 2 votes it
  started with, so it wears down only votes an entry earned.
- Not done: holding back a turn that would delete many entries until the bot confirms. It would in practice
  block a deliberate choice, since the turn after a stuck escalation usually goes to the slow model.

Neither switch has been measured on a bench yet.

## Earlier runs

Turns whose ops removed at least 5 entries, read from the archived prompts (`notebook_wipe_scan.py`):

| Run | Turns | Stuck-line turns | Mass removals | Model, entries removed |
|---|---|---|---|---|
| 9B facts bench (this run) | 2,335 | 128 | 3 | gemma: 14 of 23, 7 of 8, 8 of 8 |
| `first-run-20261109-070832` (live) | 3,058 | 224 | 3 | gemma: 6 of 14, 7 of 7, 6 of 6 (all forgets) |
| night-bench ARM3 | 2,008 | 135 | 1 | gemma: 6 of 15 |
| gemma 2h bench (gemma is the slow model) | 2,446 | 126 | 0 | — |
| night-bench control, treatment, ARM4 | 1,866, 2,086, 610 | 131, 145, 32 | 0 | — |

Every mass removal was by the escalation model on a stuck-line turn. All of these runs showed the same
stuck line. Control and treatment have none only because their escalation replies never applied a
notebook op: none of their 117 stuck escalations had a `notebook` key. Gemma misspelled it ("notebook_op",
"notebook-op", …), the schema bug fixed before ARM3 (AGENTS.md, Response schema keys). Since that fix,
gemma's stuck audits really change the notebook. Gemma as the slow model (gemma 2h bench, 46 stuck
escalations, 20 -1 votes, no forgets) had none, so the pattern is gemma called in on a stuck turn, facing
a notebook the 9B wrote and kept at 1-2 votes, with a line telling it to delete.

## Measurement limits

- The scan counts a removal from what the prompt showed (a forget of a shown id, a -1 on an id shown at 1
  vote, each extra id of a merge). It does not replay, so it works for runs made with older code, but it
  misses cap drops. The replay covers this run only.
- The replay calls `halve_votes` on every `escalate` event without `reason: operator`. That matches
  `bot.py`, where halving happens only on stuck escalations. It is checked by the matching cap drops and
  final notebook.
- Whether the deleted entries were true was judged by reading them, not measured.

## How to rerun

```
RUN=9b-facts-2h-bench-20261110-122605
D=<scratch dir>; mkdir -p $D/hist
ssh apple "cd ~/.local/share/pimlo/runs/$RUN && tar cf - events.jsonl notebook.json" | tar xf - -C $D
ssh apple "cd /Volumes/Data/pimlo/history/$RUN && tar cf - ." | tar xf - -C $D/hist
(cd $D/hist && for f in turns-*.jsonl*; do case $f in *.gz) gzcat $f;; *) cat $f;; esac; done) > $D/turns.jsonl
uv run python docs/measurements/notebook_wipe.py $D/events.jsonl $D/turns.jsonl $D/notebook.json \
    --from 0:50 --to 1:30 --turns
uv run python docs/measurements/notebook_wipe_scan.py $D/hist <other runs' history dirs>
```

The other runs' history dirs: apple `/Volumes/Data/pimlo/history/<run id>/` for the live and gemma runs,
and night-bench's scratch `bench-{control,treatment,ARM3,ARM4}-data/runs/*/history` on hyperion.
