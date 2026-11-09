# Turn prompt: evidence rules, no dedupe votes (2026-11-09)

The turn prompt is the text the slow brain gets on every look. This change does three things:
it teaches the model what counts as evidence, it stops duplicate notebook adds from counting as
votes, and it moves the fixed prompt texts into a registry so they can be overridden on disk.

## What changed

- **Prompt registry** (`src/pimlo/prompts.py`). Every fixed prompt text has an id and can be
  overridden from `<data_dir>/prompts/<id>.txt`. Each look writes `runs/<id>/last_prompt.json`.
  Commit 9c2af36 is behaviour-neutral: a golden test checks it against main.
- **Notebook** (commit bb0918b). A duplicate add is rejected and no longer counts as a vote.
- **Player brief** (commit bb0918b). A new EVIDENCE section says:
  - Screen changes and memory diffs come with any movement or animation, so they are not
    evidence by themselves.
  - Judge a turn by its "expect" field.
  - Test one change at a time, repeat it, do the opposite, and try the slow version before
    believing speed matters.
  - Vote only when you relied on an entry and what you expected happened.
  - The game may ignore presses while it is busy.
  - How to learn one byte: a single press per turn, then the opposite. When a fast question is
    worth using.
  - The closing line asks the model to vote only on what this screen shows.

## Diagnosis

From the live run `first-run-20261109-070832`, before the change.

- Over the last 2,110 looks there were 1,667 add ops, 344 explicit vote+ and 1,320 vote-.
  But 632 of the adds were duplicates, and each one counted as +1.
- So re-adding, not explicit voting, supplied most of the up-votes. The model re-wrote
  "Fast RIGHT+UP hold4 wait0 then DOWN/LEFT … activates …" every time it repeated the pattern.
  About ten variants stayed at or near the 20-vote cap while the model voted them down one at a
  time.
- The evidence fields cite "memory shifts observed" and "screen updated" as proof. Both change on
  any movement, so they prove nothing about a specific pattern. Two live entries:
  - l617 [20] "Rapid alternating RIGHT+UP hold4 wait0 then DOWN/LEFT holds activates
    monitor/plant cluster at p5/p65…" with evidence "Memory shifts observed (0xC1AA: 160→176,
    etc.); screen updated but robot not collected yet."
  - l316 [17] "Rapid alternating RIGHT+UP hold4 wait0 then DOWN+LEFT hold8 is required for
    exploration. Slow movements do not trigger necessary memory shifts or visual updates."
- Laya (the small fast model that answers the notebook's fast question, a text question filled with named memory byte values, many times a second): zero name or
  fast ops in all looks of the run. A fast question needs a named byte, and the brief never told
  the model that the memory diff mixes every press made in the turn.

## Method

Two 16-minute windows on apple. Each window ran on a fresh run of the same game from the same
start state. Screenshots (`look.png`) and admin `/status` were taken every 2 minutes. Then the
script below was run over each run's `events.jsonl`. Same models (ternary-bonsai-2-9b, escalation
ternary-bonsai-2-27b), same machine, back to back.

- **Baseline:** run `tp-baseline-20261109-113039` at commit 9c2af36. This is main's prompts and
  notebook, plus the registry and a `screen_changed` field on `look_start`, so both windows report
  the same metrics (ruling R-tp1, approved by the coordinator).
- **Branch:** run `tp-branch-20261109-114732` at commit c33e433.

Commands to rerun, on apple, once per run:

```
R=~/.local/share/pimlo/runs/<run-id>
python3 docs/measurements/turn_prompt_metrics.py $R/events.jsonl --notebook $R/notebook.json \
  --status-start <screens_seen at window start> --status-end <screens_seen at window end>
```

`screens_seen` comes from `curl -s localhost:8787/status` on apple at the start and end of the
window. Self-check: `python3 docs/measurements/turn_prompt_metrics.py --selftest`.

Metric definitions (from the script's module docstring):

- **window:** start, end, and how many minutes of events the window actually covers.
- **looks:** count of "look" events, plus look_failed and escalate counts.
- **per look:** mean and median prompt tokens, mean and median latency, mean completion tokens.
- **notebook ops:** adds by kind, vote+, vote-, forget, edit, merge, goal, routine, name, fast,
  clear_fast, and adds per look.
- **duplicates:** problems containing "already known as" (rejected duplicate adds).
- **add errors:** problems starting "add:" that are not duplicates.
- **evicted by cap:** total ids in notebook_drop events.
- **share_voted_down:** vote- / max(1, accepted adds), where accepted = adds - duplicates - add
  errors.
- **Laya use:** name ops, fast ops, fast events, handback events and their reasons.
- **progress:** stuck count; screen_changed rate over look_start events that carry the field;
  distinct screens = --status-end - --status-start (admin /status screens_seen).
- **notebook:** with --notebook, entry counts by kind, entries with votes >= 5, named, fast.
- **examples:** up to 8 evenly spread add-op texts from the window.

## Results

| Metric | Baseline | Branch |
|---|---|---|
| Looks | 155 | 180 |
| Look latency, mean (median) | 5.94 s (5.78 s) | 5.12 s (4.89 s) |
| Prompt tokens, mean (median) | 3,630 (3,612) | 3,596 (3,689) |
| Completion tokens, mean | 252 | 208 |
| Adds (belief / lesson / place) | 90 (2 / 79 / 9) | 94 (15 / 67 / 12) |
| Adds per look | 0.58 | 0.52 |
| Duplicate adds (each +1 vote) | 16 | 20 (no vote) |
| Explicit vote+ | 10 | 22 |
| vote- | 69 | 73 |
| Edit | 1 | 2 |
| Evicted by cap | 34 | 32 |
| Highest vote count in the final notebook | 4 | 4 |
| Adds about speed or timing | 0 | 2 |
| Name ops | 0 | 0 |
| Fast ops | 0 | 0 |
| Fast / handback events | 0 | 0 |
| Stuck events | 1 | 6 |
| screen_changed rate | 0.91 | 0.81 |
| Distinct frames seen (screens_seen delta) | 950 | 636 |
| System prompt | 4,636 characters | 6,198 characters |

The two "adds about speed or timing" in the branch are "B deletes characters slowly." and a note
to test slow repeated presses.

Where each run got to (from the screenshots): both spent the window on the game's naming screens.
The baseline finished entering its own name and was typing the second name at 16 minutes. The
branch was still on its own name at 16 minutes, mostly deleting and re-typing characters. Its
notes read "LEFT+B sequence successfully clears text…".

## What this can and cannot show

- A 16-minute fresh run never reaches the state where superstitions pile up. On the live run that
  took hours, so these windows cannot show whether false beliefs are rarer.
- What they do show is that the mechanism keeping them alive is gone. The branch window had 20
  duplicate adds, and they added no votes. The baseline's 16 duplicates added 16 votes. Explicit
  up-votes doubled (10 to 22), which is what we want, since a vote now has to be deliberate.
- Progress: in this pair the branch did worse. It saw fewer distinct frames, had more stuck
  events, a lower screen-changed rate, and did not finish the name. One window each on a fiddly
  text-entry screen is dominated by luck. Do not read this as the prompt making play worse, and
  do not claim an improvement either.
- Laya: the clearer tool documentation produced no name or fast ops in 16 minutes. The game sat on
  a text-entry screen the whole time, where a named byte is not obviously useful, so this is not
  evidence either way. The owner's measure for this needs a longer window in open play.
- Cost: the system prompt grew by 1,562 characters (roughly 350 tokens). Yet the reported prompt
  tokens per look stayed level (3,630 to 3,596), and latency fell (5.94 to 5.12 s, with shorter
  answers). LM Studio may reuse the cached system prefix. Whether its `prompt_tokens` counts that
  prefix was not checked.
- Next measurement worth running: two longer windows (an hour or more), started from the same
  snapshot in open play. Count speed/timing beliefs, vote totals on beliefs that later get voted
  out, and name/fast ops.
