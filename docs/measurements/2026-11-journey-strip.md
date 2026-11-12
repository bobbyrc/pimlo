# What replaces the JOURNEY strip (mockups, 2026-11-12)

The owner: "I think the journey bar at the bottom is wasted space, we could use that for better info."

## Why the strip underperforms

Live run `qwen3-8-flash-next-20261112-120814`, last hour, at 14:00 (2 h 25 min of play, 828 turns):

| | Last hour |
|---|---|
| Turns | 187 (about 3 a minute) |
| Turns that reached a new screen | 45 |
| Thumbnails the strip kept | 12 (54 in total), in bursts: the median gap is under a minute, the longest 17 min |
| Age of the oldest thumbnail shown | 145 min |

- The strip shows 7 thumbnails spread evenly over everything kept since the start. Most of what a viewer sees
  is hours old, and the picture changes only when a thumbnail is kept, about once every 5 minutes on average.
- Per minute a viewer learns almost nothing from it: a counter that ticks a few times a minute and, now and
  then, a new small picture of a screen they just watched on the big game picture.
- What viewers ask, whether the last move did anything and whether it is making progress or going in
  circles, is already in the events: every `turn_start` carries `screen_changed`, `screen_new`,
  `screen_seen` and `press_outcomes`. Nothing on stream shows it.

## Two directions

Rendered through the real overlay (with the thinking bubble of PR #79) from a copy of the live run; only the
band is replaced (`docs/measurements/journey_mockups.py`). The moment shown is 9 s into a turn's thinking,
which is the most common state now that turns take 30–70 s. Files: `2026-11-journey-mockups/`.

| | File |
|---|---|
| Today | `journey-today.png` |
| **D1: Move tape** | `journey-D1-move-tape.png` |
| **D2: Progress here** | `journey-D2-progress-here.png` |
| Phone (each at 640 px) | `journey-phone-compare.png` |

- **D1, "Move tape":** the last 3 finished moves as cards. Each shows its age, its keys as runs, an outcome badge
  (NEW SCREEN, CHANGED or NO CHANGE) and one mark per press for whether the screen changed. The screens-found
  counter stays at the left. It changes every turn.
  - Weakness: in this run 171 of 187 moves changed the screen, so most cards read CHANGED. The newest card
    repeats the bubble's "Last move" line, and the per-press marks are too small for a phone.
- **D2, "Progress here":** three cells.
  - **Screens found:** the count, with a bar per 5 minutes of new screens over the last hour.
  - **This screen:** "seen 5× before" or "new screen", plus whether the last move changed it (amber when it
    changed nothing).
  - **Last new screen:** its thumbnail (the screen the overlay kept at that turn's start), "10 min ago", and
    the count in the last hour.
  - It changes every turn, and its primary text is 28–44 px, so it stays readable on a phone. It answers
    "is it getting anywhere?" at a glance: a flat sparkline, "seen 12× before" and "last new screen 25 min
    ago" say "going in circles" without any game knowledge.

Constraints both meet:
- the band keeps its box, so the layout does not move;
- the operator toast still replaces the band for its 30 s;
- the "looking at this screen" tag sits on the border above the band, clear of its content;
- everything comes from run data (events, screens.json, the overlay's own turn-start screenshots).
- Framework mode, for later: D2's equal cells can become one cell per agent, and D1's cards one row per agent.

**Thumbnails of screens found:**
- D2 keeps the one that matters, the last new screen.
- The full journey could live on the admin page, or as a short recap when the stream starts. Neither needs
  stream space all the time.

**Recommendation: D2.** It tells a viewer whether pimlo is making progress, the question the strip only hinted
at, and it does not repeat the bubble. D1's outcome information is mostly "CHANGED" in practice. The one D1
signal worth keeping, whether the last move changed the screen, is in D2's middle cell.

Rerun: `uv run python docs/measurements/journey_mockups.py <run copy> <history turns-*.jsonl> <out dir>`.
