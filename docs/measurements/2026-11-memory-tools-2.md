# Memory tools: why the bot thinks the same thoughts, and options (2026-11-09)

## Summary

- The owner asked for better memory tools and visual memory, because the bot "thinks the same
  thoughts over and over". This is phase 1: diagnosis and proposals only. No product code changed.
  Any new aid needs the owner's approval (owner rule 6).
- The loop is in ideas, not in places. A tile is one square of the game world, and map 0 is one
  area of it. After the 16:32 deploy (PR #14, the stuck-analysis fixes A1-A6), the bot walked over
  72 different tiles of map 0 in 2.4 h. Yet from 17:32 on, 52-65% of its thoughts were about a door
  or an NPC (in the last half hour, 48% name "the house door" itself). An NPC is a non-player
  character, a person who only talks. Its thoughts are as repetitive while it moves as while it
  stands still.
- Two mechanisms feed the loop. (1) The notebook, the bot's own list of beliefs, lessons and places
  (each with a vote count, shown in every prompt), fills with paraphrased copies of the current
  idea. 19 of the 25 live entries are about the house door, and the bot cites its own notes as
  evidence (32% of thoughts cite a notebook id). (2) The stuck flag, a counter that trips when the
  bot seems to make no progress, rarely fires while the bot wanders. It judges "a new screen" by an
  exact hash of every frame, so any pixel change counts as progress. Result: 6 trips (about 2.5 an
  hour, none after 17:42) and 1 escalation in 2.4 h.
- A cheap screen fingerprint recognises a screen seen before. The fingerprint is a 64-bit
  "difference hash", and two screens count as the same when they differ in at most 4 bits. In an
  emulator test it cut 1,864 exact-hash "different screens" to 292 over 171 tiles, at 8 bytes per
  screen. It costs well under 1 MB of disk per day.
- Recommendation: (R1) topic dedupe in the notebook, (R2) screen memory built on the fingerprint
  (stuck-flag novelty plus a one-line "seen this screen N times" signal), and optionally (R3) a
  goal-age trip. Each needs owner approval.

## Evidence and method

- A "turn" is one cycle of the bot: it sees the screen, thinks, and sends presses. Events before
  17:14 call a turn `look`; the script maps both.
- Run `first-run-20261109-070832` on apple. It was copied read-only to a temp dir on hyperion
  (apple was not modified), with:

  ```
  rsync -a --exclude frame.bin --exclude audio.bin --exclude stream.jpg \
    apple:.local/share/pimlo/runs/first-run-20261109-070832/ "$E"/
  ```

- Window: 16:33 to 18:56 local time, 2026-11-09. That is 1,304 turns. The service restarted three
  times in this span:
  - 16:32 deployed PR #14 with the stuck-analysis fixes A1-A6. A1 tells the bot to find out which
    figure it controls, A2 to test button combinations, A3 drops junk replies, A4 makes the stuck
    line an audit, A5 halves old notebook votes on each stuck escalation, and A6 adds the press
    histogram and goal age.
  - 17:14 deployed PR #15 (event rename, look → turn).
  - 17:58 deployed PR #16 (the turn screenshot now waits 30 frames for the screen to settle).
- Position comes from `progress.jsonl`, which samples the player's map and x/y once a minute. Each
  turn takes the nearest sample within 90 seconds. The analysis script reads game RAM names only
  from under `docs/`. Product code never does.
- Two similarity measures are used. "Content-word Jaccard" is the share of meaningful words (filler
  words such as "the", "I" and "need" removed) that two texts have in common. "Char-trigram cosine"
  is how much two texts overlap in three-letter pieces. It is less strict than whole words, so it
  catches rewordings that share few whole words.
- Script: `docs/measurements/memory_tools.py`. To rerun (E is the evidence dir):

  ```
  uv run python docs/measurements/memory_tools.py --selftest
  uv run python docs/measurements/memory_tools.py thoughts $E/events.jsonl $E/progress.jsonl --since 1794259974 --theme robot=robot --theme 'door=door|npc' --theme 'leave=exit|leave|outside town'
  uv run python docs/measurements/memory_tools.py topics $E/notebook.json --family "house door"
  uv run python docs/measurements/memory_tools.py keys $E/snapshot-1794268435.state --steps 3000 --seed 1
  ```

  The rerun command's `door|npc` theme also counts "outdoor". The table below uses word-bounded
  matches instead.

## How much the bot repeats itself

Each row is a 30-minute bucket. The last bucket is 24 minutes (18:32 to 18:56). "Median thought
similarity" compares each thought with the last 20 thoughts. "Door/NPC share" counts thoughts with a
word-bounded "door" or "npc". "Literal 'house door'" counts only the exact phrase.

| start | turns | tiles | goal changes | median thought similarity (vs last 20) | thoughts ≥ 0.6 similar | exact repeats | stuck trips | escalations | robot share | door/NPC share | literal "house door" |
|---|---|---|---|---|---|---|---|---|---|---|---|
| 16:32 | 274 | 19 | 1 | 0.42 | 27% | 5% | 2 | 0 | 43% | 23% | 19% |
| 17:02 | 281 | 21 | 1 | 0.45 | 40% | 7% | 3 | 1 | 17% | 12% | 0% |
| 17:32 | 290 | 21 | 0 | 0.49 | 37% | 4% | 1 | 0 | 2% | 52% | 12% |
| 18:02 | 256 | 22 | 1 | 0.44 | 33% | 6% | 0 | 0 | 17% | 65% | 23% |
| 18:32 | 203 | 22 | 1 | 0.50 | 41% | 15% | 0 | 0 | 5% | 64% | 48% |

- Exact repeats are rare (4-15%). The loop is in ideas, not in wording. Typical consecutive
  thoughts at the end of the window (quoted exactly): "I am standing directly in front of the house
  door, facing south (away from the NPC). Based on previous lessons l2031 and l2032, I need to move
  AWAY first (LEFT) then TOWARDS it (RIGHT/EAST), pressing A while adjacent facing east."
- Goals are held for a long time. A goal is the current target the bot writes for itself. Goal
  runs of 50+ turns: 119 turns ("Collect robot at p359", from 16:33), 403 turns (from 16:45), 577
  turns (from 17:28), and 202 turns ("Complete current dialogue with NPC at house door, ...", from
  18:33). At about 6.6 s a turn, 577 turns is about an hour.
- The robot idea from the stuck analysis faded after the 16:32 deploy (43% of thoughts down to
  2-17%). But a new single idea replaced it within an hour. Whether A1-A6 caused the fade cannot be
  separated from other changes.
- The loop is not tied to one place. Comparing each turn with the turn 10 before it: thoughts were
  about as similar when the bot had moved to another tile (median 0.44, n = 1,056) as when it had
  not (median 0.51, n = 238). Progress samples show 18, 30 and 24 new tiles in the 16, 17 and 18
  clock hours. That is 72 distinct tiles in all, all on map 0. The run has never left map 0 since
  the stuck analysis (see `2026-11-stuck-analysis.md`), but it no longer sits in the east strip.

## Why it repeats

### M1. The notebook echoes the current idea

The notebook is capped at 6,000 characters. When it is full, the lowest-voted older entries are
dropped. Entries are labelled by kind: `b` for belief, `l` for lesson, `p` for place.

- 19 of the 25 live entries (at 18:56) are rewordings of one idea about the house door, mostly with
  2 votes each. Two of them, exactly:
  - `l2030 [2] NPC at house door requires moving AWAY (DOWN/LEFT) then towards it (RIGHT/EAST), and
    pressing A while adjacent facing east triggers dialogue.`
  - `b526 [2] NPC at house door requires moving AWAY then TOWARDS (RIGHT) and pressing A while
    adjacent facing east triggers dialogue.`
- The existing duplicate check (word Jaccard ≥ 0.75, and no differing button or number word) misses
  them. The median word Jaccard between family members is only 0.33. The check blocks only when the
  texts differ in a button word (up, down, left, right, a, b, start, select) or a number; "east" is
  not one. Example: l2034 and l2035 have word Jaccard 0.88 but differ by "down", so both stay.
- The bot sent 687 add ops in 1,304 turns. 197 were rejected as already known and 13 for other
  reasons, so 477 entries were added (0.37 per turn). The full notebook dropped 394 entries in the
  window (0.30 per turn). With about 25 entries, an entry lives roughly 80 turns (about 9 minutes).
  So the notebook works as short-term memory of the current idea, not as long-term memory.
- 32% of thoughts cite a notebook id. Earlier in the window they mostly cite a few place entries
  (p359 in 93 turns and p390 in 72 turns of the first half hour; p359 is the "robot" place from the
  stuck analysis). In the last half hour they cite the house-door lessons ("Based on previous
  lessons l2031 and l2032 ..."). The bot treats its own notes as evidence.
- 26% of turns (345 of 1,304) try to vote on an id that no longer exists (the notebook answers
  "no entry ... (merged or dropped?)"). The bot sees the id in its recent turns, but the entry is gone.

### M2. The stuck flag cannot see a loop that moves

The stuck flag trips after 6 identical presses in a row, or after 20 presses without a
never-before-seen screen. A change in a byte the bot named also counts as progress. Two trips in a
row escalate one turn to the 27B model (the bigger escalation model, against the default 9B slow
brain) and halve the old notebook votes (fix A5).

- "Never-before-seen" uses an exact hash (SHA-1, a 20-byte fingerprint of the raw frame). It is
  checked on every observed frame and kept in memory only. The memory is cleared at 5,000 screens
  and on restart. The admin status read at 18:56 showed 6,393 "new screens" since the 17:58 restart
  (58 minutes). This counter is live only and is not in the copied files. The bot reached 24-30 new
  tiles an hour in the same period.
- Any pixel difference counts: facing a different way, a person walking nearby, a scroll frame
  caught mid-step. In the emulator test below, the exact hash saw 11 different screens per tile on
  average.
- So while the bot walks around, the counter keeps resetting. Result: 6 trips (about 2.5 an hour,
  none after 17:42) and 1 escalation in 2.4 h of the door loop. For comparison, the stuck analysis
  saw about 15 trips an hour when the bot was boxed in. The halving (A5) and the audit text (A4)
  barely run.

## Screen fingerprint test

- Method: from the 18:53 snapshot (a saved copy of the emulator's full state), a seeded random walk
  of 3,000 presses (directions 88%, A 7%, B 5%). After each press, 30 idle frames pass so the screen
  settles. Then the fingerprint of the settled screen and the player's tile are recorded. The walk
  reached 171 tiles on 3 maps.
- The schemes:
  - `sha1`: the exact hash used today.
  - `t40x36q4`: the screen shrunk to 40×36 with 4 grey levels.
  - `t20x18q4`: 20×18, 4 levels.
  - `t10x9q8`: 10×9, 8 levels.
  - `dhash64`: a 64-bit difference hash. Shrink to 9×8 grey, then one bit per pair of neighbours:
    is the right one brighter?
  - `dhash64_h4`: the same hash, but two screens count as the same if they differ in at most 4 of
    the 64 bits.

| scheme | bytes per screen | distinct screens | screens per tile | tiles per screen | screens shared by 2+ tiles | new in 2nd half of walk | µs per frame |
|---|---|---|---|---|---|---|---|
| sha1 | 20 | 1,864 | 11.0 | 1.01 | 1% | 43% | 33 |
| t40x36q4 | 360 | 1,809 | 10.7 | 1.01 | 1% | 42% | 262 |
| t20x18q4 | 90 | 1,188 | 7.1 | 1.02 | 2% | 26% | 233 |
| t10x9q8 | 34 | 1,049 | 6.3 | 1.02 | 2% | 22% | 219 |
| dhash64 | 8 | 995 | 6.0 | 1.03 | 2% | 18% | 241 |
| dhash64_h4 | 8 | 292 | 1.8 | 1.05 | 4% | 8% | 240 |

Bytes per screen are packed sizes (2 or 3 bits a pixel). µs per frame is one timing run and varies
by about 5% between runs.

- `dhash64_h4` comes closest to "one fingerprint per place": 1.8 per tile. Facing direction and text
  boxes still add some. 4% of its fingerprints were seen on two or more tiles. The options below use
  this scheme.
- Standing still for 600 frames gave 1 fingerprint in every scheme at both test points, so idle
  animation was not a source of new fingerprints at the two points tested. Movement, facing and
  people walking are.
- Limits: one snapshot, one seed, settled screens only. The live bot also hashes mid-scroll frames,
  which is worse for the exact hash. The second-half novelty includes two new maps the walk reached.

## Options

Each option is generic: no game knowledge, no rewinds, and no RAM writes. Each row names the change,
its expected effect, and what approval it needs.

| # | option | what changes | expected effect | tokens per turn | disk per day | risk | approval |
|---|---|---|---|---|---|---|---|
| R1 | Topic dedupe | `notebook.py`: an add whose char-trigram cosine with an existing entry of the same kind is ≥ 0.45 is rejected, with "same topic as l2007: edit l2007 to say what you learned, or vote it". No button/number exception at this level. | On the live notebook, 25 entries become 10. All 15 rejected entries are house-door copies. No unrelated entry is merged. Fewer copies means fewer echoes, less churn (entries live longer than ~80 turns), and fewer votes on dropped ids. | about 20 when an add is rejected (one feedback line in the next prompt) | 0 | Two truly different facts that share most wording must be combined by an edit ("press A opens it; press B closes it"). Today's check keeps them apart; this change does not. The threshold is checked on one notebook only; recheck on others in phase 2. | Notebook mechanic change: owner approval |
| R2 | Screen memory | `stuck.py`/`bot.py`: fingerprint (`dhash64`, same if ≤ 4 bits differ) of the settled turn screen only, kept per run in a small file written atomically. (a) The stuck flag's "new screen" uses it instead of the exact hash. (b) One prompt line: "This screen: seen 37 times before, last 12 turns ago. New screens in your last 50 turns: 3." | (a) The stuck flag trips while the bot circles known screens, so A4/A5 run again on idea loops. (b) The bot can see that it is revisiting, not exploring. | about 30 for (b); 0 for (a) | index of distinct screens at about 24 bytes each (8-byte hash plus counts and turn numbers): about 7 KB per 300 screens. Even if every one of ~13,500 turns a day were a new screen, that is at most about 0.3 MB a day. | (a) may trip more often, and so escalate more often (27B latency). The exact rate can only be measured live, because past frames were not stored. 4% of its fingerprints were seen on two or more tiles. | (a) changes the trigger of an allowed aid; (b) is a new aid. Owner approval for both. |
| R2+ | Screen tags on places (optional, after R2) | A place entry records the fingerprint of the screen it was written on. When the current screen matches, the prompt lists "Notes you made on this screen: p692, p695". | Attaches a picture to a place without sending pictures. | about 10-40 | 8 bytes per place entry | Can reinforce a wrong place note. The "robot" place p359 would show up every time the bot stands there. | New aid: owner approval |
| R3 | Goal-age trip (optional) | `bot.py`: every 200 turns the goal stays unchanged (about 22 min) counts as one stuck trip. | Catches the 403- and 577-turn goal runs whatever the screens do (the bot found 24-30 new tiles an hour during them, so a screen-based test alone would not fire). | 0 (reuses the stuck line) | 0 | Some goals are long by nature. The trip only votes old entries down and asks for an audit. | Changes the stuck flag: owner approval |

Considered and not proposed:

- Thumbnails shown to the model as pictures. A tiny image costs image tokens. The 9B model is weak
  at comparing pictures, and the text signals above carry what the bot can use.
- A plain "your last thoughts are nearly identical" line. Word similarity is only moderate (median
  0.42-0.50), because the loop is in ideas. A text-repetition detector would fire rarely. The model
  also ignored similar advice before (see the PR #9 EVIDENCE section quoted in the stuck analysis).
  R1 and R2 act on the causes instead.
- An embedding model for dedupe. It needs model calls to aspen on every add. The char-trigram
  cosine already separated the family: family pairs have a median of 0.60 and a minimum of 0.30.
  Pairs not both in the family reach at most 0.33 (114 of those 129 pairs are a family entry
  against an unrelated one).
- Stored thumbnails for humans. If the `run-log` stream (compact per-turn logging) wants pictures,
  use one shared format: the `t40x36q4` array (40×36 pixels, 2 bits a pixel, 360 bytes), keyed by
  the `dhash64` fingerprint and stored once per distinct screen. That is at most 360 bytes times the
  number of distinct screens, about 0.1 MB for 300 screens. The bot itself does not need it.

## Recommendation

1. R1 topic dedupe. It is the cheapest, removes the echo, and costs zero tokens.
2. R2 screen memory, parts (a) and (b) together.
3. Optional R3, if the stuck trips per hour stay low after R2.
4. R2+ only after R2 has shown its effect.

How to judge phase 2: rerun `thoughts` on a window after the deploy. It is working if:

- the share of the window's top theme falls below about 40%,
- goal runs get shorter,
- stuck trips rise above a few per hour while the bot stays on map 0, and
- the run leaves map 0.

## Open questions and limits

- One live notebook and one emulator walk. The thresholds (0.45, 4 bits) may need tuning on other
  screens and other games.
- Positions are sampled once a minute, so "tiles" undercounts short visits.
- The stuck-trip rate under R2 cannot be replayed from logs, because no past frames were stored.
