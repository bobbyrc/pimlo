# Notebook health: first-run-20261109-070832, 23:13 to 00:03 (2026-11-09)

## Question

The 00:05 night-watch report said:

- Every notebook entry sits at 1 vote.
- Stuck trips are at 42 per hour, all "unchanged", and escalations at 15.6 per hour.
- 35% of turns carry a problem, mostly votes and edits on ids that no longer exist.
- 155 adds were refused as "same topic" in 50 minutes.

Why does this happen, and what fixes it? The fixes must not give the bot any game knowledge.

Terms used below:

- **Notebook**: the bot's written memory: beliefs, lessons and places, each with a vote count.
  Votes go up when the bot confirms an entry and down when it does not hold. At 0 votes an
  entry is removed.
- **Id**: an entry's name, such as `l2326`. Ids are never reused.
- **Stuck trip**: the stuck flag firing. For "unchanged", it fires after 20 presses with no new
  screen and no change in a named memory byte. Two trips in a row send the turn to the larger
  model, an **escalation**.
- **Phantom op**: a vote or edit that names an id the model was not shown in its notebook.

## Data and command

- Window: events from 2026-11-09 23:13 to 00:03 local (0.83 h).
- The replay rebuilds each entry's created and confirmed times approximately, from the order the
  entries appear in the first prompt. So it drifts from the real notebook. The match counts under
  the replay table show how far.
- Archive: one record per model turn, 23:35 to 00:04, 318 turns. Sections 3 and 4 of the script
  use the whole archive, because it is only 1 minute longer than the window.
- Copied read-only from apple:

  ```
  scp apple:.local/share/pimlo/runs/first-run-20261109-070832/events.jsonl "$RUN"/
  scp 'apple:/Volumes/Data/pimlo/history/first-run-20261109-070832/turns-*' "$RUN"/
  ```

- Script: `docs/measurements/notebook_health.py`. It writes no files.

  ```
  uv run python docs/measurements/notebook_health.py "$RUN" --from "2026-11-09 23:13" --to "2026-11-10 00:03"
  ```

## Findings

1. **Halving is not the main reason entries sit at 1 vote.** In the archive, halving removed
   8 vote units, downvotes removed 17 and upvotes added 2. 20 of 22 entry deaths were a downvote
   at 1 vote. A replay with halving switched off (a one-off run, not in the script) still leaves
   66% of entry-turns at 1 vote and 0% at 3 or more.
2. **Most votes miss.** 81 of 120 vote ops named an id that was not in the notebook. Only 2
   upvotes landed on a live entry, in the 29-minute archive. Of the
   104 vote/edit ops on missing ids, 78 named an id visible in that prompt's "Your recent turns"
   lines. The bot echoes every op it sent, refused or not, and the model copies it forward. 45
   named an id written inside some entry's text. 66 ids had never been handed out, and 38 had
   existed before. 17 of the 22 entries alive at the end cited an id in their text.
3. **Re-add cycle.** 18 of 23 new entries were same-topic rewordings of an entry voted out within
   the previous 60 turns.
4. **The "unchanged" trip is not too eager here.** The bot really was stuck. From 21:14, when
   screen memory started, 89 of 2305 turns had a new screen, and the last new one was at 23:47.
   60% of trips (21 of 35) had no new screen within 30 turns after them. Trips with no later new
   screen in the window count as such. Escalated
   turns had the same median latency (3.9 s against 4.1 s). The simulator reproduces the live
   rate: limit 20 gives 40.8 trips/h against 42.0 live.

   | limit | all presses: trips/h | esc/h | no-change presses: trips/h | esc/h |
   |---:|---:|---:|---:|---:|
   | 20 | 40.8 | 16.8 | 12.0 | 6.0 |
   | 30 | 25.2 | 10.8 | 7.2 | 2.4 |
   | 40 | 16.8 | 6.0 | 6.0 | 2.4 |
   | 60 | 10.8 | 3.6 | 2.4 | 1.2 |
   | 80 | 6.0 | 2.4 | 2.4 | 1.2 |
   | 120 | 3.6 | 1.2 | 1.2 | 0.0 |
   | live | 42.0 | 15.6 | | |

5. **Converting same-topic refusals into votes or edits is not supported.** The refused text
   against the matched entry has a median word overlap (Jaccard) of 0.26, over 97 refusals. The
   two are different claims. Turning the refusals into votes would undo the rule that a duplicate
   add is not a vote.

## Changes

Numbering follows the review list. Fixes 4 and 5 are not changed. The changes are in the working
tree and are not deployed.

1. Recent turns show only the ops that were applied (`bot.py`). The turn event is unchanged.
2. A vote or edit on a removed id says what happened to it: voted out, forgotten, dropped, or
   merged into another id. The last 32 removed entries are kept. An id never given out says so.
3. Stuck halving acts at most once per 100 turns.
6. An add on the same topic as an entry voted out in the last 100 turns is added, with a
   reminder that it repeats that entry.
7. An add, edit or merge whose text or evidence cites an id that is no longer live (voted out,
   merged, dropped, never given out) is applied, with a note saying what happened to that id.
   Live ids are allowed. Refusing would have blocked 78% of the bot's adds and edits in this
   window (144 of 184: 107 of 134 adds and 37 of 50 edits cite ids, mostly place ids used as
   location names).

Not changed: the unchanged-trip limit, and same-topic refusals.

## Replay (offline estimate)

The script re-applies the model's real ops to the current `Notebook` class under three rule sets.
It starts from the first archived prompt. Output from section 4:

```
OFFLINE ESTIMATE: replays the model's real ops; a model shown different feedback would have sent different ops
scenario                 halvings     @1     @2    @3+  max  removed: voted out/dropped/merged/forgotten  missing-id ops stale-cite notes  repeat
before (old rules)              7    79%    21%     0%    3  19/3/0/0                                                112                0       8
after (fixes 2,3,6,7)           3    75%    25%     0%    3  18/4/0/0                                                107               29       9
after + fix 1 estimate          3    75%    25%     0%    3  18/4/0/0                                                 61               29       9
before (old rules): final vote histogram [(1, 18), (2, 4)]; replay had the real prompt's entry ids on 87 of 318 turns
after (fixes 2,3,6,7): final vote histogram [(1, 18), (2, 4)]; replay had the real prompt's entry ids on 87 of 318 turns
after + fix 1 estimate: final vote histogram [(1, 18), (2, 4)]; replay had the real prompt's entry ids on 87 of 318 turns
```

The estimate shows little. The rule changes move the vote distribution only from 79% to 75% at 1
vote, and the new rules produce 29 stale-id notes instead of refusals. Those notes are what the
model would now read; the replay cannot show how it would react. The replay also drifts from the
real notebook: it matches the real prompt's ids on 87 of 318 turns under both rule sets, and the
first mismatch under old rules is at turn 87. The only real test is the check below.

## How to check after deploy

Run the script on a new 50-minute window and compare with this run:

- Share of turns with a problem (35% here).
- Vote and edit ops on missing ids (104 in the archive here).
- Share of entry-turns at 3 or more votes, from the archive. The replay table is an estimate and
  does not measure this.
- Escalations per hour (section 1 of the script).
