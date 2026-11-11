# Admin redesign — phase 1 (design only)

Two directions for `src/pimlo/admin_static/`, for the owner to pick. No product code changed.

Rebuild and render (needs the installed Google Chrome):

```
uv run python docs/measurements/2026-11-admin-redesign/build.py
uv run --no-project --with playwright python docs/measurements/2026-11-admin-redesign/render.py
```

`before-1440.png` / `before-390.png`: the live admin on apple, 2026-11-10 22:10, read through an SSH
tunnel (no controls pressed). Mockups use the same tokens and components as `app.css` and a real
frame and real run text from that moment.

## What is wrong with the current page

Measured on the live page at 1440 px and 390 px wide.

1. **Settings are filed under Models.** All 14 run switches sit in one flat list inside the
   Models card, so that card is ~1,600 px tall at 1440 and ~1,500 device px on a phone. There
   is no grouping (prompt aids, controls, notebook rules, game facts), no count of what is on, and
   nothing shows which switches differ from their default or are still awaiting the owner's
   review. "Fact names" only modifies the other facts but looks like a peer.
2. **Ragged desktop grid.** The right column (Models + switches) runs to y≈2,440 while the left
   column (Latest turn) ends at y≈1,100: ~1,300 px of empty page under Latest turn.
3. **The struggle is hard to see.** Only one turn is shown. To see the last few presses, stuck
   trips or escalations you open Events, where `turn_start` rows are half the list. Stuck and
   escalated counts live only in the Progress tiles further down.
4. **Run management and prompts are buried** in a tab strip ~3,900 px down. The run chip in the
   top bar looks like a button (title "Runs") but does nothing: it has no handler.
5. **Status is said three or four times.** "Playing", "Taking a turn · 35B" (top bar) and
   "Taking a turn · 35B · 9 s" (turn card), "On air", the feed's "LIVE" badge and the runs
   table's "on air". "up 1h 55m" has no label (it is the service uptime).
6. **Model names are inconsistent**: "35B" in pills, `ornith-1.5-35b-a3b` in the turn card, and
   "Slow brain"/"Escalation" in Models with the role colours (teal/amber) used only there.
7. **Disabled primary buttons look pressed.** "Apply · next call" and "Save" at 40% opacity read
   as a selected violet state, not as "nothing to apply".
8. **Phone width.** The page is ~5,700 CSS px tall. The top bar clips the "Playing" pill at the
   right edge. The loaded-models list wraps `google/gemma-4-26b-a4b-qat` across two lines and drops
   its badge under it. The 14 switches come before Progress and the notebook.
9. **Nested scrolling.** The notebook's three columns each scroll inside a 560 px box inside the
   scrolling page; the events list and prompt list do the same.
10. **Clutter and dead space.** The milestones-by-turn chart is a flat line at 0 for the whole run
    so far (200 px). The sound hint is permanent text. "Latest turn" and "Last turn, as the model saw
    it" are the same turn shown in two places with two names.

## Direction A — one page, regrouped (`a-1440.png`, `a-390.png`)

Keeps today's single scrolling page but orders it by what the owner does.

- **Watch:** the frame and the latest turn side by side (what pimlo sees next to what it thought),
  then a full-width **Recent turns** trail: time, model (role colour), presses, thought, latency,
  with stuck, escalation, operator and failure rows marked inline.
- **Steer:** the chat is a sticky right rail, always on screen while scrolling.
- **Run setup:** Models (compact; loaded instances as a small "Loaded on aspen" box) next to an
  **Experiment** card: switches in four groups with "n / m on", "changed" and "awaiting review"
  tags, and "7 of 14 on · 2 changed from default" in the header. Game names become a sub-switch
  under the facts.
- Then Progress, then the existing Notebook / Events / Runs / Prompts tabs. The run chip opens
  the Runs tab.
- Phone: feed, chat, latest turn, trail, models, experiment (first group open, the others
  collapsed to one line naming what is on), progress, tabs.

## Direction B — workspaces (`b-live-1440.png`, `b-experiment-1440.png`, `b-live-390.png`, `b-experiment-390.png`, `-full` variants)

The top bar gains a second row: **Live · Notebook · Experiment · Runs · Prompts · Events**.

- **Live** fits one 1440×900 screen with no scrolling: frame plus a compact progress strip, the
  turn column (latest turn and the trail), and the chat as a full-height column.
- **Experiment** is its own page: Models on the left, the grouped switches on the right with room
  for the list to keep growing.
- Notebook, Runs, Prompts (with "as the model saw it") and Events each get a full page. Full
  Progress opens from "Details".
- Phone: a bottom tab bar (Live, Steer, Notebook, Experiment, More). Steer is a full-height chat
  with the composer at the bottom, and its tab shows the queued-message count.

## Recommendation: B

Watching and steering (the most common work) fit on one screen with no scrolling, and the trail
shows the struggle without opening Events. Experiment setup is occasional and grows with each new
aid; on its own page it no longer pushes the watch view down. The phone gets a usable chat. Cost:
one more click to flip a switch while watching, and a larger diff (hash routes for the pages; the
same endpoints).

A is the lower-risk choice: a smaller diff that fixes most of the problems above but keeps a long
page.

## Same in both

- One status cluster: `● Playing · turn 1,857`, `35B thinking · 4 s`, `On air`, `service up …`.
- Role colours wherever a model appears (slow teal, escalation amber).
- Disabled primary buttons drawn as plain outlines.
- Every capability and endpoint stays as it is.

## For the owner to decide

Additions (from data the page already polls; no new endpoints):
- the recent-turns trail;
- "changed" and "awaiting review" tags. The review list would be written into `app.js` from
  AGENTS.md: `goal_staleness`, `movement_summary`, `button_labels_note`.

Possible removals or demotions:
- hide the milestones-by-turn chart until the first milestone;
- move the sound hint into the mute button's tooltip;
- show the in-flight turn pill once per view instead of twice.

Bugs that phase 2 would fix as part of the redesign: the dead run chip, the clipped phone status
pill, and disabled buttons that look pressed.

## Phase 2: built (owner picked B; trail and review tags yes; chart and sound hint kept)

Side by side, mockup left and build right: `compare-live-1440.png`, `compare-experiment-1440.png`,
`compare-live-390.png`, `compare-experiment-390.png`. Every page as built: `after-*.png`
(`after-live-marks-1440.png` shows stuck, escalation, operator and failure rows in the trail, from
synthetic events appended to the local copy).

How the screenshots were taken: a local admin against a copy of the `pure ornith 2h bench` run dir
(no bot, no LM, apple untouched):

```
uv run python docs/measurements/2026-11-admin-redesign/preview.py /path/to/run-copy 8799 --turn-in-flight
uv run --no-project --with playwright python docs/measurements/2026-11-admin-redesign/shoot_after.py
```

Differences from the mockup, on purpose:
- The models card keeps today's "in use" / "changed" badges.
- The loaded-models box says "Loaded in LM Studio": the page does not know the host's name.
- The feed keeps its sound hint, on its own line under the volume control (owner ruling).

Routes are `#/live`, `#/steer`, `#/notebook`, `#/experiment`, `#/runs`, `#/prompts`, `#/events`,
`#/progress`. With a plain `#experiment` the browser jumped to the element of that id.
`#/steer` is the phone's full-height chat; on a desktop it shows Live.

Known trade-off: the mute and volume controls live in the feed card, so on other pages
(and on the phone's Steer page) game sound keeps playing with no mute on screen. Sound starts muted.
