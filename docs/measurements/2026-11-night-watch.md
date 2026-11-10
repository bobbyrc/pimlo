# Night watch, 2026-11-09 23:58 to 2026-11-10 08:00

Read-only monitoring of the live run on apple (`first-run-20261109-070832`) and of the night-bench
arms on hyperion. Each arm was a fresh run from zero, one run per arm, so the noise is large.

## Arms compared (cumulative from each arm's start)

| Arm | Change | At 60 min: tiles / steps / areas / new screens / stuck | At end | End |
|---|---|---|---|---|
| CONTROL | main (9B slow brain, memory diffs on) | 17 / 131 / 1 / 63 / 57 | 28 / 215 / 2 / 90 / 131 | 121 min |
| TREATMENT | affordances on, memory diffs off | 16 / 284 / 1 / 75 / 65 | 21 / 603 / 2 / 87 / 144 | 120 min |
| ARM3 | TREATMENT + goal staleness, repeat presses, move-and-see | 0 / 0 / 0 / 19 / 79 | 26 / 377 / 3 / 137 / 135 | 119 min |
| ARM4 | ARM3 settings, gemma-4-26b as slow brain | 16 / 586 / 1 / 63 / 32 | (same, 1-hour arm) | 60 min |

No arm reached a milestone. ARM3 is the only arm that left the starting house (3 areas, most new
screens), although it lost its first hour in the title screen's options menu. ARM4 hit the 180 s
planner timeout 9 times (about 27 of its 60 minutes) and 51% of its turns carried a problem,
mostly notebook `edit` ops with no text (38).

## Live run (before the benches paused it at 00:30)

2/56 milestones, both reached at turn 7,897 (13:01 on 11-09); in Oak's Lab from 21:28 onward,
14,154 turns at 07:45. 00:05-00:30: about 800 turns/h, stuck trips about 70/h (all `unchanged`),
escalations about 36/h, 41% of turns with a notebook problem, mean entry votes 1.19. No fatal,
`history_failed` or `progress_suspect` event all night; stream healthy, `audio_dropped=0`.

## Failure patterns that held across arms

1. **Notebook belief beats fresh evidence.** "SELECT confirms" trapped CONTROL (goal "Select badge
   #2" for 1,093 turns), TREATMENT and ARM3 (SELECT up to 56% of presses). The untried-buttons line
   helped only after a lag.
2. **The naming rule is ignored at the moment of choice.** The 9B (CONTROL) and gemma (ARM4) both
   took a preset name although `brief.py` says to use pimlo.
3. **Walking without coverage.** Affordances raised steps 2-3x but not distinct tiles.
4. **Labels outlive the screen.** Live thoughts named bookshelves "vending machines" for hours; the
   brief's example address `C0F3` became an object ("robot at C0F3", "film reel at C0F3").
5. **Escalation model timeouts.** gemma hit the 180 s timeout on live (23:20, 00:13), in ARM3 (2)
   and in ARM4 (9 in 1 h); each loses the reply after its presses.

## Ideas waiting for owner approval

Escalate on a screen's first sighting (changes rule 7); a coverage hint on stuck trips; a forced
press of an untried button on a long-seen screen.

## Rerun

Copy a run directory off its host (skip `*.bin`, `*.state`), then:

```sh
python3 docs/measurements/night_watch_arms.py <run_dir>          # cumulative at 15/30/60/90/120 min
python3 docs/measurements/night_watch_metrics.py <run_dir> 50    # rates over the last 50 minutes
```

Bench runs were under night-bench's scratch dir, `bench-{control,treatment,ARM3,ARM4}-data/runs/`.
