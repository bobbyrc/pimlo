# Stuck analysis: first-run, the top-right corner of the first town (2026-11-09)

In this report a "turn" is one cycle of the bot: it sees the screen, thinks, and sends presses. The event data still calls it `look`.

## Summary

- Run `first-run-20261109-070832` on apple (main 5a2beb0, with the PR #9 anti-superstition prompt
  since the 12:14 restart). At every snapshot we have (13:29, 13:34, 13:39, 13:44) the player is on map 0
  (the first town), in a 3-wide strip on the east edge (x 16-18, y 2-16).
- It was already outdoors "with round posts on its right" when the operator wrote at 09:29. So it
  has been in this area for at least about 4 h 13 m (09:29-13:42), minus 11:30-12:05 when the
  service was switched to a measurement run.
- The pattern, in one sentence: the bot believes its own figure is a "robot" it must collect. It
  follows a notebook full of copies of a fake "rapid RIGHT+UP then DOWN+LEFT" lesson, which
  physically moves it up one tile and back down. It keeps pushing RIGHT into the town's edge. The
  way out (UP 1, LEFT 5 along a one-tile strip, UP 3) is never tried.
- Six root causes (R1-R6, below). The stuck flag does fire: 65 times, with 22 escalations to the
  27B in 4.2 h. But nothing it triggers lasts beyond one turn.
- Proposed generic fixes A1-A6 (plus an A8 option), and one operator-chat message for the owner
  (group b).

## Evidence and method

- Copied read-only from apple to a temp dir on hyperion. Apple was never modified:

  ```
  rsync -a --exclude frame.bin --exclude audio.bin --exclude stream.jpg \
    apple:.local/share/pimlo/runs/first-run-20261109-070832/ "$E"/
  ```

- Also copied: older snapshots from `apple:.local/share/pimlo/run-backup-20261109-065832/`, and the
  archived runs under `runs/.archive/`.
- Snapshots are kept only 3 at a time (one every 5 min). So the player's position before 13:29 is
  not recorded. A read-only collector that copies new snapshots every 4 min was started during this
  analysis.
- Window analysed: 09:29:33 (the first turn after the operator said "you are outdoors") to 13:42
  (the last event copied). That is 4.21 h of wall time. All times are local (hyperion and apple
  clock), 2026-11-09.
- Position: read from the game's memory in the snapshots, using the game integration's variable
  names (`current_map`, `player_x`, `player_y`) in an analysis script under `docs/`. Product code
  never imports game data.
- Script: `docs/measurements/stuck_analysis.py`. To rerun (E is the evidence dir, S is a snapshot):

  ```
  uv run python docs/measurements/stuck_analysis.py timeline $E/events.jsonl
  uv run python docs/measurements/stuck_analysis.py loop $E/events.jsonl --since 1794234573
  uv run python docs/measurements/stuck_analysis.py notebook $E/notebook.json
  uv run python docs/measurements/stuck_analysis.py positions $E
  uv run python docs/measurements/stuck_analysis.py controls $E/snapshot-1794249587.state
  uv run python docs/measurements/stuck_analysis.py reach $E/snapshot-1794249587.state
  uv run python docs/measurements/stuck_analysis.py frames $E/snapshot-1794249587.state /tmp/frames --path UP,LEFT,LEFT,LEFT,LEFT,LEFT,UP,UP,UP
  ```

## Timeline

- 00:37: run starts. From about 02:00 on, turns are dominated by "robot", "cluster" and "rapid".
  Hourly keyword counts: for example, at 03:00, 706 turns mention robot out of 707; at 04:00, 693
  out of 694.
- 06:58: backup snapshot. The player is inside the starting lab (map 40).
- 09:19, operator: "... there are no secret button patterns, so stop using the rapid RIGHT+UP then
  DOWN+LEFT sequence and vote down the notebook entries that claim it ..."
- 09:29, operator: "You are outdoors in a town now, not inside the lab ... The round posts on your
  right are a fence and the dark patterned area past them is trees ..." The bot's reply described
  the screen correctly.
- 09:35: the operator asks it to talk to a person.
- 09:40, operator: "... forget and vote down the notebook entries about Pikachu, robots, cabinets and
  clusters. To leave town ... at the top left of the screen there is a gap between two columns of
  posts ... Go up through it." The 27B turn pressed UP, UP and set the goal "Explore this outdoor
  town".
- 10:12, operator: "You are not out of town yet". This becomes the pinned "latest instruction" for
  the rest of the window.
- 11:30-12:05: service switched to a turn-prompt measurement run, then back.
- 12:14: restart on main 5a2beb0 (the PR #9 prompt).
- 13:29, 13:34, 13:39 snapshots: map 0, at (x 18, y 3), (18, 2), and (16, 3).
- 13:44 snapshot (copied by the collector): map 0, at (18, 5). Still in the east strip.
- 13:41, last turn. Goal: "Explore outside town and find new paths/interactions beyond p359". Thought:
  "I am standing near the house (p390) ... I need to find where the robot is or if it's already
  collected."

## Where it is, and the way out

Reachability map (from `reach`, map 0). S is the player at (16,3). `.` is reachable by single
steps, `#` is not:

```
 -1 #####################
  0 ##########..#########
  1 ##########..#########
  2 #..................##
  3 #...####....####S..##
  4 #...####....####...##
  5 #..#####...#####...##
  6 #..................##
  7 #..................##
  8 #.........######...##
  9 #...####..######...##
 10 #.........######...##
 11 #.........######...##
 12 #..................##
 13 #.........######...##
 14 #...####...........##
 15 #...####...........##
 16 #...####..#........##
 17 ##..#################
 18 #####################
    012345678901234567890
```

The shortest way out of town (to map 12) is `ULLLLLUUU`, 9 steps:

- UP to the row just under the fence (y 2).
- LEFT 5 along a one-tile-wide strip between the fence posts and the roof of the house.
- UP 3 through the gap at x 10-11.

LEFT from (16,3) is blocked by the house roof, so the strip has to be entered from y 2. On screen,
the strip is one tile of light ground between a row of posts and a roof. It is easy to miss.

The bot spends its time in the east strip (x 16-18). That is a dead end to the right, at the
town's edge.

## What it does (the loop), 09:29-13:42

Numbers:

- 1827 turns, 65 stuck trips, and 25 escalations (22 for stuck, 3 for operator messages).
- 518 notebook entries evicted, and 12 replies.
- Presses per turn are small. Since 09:03: 579 turns with 1 press, 1221 with 2, and 106 with none
  (out of 2045). Median turn latency is 6.6 s.
- Most common whole-turn sequences since 09:03: `A` 362; `RIGHT+UP, DOWN+LEFT` 326; `RIGHT, DOWN`
  322; `RIGHT, UP` 231; nothing 106.
- Direction counts 09:29-13:42. A combined press counts for each button. RIGHT 1156, DOWN 844, UP
  717, LEFT 529, A 444.
  - But 427 of the LEFTs are inside DOWN+LEFT, which the game treats as DOWN (see R3). So a real
    LEFT is about 8% of direction presses.
  - The way out needs 5 LEFTs in a row.
- "Screen changed: yes" on 464 of 684 turns (68%) that carry the field. The signal almost never says
  no.
- Thoughts are not literally repeated: 1933 distinct out of 2045 since 09:03. So the loop is in
  ideas, not in text. A string-repetition detector would not catch it.
- Goals held since 09:03 (counted per turn):
  - "Explore this outdoor town and talk to its people." 620.
  - "Explore outside town and find new paths/interactions beyond p359" 489.
  - "Find and interact with the object/robot near cabinets to raise young Pokemon" 274.
  - "Approach robot directly from below (move UP then LEFT) and press A while in contact. ..." 201+58.

What the presses really do (from `controls`, starting at (16,3)):

| presses | position after |
|---|---|
| RIGHT+UP hold 4, DOWN+LEFT hold 8 (the "rapid pattern"), once | (16,3) -> (16,2) |
| the rapid pattern 6 times | (16,3) -> (16,4) |
| RIGHT+UP hold 16, 6 times | (16,3) -> (16,2) (only UP acts) |
| DOWN+LEFT hold 16, 6 times | (16,3) -> (16,9) (only DOWN acts) |
| A 6 times | no move |
| LEFT 8 times | no move (house roof) |

So the "rapid pattern" is one step up and one step down. It cannot explore anything.

Concrete examples (quoted exactly):

- 13:09:56, 27B: "The robot p359 appears to be right at my position (center of screen, near the
  fence posts). I've been pressing A repeatedly while next to it"
- The same thought, 5 times since 09:03: "I am standing directly ON TOP of robot p359 after
  activating cluster at p5/p65; I need to press A now to collect it."
- 12:36:50, 27B: "I am stuck repeatedly pressing A near the checkerboard robot at p359 with no change,
  and my notebook is full of wrong 'rapid cluster activat..."
- Yet at 13:25:37 the 27B writes: "The rapid RIGHT+UP/DOWN/LEFT sequence continues to activate memory
  bytes and update the screen, confirming cluster activation at p5/p65."
- Notebook at 13:41 (excerpt):
  - `l468 [20] Fast RIGHT+UP hold4 wait0 then DOWN+LEFT holds activates monitor/plant cluster. Robot
    requires direct contact + A after activation. (Memory shifts observed; screen updated but robot
    still visible (l327).)`
  - `l323 [19] Fast RIGHT+UP hold4 wait0 then DOWN+LEFT on p5/p65 activates monitor/plant cluster
    (visual update + memory shifts). Robot collection still requires direct contact.`
  - `p359 [10] Robot-like figure located near center of map, surrounded by round posts fence on
    right.`
- Operator history in the 13:41 prompt: all 8 entries are the bot's own replies, including "None",
  "None", "{}" and `{"op": "read", "start": "C000", "length": 16}`. None of the operator's
  directions are left. The pinned latest instruction is "You are not out of town yet".

## Root causes

**R1. It does not know which figure is itself.** The "robot at p359 ... near center of map,
surrounded by round posts on the right" is the player's own figure. The 27B says so at 13:09
without realising it. Every goal and most entries since about 02:00 chase this phantom: 21 of 26
notebook entries and 166 of 218 votes are about the robot or the rapid pattern.

**R2. Wrong notebook entries are effectively immortal.** The notebook is the bot's own list of
beliefs and lessons. Each entry has a vote count.

- 11 near-copies of the rapid-pattern lesson hold 123 votes.
  - Dedupe (word Jaccard >= 0.75, and no differing button or number) misses them. Word Jaccard is
    the share of words two entries have in common. The median pairwise similarity is 0.29.
  - The closest pair, l468/l638, is at 0.79. It differs only by a number ("hold8"), so the rule
    that blocks a difference in numbers keeps it.
- Before PR #9, a duplicate add counted as a vote. Since 09:03, 394 adds were "already known;
  counted as a vote". That is how the copies reached 14-20 votes.
- Votes move by 1 per operation and stop at 20. So one copy needs up to 20 down-votes, and there are
  11 copies. Since 09:03 there were 567 votes on ids that no longer exist.
- Eviction (removal when the notebook is full) protects high-vote entries. So corrections start at
  2 votes and are the first to go (518 evictions in the window). Example: the 27B's 10:59 lesson
  "Rapid RIGHT+UP/DOWN+LEFT patterns are NOT needed for basic ..." is no longer in the notebook.
- The votes were cast on "memory shifts observed; screen updated". The PR #9 EVIDENCE section says
  that is not evidence. The 9B model ignores that section.

**R3. The favourite pattern cannot move it anywhere.** Pressing two directions at once acts as one
of them: RIGHT+UP acts as UP, and DOWN+LEFT acts as DOWN. So the pattern is up, then down. The
prompt says buttons listed together are pressed at the same time. But nothing invites the bot to
test whether a combination does more than one button alone.

**R4. The way out is away from where it looks.** It must first go to the row under the fence, then
walk LEFT along a one-tile strip. Its presses are RIGHT-heavy (into the town's edge), with about 8%
real LEFT.

**R5. Stuck handling fires, but does not last.** The stuck flag tripped 65 times (about 15 an
hour), almost always because 20 presses went by without a never-before-seen screen; only 1 of the
65 trips followed six identical presses. It escalated 22 times. Each escalation is one 27B turn
with the one-line "You seem stuck: try something different." The 27B often sees the problem (12:36
quote) but acts with one -1 vote or a counter-lesson that starts at 2 votes; the next 9B turn reads
the same notebook and goes back. The trigger works; what a trip does is the problem.

**R6. Operator steering gets pushed out of the prompt.** The bot fills "reply" on turns that have
no operator message ("None", "{}", raw op JSON). Those replies fill the 8-entry history. So the
operator's 09:40 directions are gone by 13:41.

Only the latest operator message is pinned. The latest is "You are not out of town yet", which
gives no direction.

## Fixes (a): generic (help in any game)

These fixes use no game knowledge. They are proposals, and each one needs the approval shown in the
last column.

| fix | files | expected effect | cost / risk | needs |
|---|---|---|---|---|
| A1 Self-identification | `brief.py`, player brief text. Add method text: find out which figure is you before anything else. Press one direction once and see which figure moves or turns, or which one the scene moves around. Write it down. Your own figure is not something to collect or talk to. | Removes the phantom target behind R1 (21 of 26 entries). | About 50 tokens per turn. No game knowledge. | Prompt-change approval. |
| A2 Test combinations | `brief.py`, CONTROLS. One sentence: a game may act on only one of several buttons pressed together. Before relying on a combination, compare it with each button alone. | Undermines the 11-copy rapid-pattern family (R3). | About 30 tokens. | Prompt-change approval. |
| A3 Keep operator messages in view | `slow_brain.py`. Discard "reply" on turns that carried no new operator message. Treat empty, "None", "null" and "{}" as no reply. | The operator's directions stay in the 8-entry history (R6). | A few lines plus a test. The bot no longer posts unprompted chat lines. | None beyond normal review. |
| A4 Make a stuck turn an audit | `prompts.py`, `turn_stuck` default text. That file belongs to the admin-prompts stream (PR #11). The owner can also apply it today as a prompt override, with no deploy. Text along the lines of: "You seem stuck: what you have been doing is not working. The goal and notebook entries you followed in your recent turns got you here: vote them down or forget them. Then try something you have not tried, for example move in the direction you have used least, several steps in a row." | Each of the about 5 stuck escalations per hour becomes a 27B notebook audit (R5). | Text only. | Prompt-change approval. |
| A5 Stuck stretches erode the entries that drove them | `notebook.py` method, plus a one-line call in `bot.py`. That work belongs to the progress-benchmark stream. On each stuck escalation, halve the votes of every entry except the 5 newest (round down, minimum 1). A 20-vote entry falls to 1 after 5 escalations, about an hour at the observed rate. Entries that work are voted back up when they hold. | Superstitions cannot outlive a long stuck stretch (R2). | True entries also shrink during a stuck stretch and must be re-earned. | Owner approval (new mechanic) and `bot.py` access. |
| A6 Longer recent-turn memory | `bot.py` and `slow_brain.py`. One line summarising the presses over the last about 50 turns, and how long the current goal has been held. For example: "last 50 turns: RIGHT 40, DOWN 30, UP 25, A 30, LEFT 6; goal unchanged for 50 turns". | Makes lopsided exploration and a stale goal visible (R4). | About 30 tokens per turn. | Owner approval (new aid) and `bot.py` access. |
| A8 (option) Keep the 27B for a few turns after a stuck escalation | Rule and code: `bot.py`. | Its corrections are not overwritten at once (R5). | 27B latency. | Owner approval (changes rule 7) and `bot.py`. |

Considered and not proposed:

- Smarter paraphrase dedupe. Word overlap cannot catch paraphrases at a median similarity of 0.29.
  A5 removes their weight instead.
- A more sensitive stuck trigger. It already fires ~15 times an hour. The problem is what
  happens after it fires.

## Fixes (b): game-specific, for the OWNER to type in operator chat only

**Never put these in code or prompts.** Game-specific text in code or prompts breaks owner rule 1.
Operator chat is the sanctioned channel (rule 8). Only the latest message is pinned, so send
everything in ONE message.

Suggested text for the owner to type in operator chat:

> The figure in the middle of the screen is you. There is no robot to collect. RIGHT+UP only moves
> you up and DOWN+LEFT only moves you down: press one direction at a time. Forget every notebook
> entry about robots, clusters, monitors, plants and rapid patterns. The posts on your right are the
> edge of town; going right is a dead end. To leave town: walk UP until the row of round posts is
> right above you, then walk LEFT along the posts, over the top of the house, until there is an
> opening in the posts above you. Then walk UP through it.

## Phase 2: fixes and A/B result

The owner approved fixes A1-A6. A8 is not approved. The approved fixes are implemented on branch
bobbyrc/stuck-analysis-2. A1 uses the owner's wording "Find out what you control: press one
direction and watch what moves, or what the scene moves around." A4 says "the buttons you have used
least". A5 and A6 are recorded in `AGENTS.md`: A6 in owner rule 6's list of allowed aids, and A5 in
the notebook gotchas.

### Method

- Trials start from `snapshot-1794249587.state` (player at map 0, x 16, y 3) plus the 13:41
  `notebook.json` (sha1 `7051160025e90cc488fd85cfd51f1fd64c31c0f6`). There is no `operator.jsonl`.
- Arms: main = `dd9e17b` (the main this branch was built on), fix = `03d9390`.
- Local runs on hyperion with `--no-stream --no-laya` and a temp `PIMLO_DATA_DIR`. One bot at a
  time, alternating main and fix, with a 20-minute cap per trial.
- Position is sampled once a second from RAM, after the snapshot is restored.
- "Left the strip" means x <= 15 on map 0, or any map change. "Escaped" means reaching map 12, the
  next map north.
- Harness: `docs/measurements/stuck_ab.py`. Commands (MAIN_CHECKOUT and FIX_CHECKOUT are the two
  checkout paths, OUT is the output directory):

```
uv run python docs/measurements/stuck_ab.py run --arm main=MAIN_CHECKOUT --arm fix=FIX_CHECKOUT --trials 4 --snapshot snapshot-1794249587.state --notebook notebook.json --minutes 20 --expect-start 0,16,3 --out OUT
uv run python docs/measurements/stuck_ab.py summary OUT
```

### Result

| arm | trial | end | left strip | escaped | turns | escalated turns | stuck trips | turns with "robot" in the thought | LEFT presses |
|---|---|---|---|---|---|---|---|---|---|
| main | 1 | 20-min cap | no | no | 109 | 0 | 1 | 95 | 2 |
| main | 2 | 20-min cap | no | no | 89 | 1 | 4 | 88 | 11 |
| main | 3 | 20-min cap | no | no | 108 | 0 | 2 | 70 | 8 |
| fix | 1 | 20-min cap | no | no | 106 | 0 | 2 | 90 | 1 |
| fix | 2 | 20-min cap | no | no | 98 | 0 | 1 | 57 | 17 |
| fix | 3 | stopped at ~3.5 min (latency stop) | yes, at 46.4 s (turn 5, x 15) | no | 18 | 0 | 0 | 18 | 6 |

Summary: main 0 of 3 left the strip; fix 0 of 2 complete trials, plus 1 partial trial that left the
strip before it was stopped. No trial reached the next map. The bot still chased the "robot" in most
turns in both arms. This is not enough to show an effect either way.

Note: fix-3's `result.json` says `time_cap` because the harness does not tell a stop signal from the
cap. It was stopped by the latency stop (below).

### Latency stop

The owner allowed the A/B to run alongside the live bot only while live turns stayed under about 2x
slower. Latency here means how long a turn takes to get its answer from the model.

- Baseline: median latency of the live 9B's non-escalated turns in the hour before the A/B started
  (14:22): 7.1 s (473 turns).
- During the run, the median of the last 20 live turns was 10-13 s (1.4-1.8x).
- At 16:06 it reached 14.4 s (2.03x). The A/B was stopped by PID, so main-4 and fix-4 were not
  run and fix-3 was cut short. The owner then chose to stop testing.

### Why a 20-minute window shows little

A stuck escalation needs two stuck trips without progress. Each 20-minute trial had 0-1
escalations, so A5 (halving votes on escalation) barely fired. Meanwhile the 5.8k-character
notebook, full of near-copies of the false lessons, is in every prompt and drowns out the new lines
(A1, A2, A6). The fixes are designed to wear the false lessons down over hours of stuck play, so
their effect has to be judged over hours.

## How to judge the fixes after deploy

The owner keeps the live run `first-run-20261109-070832` with its existing notebook, so the fixes
have to dig it out from where it is. Note the deploy time (the service restart) as DEPLOY_T (unix
seconds).

1. Just before the deploy, copy the run folder read-only from apple into `$BEFORE`, using the same
   rsync command as in "Evidence and method".
2. A few hours after the deploy, copy it again into `$AFTER` the same way.

Progress benchmark (position and areas, milestones, stuck count):

```
uv run python -m pimlo.benchmark report "$BEFORE"/first-run-20261109-070832 "$AFTER"/first-run-20261109-070832
```

Turn-level behaviour before vs after (stuck trips, escalations, presses, goals, notebook ops), and
the hourly table with stuck counts and the share of thoughts mentioning "robot" (the `w_robot`
column against the `look` count):

```
uv run python docs/measurements/stuck_analysis.py loop "$AFTER"/first-run-20261109-070832/events.jsonl --since $((DEPLOY_T - 10800)) --until $DEPLOY_T
uv run python docs/measurements/stuck_analysis.py loop "$AFTER"/first-run-20261109-070832/events.jsonl --since $DEPLOY_T
uv run python docs/measurements/stuck_analysis.py timeline "$AFTER"/first-run-20261109-070832/events.jsonl
uv run python docs/measurements/stuck_analysis.py notebook "$AFTER"/first-run-20261109-070832/notebook.json
```

What counts as working:

- The player leaves the east strip and the town (map 0) within a few hours of the deploy.
- The share of thoughts mentioning "robot" falls, and so does the vote total of the rapid-pattern
  entries.
- Stuck trips per hour fall.

What counts as not working: the same strip and the same entries after 3 hours of stuck escalations.
In that case the next candidates are A8 (keep the 27B for a few turns) or a stronger vote decay,
both needing owner approval.

## Open questions and limits

- The position before 13:29 is unknown, because snapshots are pruned to 3. The 09:29 operator
  message and the bot's descriptions put it at the town's east fence at that time.
- The A/B ran 3 complete 20-minute trials for main and 2 for fix (plus one partial fix trial),
  too short for A5 to fire; see the Phase 2 section.
