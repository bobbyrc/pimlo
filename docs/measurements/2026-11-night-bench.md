# Night bench, 2026-11-10: fresh runs from zero, 2 hours each

## Result

The target was "Beat Brock" (the first gym leader, a boss the bot must beat) at 2:00 of play time,
on a fresh run. Play time is the game's own clock as the bot plays. Neither CONTROL nor TREATMENT
reached a single milestone (0 of 56) in 2:00. Brock was not beaten. Both runs spent nearly the
whole two hours in the starting bedroom (Reds House 2F). They reached the floor below only near the
end (CONTROL at 1:57, TREATMENT at 1:47), then went back up.

TREATMENT played 12% more turns (2085 vs 1863) and took 2.8 times the steps (605 vs 215). A step
is one counted move by the bot. TREATMENT finished the intro later (9:00 vs 6:26). It tripped the
stuck flag more (72 vs 65 per hour; the flag is a counter that trips when the bot seems to make no
progress) and escalated more (62 vs 55). Escalation means a call to the bigger second model.

Each arm ran once. With one run per arm, these differences are within run-to-run noise. The bench
shows the harness is far from the target. It does not show which stack is better. ARM3 is running;
see its section.

## Arms

Each arm is one fresh run from zero (no saved progress) on the same setup. The arms differ by code
branch and by settings. Settings are on/off switches that the service accepts over HTTP.

| Arm | Branch @ SHA | Built from | Settings | Run id | Wall start–stop |
|---|---|---|---|---|---|
| CONTROL | bench/control @ ff610d7 | origin/main 208bd1d + bobbyrc/progress-guard ff610d7 (#26) | default (no run settings file exists on this stack) | first-run-20261110-003012 | 00:30:12–02:31:28 |
| TREATMENT | bench/treatment @ cae95de | main 208bd1d + progress-guard ff610d7 + affordance-memory 7f29be0 (#27, includes memory-toggle #25) + notebook-health 7d752e3 (#28) | memory_diffs OFF (set by POST /settings before the first turn), affordances ON | first-run-20261110-024112 | 02:41:12–04:42:16 |
| ARM3 | bench/arm3 @ eb8966e | main 208bd1d + progress-guard ff610d7 + move-and-see 877b59e (#30; stacks focus-shift 1ad3aad, which includes #27 and #28) | memory_diffs OFF, affordances ON, goal_staleness ON, rules_reminder OFF, repeat_presses ON | first-run-20261110-044240 | 04:42:40–running |

Tests on each merged tree: 1108 / 1224 / 1281 passed.

Local bench branches are not pushed.

**Models (all arms):** slow model `ternary-bonsai-2-9b` (the small model that plays every turn),
escalation model `google/gemma-4-26b-a4b-qat` (the bigger model, called when the bot is stuck or
when the owner sends a chat message). Both run in LM Studio (the local model server) on aspen, at
`http://100.64.0.1:1234`. They are set with PIMLO_SLOW_MODEL and PIMLO_ESCALATION_MODEL. The fast
loop (Laya, a small question-answer model on the Mac's Neural Engine) is on. The game runs in real
time, with streaming off.

TREATMENT is a best-guess harness, not a single-variable test. It bundles several changes at once.

## Milestones by play time

| Milestone | CONTROL | TREATMENT | ARM3 |
|---|---|---|---|
| (any of 56) | none in 2:00 | none in 2:00 | running |

## Milestones by turn

A turn is one cycle: the bot sees the screen, thinks, and presses.

| Milestone | CONTROL | TREATMENT | ARM3 |
|---|---|---|---|
| (any of 56) | none in 1863 turns | none in 2085 turns | running |

### Areas reached

Areas are the only progress signal the runs gave. Each cell is play time (turn).

| Area | CONTROL play (turn) | TREATMENT play (turn) | ARM3 |
|---|---|---|---|
| Game started (first area: Reds House 2F) | 0:06:26 (123) | 0:09:00 (194) | running |
| Reds House 1F | 1:57:00 (1809) | 1:47:02 (1879) | running |

The first area is reached when the intro and naming sequence ends and the player first stands in
the game world.

## Curves (20-minute snapshots)

Each row is a snapshot taken every 20 minutes of play. Stuck/h gives the stuck trips per hour as
unchanged / repeat / goal (the three reasons; see the stuck flag in AGENTS.md). Esc/h is escalations
per hour. Latency is the turn time in seconds, median / 90th percentile. No-press is the share of
turns that pressed nothing. Entries is the number of notebook entries (the bot's own list of
beliefs, lessons and places). Mean votes is the average vote count per entry.

### CONTROL

| Play | Turns | Steps | Areas | Stuck/h (unchanged / repeat / goal) | Esc/h | Latency med/p90 s | No-press | Entries | Mean votes | Near-copy thoughts | Notebook near-copy |
|---|---|---|---|---|---|---|---|---|---|---|---|
| 0:20 | 360 | 52 | 1 | 44.2 / 5.9 / 2.9 | 17.7 | 3.0 / 4.4 | 2% | 10 | 1.40 | 1% | 20% |
| 0:40 | 718 | 83 | 1 | 50.5 / 3.0 / 1.5 | 19.3 | 2.9 / 4.4 | 2% | 27 | 1.33 | 2% | 19% |
| 1:00 | 1024 | 137 | 1 | 52.6 / 2.0 / 2.0 | 21.9 | 3.1 / 4.8 | 2% | 27 | 1.33 | 2% | 0% |
| 1:20 | 1292 | 153 | 1 | 50.0 / 6.0 / 2.2 | 23.1 | 3.1 / 4.9 | 2% | 23 | 1.17 | 3% | 9% |
| 1:40 | 1566 | 183 | 1 | 50.2 / 9.0 / 3.0 | 26.3 | 3.2 / 5.3 | 2% | 26 | 1.23 | 3% | 15% |
| 2:00 | 1863 | 215 | 2 | 45.3 / 16.9 / 3.0 | 27.4 | 3.2 / 5.4 | 2% | 19 | 1.16 | 3% | 42% |

### TREATMENT

| Play | Turns | Steps | Areas | Stuck/h (unchanged / repeat / goal) | Esc/h | Latency med/p90 s | No-press | Entries | Mean votes | Near-copy thoughts | Notebook near-copy |
|---|---|---|---|---|---|---|---|---|---|---|---|
| 0:20 | 418 | 50 | 1 | 44.6 / 14.9 / 5.9 | 23.8 | 2.4 / 3.8 | 1% | 7 | 1.57 | 2% | 0% |
| 0:40 | 785 | 127 | 1 | 50.7 / 9.0 / 4.5 | 23.9 | 2.5 / 4.2 | 1% | 25 | 1.28 | 2% | 28% |
| 1:00 | 1116 | 293 | 1 | 53.8 / 6.0 / 5.0 | 22.9 | 2.6 / 4.6 | 1% | 22 | 1.23 | 1% | 18% |
| 1:20 | 1434 | 392 | 1 | 61.3 / 4.5 / 5.2 | 28.4 | 2.7 / 4.7 | 0% | 20 | 1.20 | 1% | 10% |
| 1:40 | 1755 | 495 | 1 | 63.4 / 3.6 / 4.8 | 29.9 | 2.8 / 4.9 | 0% | 16 | 1.38 | 1% | 19% |
| 2:00 | 2085 | 605 | 2 | 63.8 / 4.0 / 4.5 | 30.9 | 2.8 / 5.0 | 0% | 18 | 1.39 | 1% | 33% |

Near-copy thoughts are the share of thoughts whose word overlap (Jaccard: shared words divided by
all words) is at least 0.6 with one of the previous 6 thoughts. Notebook near-copy is the share of
entries whose character-trigram cosine (overlap of three-letter pieces) is at least 0.45 with
another entry of the same kind.

ARM3 curves will be added when its run ends.

## Finding: the escalation model's notebook ops are silently dropped

The escalation model (gemma) answers in JSON. The parser reads only exact key names. Gemma often
misspells them, so the parser never sees the data, and it reports nothing. Notebook ops are the
bot's edits to its notebook. Goals are one kind of notebook op.

- CONTROL: 54 of 55 gemma answers had unknown top-level keys. 49 of 55 misspelled `notebook` (as
  `notebook-op` or `notebook_op`).
- TREATMENT: 25 of 25 answers had unknown top-level keys. 24 of 25 misspelled `notebook`.
- Its `expect` field (the bot's prediction of what the next screen will show) is often misspelled
  too: `expect ` with a trailing space, `expectates`, `expect-screen-changed`.

Effect: nearly every escalated turn loses its notebook ops (goals included) and its expectation.
Nothing reports the loss.

Cause: the SCHEMA in `src/pimlo/slow_brain.py` (it starts at line 31; its required list is at line
63) has no `additionalProperties: false`, and it requires only `thought` and `presses`. `parse_turn`
reads the notebook list with `_items(data, "notebook", problems)` at line 329.

Consequence seen in the runs: TREATMENT never had a goal. Its only two goal ops came from gemma
under a misspelled key, so they were dropped. Its slow model sent no goal ops. CONTROL's slow model
set 7 goals, the first at turn 329 (18.7 min), the turn after an "unchanged" stuck trip. The fix is
on move-and-see's branch (#30), so ARM3 includes it.

## aspen contention

apple runs the live bot. For each arm, the bench paused it and resumed it afterwards. aspen's
request log counts every chat request. Requests from anything other than the bench are "foreign".

- CONTROL: apple paused 00:30:05, resumed 02:31:28. The arm ran 00:30:12–02:31:28. aspen logged
  1868 chat requests in that window vs 1867 bench turns, so about 1 foreign request.
- Between arms: focus-shift's 20 calls ran 02:32:23–02:40:36 (replay started 02:32:16). apple was
  running, and no bench arm was active.
- TREATMENT: apple paused 02:41:12, resumed 04:42:16. The arm ran 02:41:12–04:42:16. aspen logged
  2141 requests vs 2087 bench turns, so about 54 foreign requests. They came from the stream
  (move-and-see), at most 1 per 30 s, which is light.
- ARM3: apple paused 04:42:40. The contention count is added when the arm ends.

## How to rerun

Each arm needs its own worktree (a second checkout of the repo) with the branches merged in order.
TREATMENT also needs ff610d7. It is not an ancestor of 7f29be0, so the 7f29be0 and 7d752e3 merges
alone do not give the cae95de tree.

```
# CONTROL
git worktree add -b bench/control <dir> origin/main && git -C <dir> merge ff610d7

# TREATMENT
git worktree add -b bench/treatment <dir> origin/main && git -C <dir> merge ff610d7 7f29be0 7d752e3

# ARM3
git worktree add -b bench/arm3 <dir> origin/main && git -C <dir> merge ff610d7 877b59e

# Launch (from the arm's worktree). Link the ROM first:
#   mkdir -p <tmp data dir>/roms && ln -sf ~/.local/share/pimlo/roms/pokemon_red.gb <tmp data dir>/roms/pokemon_red.gb
# The API token comes from ~/.config/pimlo/secrets.env, as the service reads it.
env -u PIMLO_HISTORY_DIR PIMLO_DATA_DIR=<tmp data dir> PIMLO_PLANNER_URL=http://100.64.0.1:1234 \
  PIMLO_SLOW_MODEL=ternary-bonsai-2-9b PIMLO_ESCALATION_MODEL=google/gemma-4-26b-a4b-qat \
  PIMLO_SERVICE_LOG=<tmp data dir>/service.log bash deploy/apple/run-forever.sh --no-stream --port 8797

# Settings, POSTed after the service is up (ARM3 also set the other four listed in the table, same form)
curl -X POST -H 'Content-Type: application/json' -d '{"name":"memory_diffs","value":false}' http://127.0.0.1:<port>/settings

# Pause and resume apple's live bot
curl -s -m 10 -X POST -H 'Content-Type: application/json' -H 'Host: apple.local.example.com' -d '{"name":"pause"}' http://apple.local.example.com:8787/command
curl -s -m 10 -X POST -H 'Content-Type: application/json' -H 'Host: apple.local.example.com' -d '{"name":"resume"}' http://apple.local.example.com:8787/command

# Snapshot one run (the watcher ran this every 20 min of play, and at the stop)
python3 docs/measurements/night_bench.py <run dir> --label CONTROL --jsonl snaps.jsonl

# Side-by-side report
uv run python -m pimlo.benchmark report <run dir>...

# Contention: count aspen chat requests in the arm window (start and stop use the log's own time format; check one line first)
ssh aspen 'grep -h "Received request: POST to /v1/chat/completions" ~/.lmstudio/server-logs/2026-11/2026-11-10.*.log | cut -c2-20 | awk "\$0>=\"<start>\" && \$0<=\"<stop>\"" | wc -l'
```

A watcher stopped each arm at 2:00 of play (progress.json `totals.wall_s` of 7200 or more) or at
Brock, took a final snapshot, and resumed apple.

## ARM3

Running; results added when it ends (about 06:43).
