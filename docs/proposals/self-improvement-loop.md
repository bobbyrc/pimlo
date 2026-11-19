# Self-improvement loop for the harness (proposal, 2026-11-17)

Status: **approved 2026-11-17** with all five recommended choices; revised the same day so the
onett orchestrator only opens a round task (it has no shell), and the task agent does the work.

Goal (owner): "pimlo in Onett [should] be on a self-improvement loop where it consistently tries to
improve the harness around the model to help the model play the game better."

Owner decisions this builds on (2026-11-17): (1) a generic aid that beats the baseline on the
benchmark may be switched on by default without asking, recorded in rule 6 "under the owner's
standing mandate, 2026-11-17" with its bench result; rules 1-5 and 7-10 stay binding; (2) the score
is a fixed benchmark from save states; (3) benches may run all the time, on apple and aspen, the
stream may slow down or pause; local models only, $0 remote spend.

## In one paragraph

A small queue runner on apple (`python -m pimlo.benchmark serve`, kept alive by a user
LaunchAgent) runs one comparison at a time: the current defaults against the defaults plus one
run setting switched on, as pairs of 300-turn bot runs from fixed save states, two runs at once on
aspen's Ornith while the live bot is paused. It writes one `result.json` per comparison with a
verdict computed by a fixed, pre-registered rule. Every two hours a trigger the owner creates has
the onett orchestrator open one "pimlo self-improvement round" task (unless one is still open);
that task's agent reads the results, records them in `docs/measurements/loop-log.md`, turns a win
into a default (and a rule 6 line), deletes a loser's code, and when no job is pending builds the
next candidate as a default-off run setting whose PR also adds the job file that
asks the runner to bench it. The first eleven comparisons need no new code: they bench the aids that
already exist and are switched off.

## 1. The benchmark

### Games and save states

Save states live outside the repo in `<data_dir>/bench/states/<sha256>.state`; the repo holds only
`bench/manifest.json`, which names each state by id, role, game id and SHA-256 and says where it
came from. A state whose hash does not match is refused. Every state is a raw emulator snapshot
(what `bot._snapshot` writes), so a trial starts with an empty notebook, screen memory and action
memory, the same for both arms.

| id | role | game | source |
|---|---|---|---|
| `red-start` | tuning | PokemonRed-GameBoy | the integration's in-game start state (the bedroom; what `short_bench.py` uses) |
| `red-town` | tuning | PokemonRed-GameBoy | a crash snapshot from the live run on apple, cut when the player is outdoors |
| `red-lab` | held-out | PokemonRed-GameBoy | a crash snapshot from an older Pokémon run (`pokemon-ornith-gemma-fre-…` or `pure-ornith-2h-…`), inside a building |
| `ps2-a` | held-out | PhantasyStarII-Genesis-v0 | a crash snapshot from `ps2-ornith-qwen-2h-bench-…` (whichever of its three shows play, not a menu) |

Comparisons rotate pairs over the tuning states (pair *i* uses tuning state *i* mod 2). The
held-out states are used only to confirm a tuning win (see the verdict), so a change tuned to
Pokémon's opening rooms has to survive a different room and a different console and genre. All
eleven runs on apple keep three snapshots each, so the four states can be cut today; adding one
later is a manifest PR plus a file copy. Recommendation: include `ps2-a`. The alternative (all
four from Pokémon) is cheaper to read but cannot catch a change that only helps one game.

### Turns and models

- **300 turns per trial** (new `pimlo.bot --turns N`: stop after the Nth `turn` event; today the
  bot stops only on game minutes). A fixed turn count, not fixed minutes, so a slow variant is not
  scored on fewer decisions; latency is a guard instead (below). The game still runs in real time,
  as live.
- **Models:** pinned in the manifest, today `ornith-1.5-35b-a3b` for both roles, what the live run
  uses (43 of its last 600 turns escalated, all on Ornith). Thinking off. No fast loop (`--no-laya`),
  no operator messages, prompt registry defaults (each comparison has its own fresh data dir, so the
  live prompt overrides and spend file are never read).
- **$0:** the runner refuses a manifest or job whose model is remote (`model_profiles.is_remote`).

### The score, from a run's files

Per trial, computed by `benchmark.py` from the run folder (events read through
`progress.read_events` and `event_kind`, totals from `progress.json`):

| measure | from | role |
|---|---|---|
| `new_screens` | `turn_start` events with `screen_new: true`, up to the 300th `turn` | **primary** |
| `turns` | `turn` events | must reach 300, or the trial is unfinished |
| `stuck` | `stuck` events | guard |
| `turn_failures` | `turn_failed` events | guard |
| `latency_median_s` | median `latency_s` of `turn` events | guard |
| `areas`, `milestones` | entries with `reached` in `progress.json` (only games with a probe) | guard |

New screens is the only measure every game has (fingerprint-based, `screens.py`), and it rises
with real exploration while a menu loop exhausts quickly. Areas and milestones come from the
game's probe, so they exist for Pokémon only; on 300 turns they barely move (all ten trials of the
last bench had 0 milestones), so they guard against a variant that finds screens by leaving the
game world but cannot carry the score. A weighted composite was considered and rejected: the
weights would be arbitrary and the probe measures are near zero in 300 turns.

### Noise, repeats and the margin

The only multi-trial baseline so far (`2026-11-screen-now-bench.md`, gemma, 5 trials of 20 game
minutes, defaults) found 65, 46, 48, 37, 42 new screens: mean 47.6, SD 10.6, a coefficient of
variation of 22%. The A/A bench on this setup (2026-11-17, `docs/measurements/loop-log.md`) found a
larger spread: CV 36%, pair differences with SD 32.9 on a mean of about 50 new screens. With that
spread:

- 6 pairs per arm can only show the sign of a large effect.
- 12 pairs detect only gains of about 31% at p < 0.05; 24 pairs detect about 22% (80% power near
  34%), so the owner set the significance stage to 24 pairs (2026-11-18).
- Pairing helps: the two runs of a pair start from the same state at the same time on the same
  server, so state-to-state and load-to-load differences cancel.

**Verdict rule (pre-registered; `benchmark verdict` recomputes it from the run folders):**

1. **Stage 1, 6 pairs on the tuning states.** Loss if the mean pair difference in `new_screens`
   (variant minus baseline) is ≤ 0, or a guard fails. Otherwise continue.
2. **Stage 2, to 24 pairs** (`benchmark.STAGE2_PAIRS`; 12 until the owner raised it on 2026-11-18
   from the A/A spread). Tuning pass if an exact one-sided sign-flip permutation test on the
   24 pair differences gives p < 0.05 (all 2^24 sign patterns, counted per reachable sum, no
   randomness), the median of the
   variant's trials is at least 10% above the baseline's, and no guard fails. Otherwise
   **inconclusive**. (Stopping early only for futility does not raise the false-win rate.)
3. **Held-out, 6 pairs over the held-out states.** Win if the mean pair difference is > 0 and no
   guard fails. Otherwise **inconclusive (held-out)**.

**Guards**, on medians over the trials of a stage: `stuck` not more than 20% higher (and at least
1 higher), `areas` and `milestones` not lower, failed turns not more than 5 percentage points
higher as a share of turns, median latency not more than 30% higher (fixed turns would otherwise
hide a variant that halves turns per hour on stream).

**Unfinished trials:** a trial that exits non-zero, or runs past 60 minutes (3× the expected 19),
is killed by PID and rerun once; a second failure makes the comparison **incomplete**, reported
with its numbers and never adopted.

The first real baseline bench (after the build) was an A/A comparison: defaults against defaults,
12 pairs (the stage-2 count at the time; a later A/A job runs `STAGE2_PAIRS`). It measures this setup's own spread on Ornith at 300 turns, and the verdict must come out
"loss" or "inconclusive". If the spread is much larger than 22%, the pair counts above are raised
before the loop starts (the owner is told). It was 36%: verdict inconclusive, and the owner raised
stage 2 to 24 pairs.

### Wall time

Measured on the A/A: a pair of 300-turn trials run at once takes about 28 minutes (12 pairs in 5.7 h,
4.0-5.1 s per turn).

| outcome | pairs | wall time |
|---|---|---|
| loss at stage 1 | 6 | ≈ 3 h |
| inconclusive at stage 2 | 24 | ≈ 11.5 h |
| win (with held-out) | 30 | ≈ 14 h |

So about one to eight comparisons a day: eight when every candidate loses at stage 1, one or two
when they reach stage 2.

### Result file

One per comparison: `<data_dir>/bench/results/<id>/result.json` (written atomically), next to
`runs/<arm>-<pair>/` trial folders. Trial folders older than 14 days are deleted by the runner;
`result.json` is kept (and copied into the repo by the loop, below).

```json
{
  "version": 1, "id": "2026-11-18-movement-summary", "job": "bench/jobs/2026-11-18-movement-summary.json",
  "commit": "3e97d17…", "started": "…", "finished": "…",
  "variant": {"movement_summary": true}, "baseline": {},
  "models": {"slow": "ornith-1.5-35b-a3b", "escalation": "ornith-1.5-35b-a3b"}, "turns": 300,
  "trials": [{"arm": "variant", "pair": 0, "stage": "tuning", "state": "red-start", "done": true,
              "attempts": 1, "new_screens": 51, "turns": 300, "stuck": 17, "turn_failures": 0,
              "latency_median_s": 2.3, "areas": 2, "milestones": 0}],
  "stages": {"tuning": {"pairs": 12, "mean_diff": 6.1, "p": 0.031, "median_gain": 0.14,
                        "guards": {"stuck": "ok", "latency": "ok"}},
             "held_out": {"pairs": 6, "mean_diff": 3.2, "guards": {}}},
  "verdict": "win", "reasons": ["tuning p=0.031 < 0.05", "held-out mean +3.2"]
}
```

The JSON also carries `setting` (the switch under test, null for an A/A job), `hypothesis` (from
the job file), `existing_aid` (true for the eleven switches in `benchmark.EXISTING_AIDS`) and `note`
(why an unfinished comparison stopped, e.g. a model not loaded).

`verdict` is one of `win`, `loss`, `inconclusive`, `incomplete`, `refused` (the job broke a guard
before any trial ran: unknown setting, remote model, a protected path changed).

## 2. How benches run on apple

**Where:** apple. The loop's agents already live there (onett), the runner needs the live
service's admin port on localhost, and apple has room: 16 GB with about half free, the live
service at about 150 MB, and each bench bot (stable-retro in process) about the same. hyperion
would also work (earlier benches ran there) but is a development machine, not always on.

**The live bot is paused during a comparison (recommended).** aspen's LM Studio runs Ornith with
16,384 tokens of KV cache shared by up to 4 parallel requests, and the live run's prompts are
about 4.1k tokens (more at p90). Two requests fit; three overflowed at a smaller context before
(AGENTS.md: "Ornith at 8192 failed whenever a second request arrived"). Pausing the live bot
leaves exactly the two bench requests, and it also keeps the rule "never bench against the model
the live stream is using" true. The stream stays up and shows the paused game. With a full queue
the live bot is paused most of the day; the owner said that is acceptable.
*Alternative:* live keeps playing and the bench runs one trial at a time (about half the
throughput: a win takes about 28 h), with the bench sharing the live model's context.

**Who owns aspen:** the live service. Its model manager keeps the role models loaded (it stays
running while paused). The runner never loads or unloads a model: before each trial it reads
LM Studio's model list (`pimlo.lmstudio`) and stops the comparison as incomplete if the pinned
model has no instance, because a request to an unloaded model would make LM Studio load it on
demand and unload the live model. `pimlo.bot` does not manage models either.

**Start, stop and leftovers:**

- `deploy/apple/com.bcraig.pimlo.bench.plist` (user LaunchAgent, allowed without asking) runs
  `deploy/apple/bench-forever.sh`, a loop like `run-forever.sh`: `git fetch` and a detached
  checkout of `origin/main` in its own worktree `~/code/pimlo-bench`, `uv sync --frozen`, then
  `uv run python -m pimlo.benchmark serve --one`, which runs the oldest pending job to the end and
  exits (or exits at once when nothing is pending; the loop then sleeps 10 minutes). So each
  comparison runs from one commit, the latest main when it starts: the baseline is always the
  current defaults.
- Planner URL: aspen's Tailscale address (a launchd Homebrew Python cannot reach LAN addresses).
  History archive: unset, so it stays inside the trial folder (no TCC prompt for `/Volumes/Data`).
- Each trial is a child `pimlo.bot --turns 300 --no-laya --run-dir …` in its own session; its PID
  goes to `trial.pid`. Stopping (`launchctl bootout`, or SIGTERM) kills the children by those PIDs
  (TERM, then KILL after 12 s), resumes the live bot if the runner paused it, and leaves the
  comparison unfinished; the next start resumes it (finished trials are kept, unfinished ones are
  rerun). On start, a `trial.pid` whose process is still alive is killed only if its command line
  names that trial's run folder.
- Pausing: the runner sends `pause` to the live admin (`POST /command`) and writes
  `<data_dir>/bench/paused-live` with the live run id. It sends `resume` only if it wrote that
  marker; a pause the owner made is never undone. A stale marker found at start is resolved the
  same way.
- `python -m pimlo.benchmark status [--json]` prints the running comparison (stage, pairs done,
  current trial PIDs and the age of their newest event, so a stall is visible), pending jobs and
  the last results.

**Live adoption (recommended):** after a comparison and before resuming the live bot, the runner
(1) deploys main to the live checkout when `~/code/pimlo` is clean and behind `origin/main`
(`git pull --ff-only`, `uv sync`, `launchctl kickstart -k` the pimlo LaunchAgent: the deploy
restart pimlo's rules allow), and (2) sets on the live run each setting listed in
`bench/adopted.json` whose live value differs (`POST /settings`). Step 2 is needed because a run's
`settings.json` stores every key once anything was flipped (the live run's does), so a new default
never reaches it on its own. *Alternative:* wins reach the live run only when the owner flips them.

## 3. The loop

**Who picks the next hypothesis:** a coding agent in an onett task, started by the onett
orchestrator on a schedule trigger every 2 hours (below). Not an onett goal: a goal is one
objective with a turn budget, while this is open-ended and mostly waiting on benches; a schedule
wakes up, does one round, and stops. Not a pimlo-side runner: picking and building a change is
coding-agent work, which is what onett is for.

**The orchestrator only opens the round.** Its one pre-approved tool is the `onett` CLI (no
shell, no `uv`), so each firing does exactly two things:

1. `onett task list --project pimlo --status queued,running,review,awaiting_approval,merged,deploying,blocked`:
   if any listed task is titled "pimlo self-improvement round", the previous round (or its PR) is
   still open: stop. A blocked round therefore holds the loop until the owner looks at it. A round whose PR has
   merged but whose task has not reached done still counts as in flight (`merged` and `deploying`
   are listed for that).
2. Otherwise `onett task create --project pimlo --kind improve --title "pimlo self-improvement
   round" --body '…'` with the round's steps (the body is in section 5), and stop.

**One candidate in flight, plus one queued.** The bench is the bottleneck (one comparison at a
time). One queued job keeps the bench busy while the next candidate is built; more would pile up
default-off code that may be deleted. The rule needs no counter of its own: only one round task
exists at a time (step 1 above), and a round builds only when no job is pending (a comparison may
be running: that is the one in flight, and the new candidate becomes the one queued).

**The round task** (an onett task agent in a worktree of onett's pimlo clone, so the bench folder
is found from `HOME` through pimlo's data dir, `~/.local/share/pimlo/bench/`, never from the
repo). It runs `uv run python -m pimlo.benchmark status --json` and then does exactly one of the
following, in one PR:

1. **Record finished results.** For each finished comparison whose id is not in the loop log:
   copy its `result.json` to `docs/measurements/loop/<id>.json`, add a row to
   `docs/measurements/loop-log.md`, delete the job file, and by verdict:
   - **win:** flip the default in `run_settings.DEFAULTS` and the `def` in `admin_static/app.js`,
     update the AGENTS.md run-settings row, append to rule 6 "`<setting>` (on by default under the
     owner's standing mandate, 2026-11-17; bench `<id>`: new screens +X% over 24 pairs, p=…,
     held-out +Y)", and add the setting to `bench/adopted.json`;
   - **loss, inconclusive, incomplete, refused:** for a new candidate, remove the switch and its
     code, add the name to the dropped-keys list, and log the commit where the code lived so it
     can be revived; for an existing aid (`benchmark.EXISTING_AIDS`), leave the switch as it is,
     off.
2. **Build the next candidate**, only if there was nothing to record and no job is pending: pick
   the next idea (the loop log's "Ideas" list first, then a new one from reading recent
   tuning-state trial folders: what the model got wrong, where it looped), check the log that the
   same idea was not already tried, and add it behind a new boolean run setting (default off, with
   a test and an admin entry, no AGENTS.md edit) plus `bench/jobs/<id>.json` naming the setting and
   a one-line hypothesis. When this PR merges, the runner picks the job up from `origin/main`.
3. **Nothing to do** (a comparison running and a job pending, or the bench not reachable): end
   with no change and no PR.

**Daily line.** The first PR of a New York day (by the loop log's last daily line) also adds
`YYYY-MM-DD: tried N, won W, lost L, inconclusive I, refused R; running …; now on by default: …`.
A day with no PR has no line; the "Now" block and `benchmark status` still show the state.

**Why jobs travel in the repo:** the candidate's own PR carries its job file, so the request to
bench it is reviewed with the code, merged with it, and pinned to a commit, and the runner needs
nothing but `git fetch`. Results travel back through `<data_dir>/bench/results/` and the
`status --json` command, and enter the repo through the recording task.

**Loop history:** `docs/measurements/loop-log.md`: a "Now" block (on by default via the loop,
running, queued), the comparisons table (id, setting, hypothesis, verdict, key numbers, link to
the copied result), the ideas list, and the daily lines. The 2026-11-12 `screen_now` bench is
imported as its first loss.

**First queue (no new code):** the existing default-off generic aids, one job each: `press_cap`
(the live run already has it on), `movement_summary`, `fixed_region`, `press_locations`,
`press_outcomes`, `before_after`, `reflect`, `show_removed`, `halve_keeps_start`,
`thinking_escalated`, `thinking`. That is about three days of bench time. Excluded: `facts_*`
(rule 1's carve-out; the owner's end goal is that the bot works facts out itself),
`emulator_service` (infrastructure, not an aid), `button_labels_note` (a brief text the owner asked
to review), `screen_now` (already lost). For these existing aids, a loss leaves the switch in place
(off) instead of deleting it, since the owner approved them individually.

## 4. Guards

- **Owner rules.** A candidate may add only a boolean run setting, its code and test, its admin
  entry and its job file. Before benching, the runner diffs the commit that added the job file
  against its parent and refuses the job (verdict `refused`) when it touches a protected path:
  `src/pimlo/games/`, `src/pimlo/model_profiles/`, `tests/test_no_game_knowledge.py`,
  `AGENTS.md`, `src/pimlo/screens.py`, `src/pimlo/progress.py`, `src/pimlo/benchmark.py`,
  `bench/manifest.json`, `bench/adopted.json`. Two kinds of job skip
  this check: an A/A job (no setting, so no code under test) and a job added in the same commit as
  `bench/manifest.json` (the eleven existing-aid jobs, which arrive with the scorer). The check finds
  the commit that added the job file on main's first-parent line, so a merge commit's whole diff is
  checked; a later candidate cannot rewrite that history.
  That covers rule 1 (no game data), rule 7 (no model data), and the scorer (a candidate cannot change how it is scored). Rules that a diff cannot show
  (the harness never presses a button, no rewinds, no RAM writes, aspen serves LLMs only, player
  name) are stated in the trigger prompt and checked by onett's review; a candidate that would need
  any of them relaxed is written up for the owner as a proposal file instead of built.
  `tests/test_no_game_knowledge.py` stays in the full suite, which onett's checks run on every PR.
- **Tuning to one state:** two tuning states rotated, two held-out states (one another console)
  that a win must also improve on; the loop's idea step reads only tuning-state trial folders.
- **Gaming the score:** the scorer files are protected, and the guards (stuck, areas, milestones,
  failed turns, latency) catch a variant that gets screens by breaking something else. The protected
  paths cover the scorer, not every input to it: bot.py emits the events it counts and every candidate
  edits it and run_settings.py, so a candidate that changes how turn, turn_start or stuck events are
  emitted is caught by onett's review and the round instructions, not by the path check. Screen
  recording is now checked deterministically: a candidate whose bot.py diff touches the screen_new flag or the screens.visit, fingerprint( and self.screens calls is refused, and a trial whose screen_new count disagrees with the protected screens.json fails the "screens" guard.
- **False wins:** about 5% of no-effect candidates pass stage 2; the held-out step drops about half
  of those. Every win carries its numbers into rule 6 for the owner's later review, and the owner
  can turn any of them back off.
- **Spend and aspen:** local models only, refused otherwise; the bench never loads models.
- **What the owner sees:** the daily line and the "Now" block at the top of the loop log, each
  recording PR (onett), and `benchmark status` on apple.

## 5. What onett needs

Owner-created (the stream will not touch onett's config or instance).

**Precondition: pimlo's `setup` and `checks` in onett's config.** pimlo has no GitHub Actions
workflows and its onett policy auto-merges every risk level once review and checks pass, so
onett's checks are pimlo's only CI. Without them a candidate (or a recording PR that deletes
code) would merge untested. The loop must not be started before these are set:

- `setup`: `uv sync --extra mcp`
- `checks`: `uv run pytest -q` (includes `tests/test_no_game_knowledge.py` and
  `tests/test_no_model_names.py`; the ROM, Laya and aspen markers are excluded by default)

**Trigger:** project `pimlo`, cron `0 */2 * * *`, time zone `America/New_York`. Prompt:

```
You start one round of pimlo's harness self-improvement loop. Use only onett commands.

1. Run: onett task list --project pimlo --status queued,running,review,awaiting_approval,merged,deploying,blocked
   If any task in the list is titled "pimlo self-improvement round", stop now and do nothing else.
2. Otherwise run exactly this one command, then stop:
   onett task create --project pimlo --kind improve --title "pimlo self-improvement round" --body 'One round of the harness self-improvement loop. Read AGENTS.md (owner rules 1-10 are binding) and docs/proposals/self-improvement-loop.md section 3. Run: uv run python -m pimlo.benchmark status --json. Then do exactly one thing, in one PR. (a) If a finished comparison is not yet in docs/measurements/loop-log.md, record every such one as section 3 step 1 says: win flips the default, adds the AGENTS.md rule 6 line with the bench numbers and the bench/adopted.json entry; any other verdict removes a new candidate switch and its code (an existing aid stays, off) and logs the commit. (b) Else, if no job is pending, build the next idea from the loop log Ideas list (or a new one from recent tuning-state trial folders) that the log does not show as tried: one new boolean run setting, default off, with a test, an admin entry and bench/jobs/<id>.json. It must be generic (no game, genre, console or model words or data), must not press buttons for the model, rewind, write RAM, or touch the protected paths in section 4. An idea that needs an owner rule relaxed is written up in docs/proposals/ instead. (c) Else end with no change. Add the daily line to docs/measurements/loop-log.md in the first PR of a New York day. Never call a remote model, never edit AGENTS.md outside a recorded win, never stop, pause or restart the live pimlo service or the bench runner.'
```

## 6. What gets built after approval

- `pimlo.bot --turns N`.
- `pimlo.benchmark`: `serve --one`, `status [--json]`, `verdict RESULT_DIR`, the per-trial score,
  the pre-registered verdict and guards, `result.json`, the protected-path check, the model and
  remote checks, live pause/resume and adoption; built on the existing `report`/`analyze` code.
- `bench/manifest.json`, `bench/jobs/` (the first-queue jobs), `bench/adopted.json`;
  `deploy/apple/bench-forever.sh` and the LaunchAgent plist; the four states copied on apple.
- `docs/measurements/loop-log.md` (with the `screen_now` loss imported), AGENTS.md rule 6 standing
  mandate text, a run-settings note on adoption, README and "Where to look" rows, tests.
- One real A/A baseline comparison on apple and aspen, numbers in the PR and the loop log.

## Choices for the owner (all five decided 2026-11-17: the recommended option)

1. **Live during benches:** pause the live bot, two trials at once (recommended) / keep live
   playing, one trial at a time.
2. **Losing new candidates:** delete the switch and its code (recommended) / keep it, off.
3. **First queue:** bench the existing default-off generic aids first, a win flips them on
   (recommended) / only new aids are in scope.
4. **Held-out states:** include a Phantasy Star II state (recommended) / Pokémon states only.
5. **Live adoption:** the runner deploys main to the live checkout and applies won settings to the
   live run between comparisons (recommended) / the owner applies wins by hand.
