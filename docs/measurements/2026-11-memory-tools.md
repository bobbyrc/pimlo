# Memory tooling (Plan 4) — live measurements, 2026-11-09

Live on apple, first run (Pokémon Red, the bot is in its starting area), slow brain Bonsai 2 9B.
Each window counts events from `runs/<id>/events.jsonl`. "Per 100 looks" normalises the different
window lengths.

| Per 100 looks | Before Plan 4 (2 h, 1,499 looks) | Plan 4 v1 (30 min, 252 looks) | Plan 4 + fixes (30 min, 250 looks) |
|---|---|---|---|
| Failed votes (id no longer exists) | 28.6 | 40.9 | 32.8 |
| Other rejected notebook ops | 5.3 | 24.6 | 5.2 |
| Entries dropped by the 6,000-char cap | 3.9 | 44.4 | 33.2 |
| Adds that were near-duplicates, counted as votes | — | 9.9 | 44.0 |
| Stuck-flag trips | 3.9 | 1.6 | 5.2 |
| Escalations to the 27B | 1.7 | 0 | 1.6 |
| Looks with an `expect` | — | 99% | ~99% |
| Look latency p50 | 4.9 s | 6.8 s | 6.7 s |

The v1 → fixes changes (bbceb4a):

- **Hex addresses without `0x`.** `parse_address` used `int(s, 0)`, so `"C0F3"`, the format the
  brief tells the model to use, was always rejected. No memory read or `name` op written as
  instructed had ever succeeded. This explains why the bot never named a byte, and so why Laya
  never got a usable fast question.
- **New entries were evicted at once.** Eviction dropped the lowest `(votes, created)`, which is
  always a fresh 2-vote entry, while pre-cap superstitions held 17–22 votes. Now the 5 newest
  entries are protected; after that, the lowest votes and least recent confirmation go first.
  Votes are clamped to 20 on load.
- **Forgiving tools.** `evidence` is optional (41 rejections in v1 were only for missing evidence),
  a vote delta is reduced to its sign, and at most 2 new entries are allowed per turn.

## What it shows

- **The tooling now works.** Rejected ops are back to the old rate, and re-added knowledge
  consolidates into votes instead of piling up as copies. The bot fills in `expect` almost every
  turn, and stopped looping on one identical thought (13 distinct thoughts in its last 20 looks).
- **The 9B's reasoning is now the limit.** It still trusts a superstition ("rapid RIGHT+UP then
  DOWN+LEFT activates things"), adds a new entry almost every turn (so cap turnover stays high),
  and has not named a memory byte in this window. Failed votes are mostly on ids it remembers from
  earlier turns that have since been dropped.
- **Recent turns cost latency.** Showing recent turns adds about 2 s per look (prompt ~4 k tokens).

## Options for the owner

- Make the 27B the slow brain (better reasoning; ~8–33 s per look), or escalate to it more often
  than "stuck twice in a row".
- Show the last 3 turns instead of 6, to win back some latency.
