# Run counters in the strip; a side panel for one agent or three (mockups, round 2, 2026-11-12)

The owner, on round 1: "'screens' is not very interesting to the viewer. Maybe we could move the info on the line
with the played time to that section and make more room on the side for the now 3 agents we will have running
in the Ben experiment. We need some cool visualizations of the work they are all doing."

The three roles come from the framework-mode design (branch `bobbyrc/framework-mode`,
`docs/superpowers/specs/2026-11-12-framework-mode-design.md`):
- **player:** presses, directly or by calling a tool;
- **builder:** writes tools from the player's turns and the tools' run results;
- **coordinator:** keeps the rule-book, writes a note to the player and requests to the builder, answers the
  operator, and takes stuck escalations.

What a viewer sees comes from that spec's events: `role_start`, `role_turn`, `tool_defined`, `tool_run_start`,
`tool_progress` and `tool_run`, plus today's player events.

**Data.**
- Single-agent frames use the live run's real events, notebook, progress and screen (`qwen3-8-flash-next-20261112-120814`,
  9 s into a turn's thinking).
- **Three-agent frames are illustrative.** The tools, notes, messages and counts are made up in the shape of the
  spec's events, because the experiment is not built yet.
- Every frame is rendered through the real overlay: 6× game picture, bezel, game tag
  (`docs/measurements/team_mockups.py`).

| | Single agent (framework mode off, today) | Three agents (illustrative) |
|---|---|---|
| **A: Lanes** | `2026-11-team-mockups/team-A-single.png` | `team-A-team.png` |
| **B: Team feed** | `team-B-single.png` | `team-B-team.png` |
| Phone, all four at 640 px | `team-phone-compare.png` | |

## The strip: run counters

The strip under the game takes the counters from the top of the side panel, and **screens is dropped**.
- **Single agent:** play time, turns, stuck and big model.
- **Three agents:** play time, turns, tools, rules and stuck. "Big model" has no meaning there: a stuck trip
  wakes the coordinator instead of switching the player's model.
- **Strip A:** equal cells with big numbers, and a bar per 5 minutes over the last hour under the counters that
  move: turns per interval under play time, stuck trips, escalations, tool and rule growth.
- **Strip B:** the play clock large on the left, the others as number and label with a thin trend line.

The operator toast still replaces the strip for its 30 s, and the game tag sits on the border above it.

## The side panel

The rule from the bubble work carries over: **a role's text is shown as current only while it is current**.
- A role that is thinking shows what it is working on: its trigger and the thing it was asked about, never its
  previous reply.
- A finished role shows its last output with its age.

**A, "Lanes":** one lane per role, always in the same place, coordinator → builder → player from top to bottom
(the order instructions flow), joined by a rail.
- **A lane that is working lights up** in its role colour: the builder thinking, "fixing a tool that failed" with
  the failure it is fixing; the player "DECIDED" with its thought and the running tool chip
  (`▶ walk_until_blocked(dir=RIGHT) · 5 presses of ≤32`).
- **An idle lane** shows its last output with its age: the coordinator's note to the player, 41 s ago, "next in
  4 turns".
- **Below the lanes:** the last 3 messages (who → whom: what) and the tool library as chips: running ▶, being
  fixed (blue outline), working ✓, failing ✗, each with its version. The rule-book count sits beside the tools.
- **Single agent:** the shipped thinking bubble moves up into the counters' old space; then the goal, and three
  notes instead of two.
- On the game picture, a teal edge and the tag "tool walk_until_blocked · 5 presses" show that a tool, not the
  model, is pressing now.

**B, "Team feed":** a presence row, a NOW card, a feed and growth charts.
- **Presence row:** one card per role, lit while it works ("pressing 5", "THINKING 14 s", "next in 4 turns").
- **NOW card:** only what is in flight. The player runs a tool, its presses ticking in live; the builder is
  fixing `step_until_open v1 → v2`, because of what.
- **"What the team did":** a feed, newest first, with ages. Tool calls, failed results in red, notes, requests,
  tools defined, rule-book additions: the messages passing between the agents as a story.
- **Growth:** the tool library and rule-book counts with a sparkline each over the last hour, plus the latest
  rule correction shown struck through → corrected.
- **Single agent:** the thinking bubble, then "Last moves" (keys → CHANGED / NO CHANGE / NEW SCREEN, plus the
  notebook op), then the goal.

## Recommendation

**Panel A with strip A.** In A each agent always lives in the same place, so a viewer learns "pink is the
planner, blue builds tools, teal plays" in seconds, and a lane lighting up says who is working without
reading. Each lane keeps the bubble's honesty rule on its own, and its text is 26 px, readable on a phone. A's
single-agent panel is the shipped one, moved up, so framework mode off costs nothing new.

B tells the richer story (the feed and the growth charts are the most "cool visualization" parts), but its feed
is mostly small text, and its single-agent "Last moves" list reads CHANGED nearly every turn, as round 1's move
tape did. B's two growth sparklines could replace A's tool chips if the owner wants more motion in A. The two
strips are independent of the panels and can be mixed.

Rerun: `uv run python docs/measurements/team_mockups.py <run copy> <history turns-*.jsonl> <out dir>`.
