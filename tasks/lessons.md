# Lessons

- When the owner states a rule for one specific case (e.g. "the player name is pimlo"), write down
  exactly that rule. Do not extend it with "my call" rules for neighbouring cases (other names,
  nicknames) they didn't ask about; leave those unstated for the bot or builder to handle.
- Before picking the software that runs on one of the owner's machines (a model server, a service
  manager), check what is already installed there and ask which tool they use. Don't assume a new
  stack: aspen already ran LM Studio when the plan proposed PrismML's llama-server.
- Stopping an agent does not stop the background programs it launched. After stopping one, list
  processes for the commands it started (`ps -axo pid,ppid,etime,command | grep <module>`) and kill
  the orphans by PID. An orphaned experiment ran 90 minutes against aspen and skewed every timing
  taken meanwhile.

## Interface docs are not "setting the bot up for success" (2026-11-09)
- Mistake: under the owner's "don't set it up for success" rule I gave the models one-line prompts
  that never said the goal (beat the game), how presses/holds work, or how the notebook, routines,
  memory reads and fast questions are written. The owner had to point out the models weren't prompted
  properly.
- Rule: game knowledge (names, maps, strategy for a specific game) is off limits; the bot's own
  interface (goal, controls format, every tool it can call, feedback it gets) must be fully documented
  in its prompt. Before any model experiment, read the exact prompt the model sees and ask: could a
  smart human who has never seen this game use every tool from this text alone?

## "Going to bed" means rule, don't ask (2026-11-09)
- Mistake: after the owner said they were going to bed and to iterate without them, I put a design fork
  (fast-layer direction) and a cleanup choice to them through the question tool. They had to repeat that
  they were asleep.
- Rule: once the owner says they're away, make every decision a ruling (logged with "cost if wrong"),
  pick the recommended option, and keep going. Only the four hard stops (irreversible/destructive
  beyond what they already approved, security-sensitive, outward-facing beyond their allowance, or every
  path a guess) wait for them; batch those for the morning summary.

## Coordinators split work; streams investigate (2026-11-09)
- Mistake: in an Orca worktree-delegation session the coordinator diagnosed the Laya question itself
  (reading live data and explaining the behaviour) instead of handing it to a stream. The owner
  corrected it.
- Rule: Coordinator sessions (Orca worktree delegation): the coordinator does not investigate.
  Root causes, live-data reads and explaining behaviour belong to the stream orchestrators; the
  coordinator looks only far enough to split file ownership and puts why-questions into a stream
  brief.
- Rule: before reporting work that touches a game plug-in (src/pimlo/games/) or anything it feeds, run
  `uv run pytest -q -m rom` as well as the default suite. The default run deselects the ROM tests, so a
  green default suite hid three ROM tests that still expected the old fact sentences (agnostic-prompts,
  2026-11-10).
- Rule: "agnostic" covers genre concepts, not only game names. Party, creature, level, HP and battle are
  role-playing-game structure; generalise them into neutral records (entities with stats, counters) and
  ban the words in product text, as was done for badges.
