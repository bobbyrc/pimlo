# pimlo — work tracker

## Docs refresh (2026-11-12)
- [x] README.md and AGENTS.md audited against main and the owner decisions of 2026-11-10 to 11-12: obsolete entries removed; events contract, run settings and gotchas regrouped; README keeps what pimlo is and how to run it.
- [x] **Owner:** approve the owner-rule edits (rules 1, 3, 6, 7 and the merge line) in the docs-refresh PR (approved 2026-11-12; opening PRs needs no approval either).

## Sight-first harness (2026-11-11, owner approved all five)
Why: the models cannot see what their presses did (one still picture per turn, thinking off, notebook
rarely written), and every past comparison was one run per arm. New switches are built default off
so the short benchmark can compare them.
- [x] U1 Eye test: `docs/measurements/eye_test.py` (before/after picture questions, truth from RAM);
      `PlannerClient.complete_json` accepts a list of images.
- [x] U2 Run setting `thinking` (default off): reasoning on, reply limit 4096 tokens.
- [x] U3 Run setting `before_after` (default off): the previous turn's screen is sent with the current one.
- [x] U4 Short benchmark: `docs/measurements/short_bench.py` (N short runs from the in-game start state, summary per label).
- [x] U5 Run setting `reflect` (default off): every 50 turns a notebook-only review turn by the escalation model.
- [x] Final: full suite green (1783 passed; rom 22 passed, 1 xfailed), eye test on the one model loaded on aspen, stub smoke runs of the bench with all three switches.
- [ ] **Owner:** run the real bench arms (base vs `before_after`, then `reflect`) with the live run paused or on a model the stream is not using. Commands in `docs/measurements/2026-11-sight-first.md`.
- [ ] Eye test on the other models (gemma, Ornith, Bonsai): each needs loading on aspen, which unloads the live model.
- [ ] `thinking`: check per model that reasoning plus the turn schema gives valid JSON; on the live Qwen merge it was slow (31-126 s), timed out twice in 9 calls and broke a free-text field.
- Review: results and limits in `docs/measurements/2026-11-sight-first.md`. Nothing here measures play yet.
- Ruling R1: all three switches default off — nothing is measured yet, and the bench needs a clean baseline — cost if wrong: the live run does not benefit until the owner flips them.
- Ruling R2: `thinking` applies to both roles and the reply cap rises to 4096 only while it is on — LM Studio counts reasoning tokens against max_tokens — cost if wrong: cut-off turns, visible as finish_reason "length".
- Ruling R3: the short bench starts from the integration's in-game start state via a seeded snapshot file, not power-on — 20 minutes from power-on is spent in the intro — cost if wrong: it does not measure the title and naming screens.

Spec: docs/superpowers/specs/2026-11-08-pimlo-emulator-bot-design.md (revision 2, approved)

## Plans
- [x] Plan 1 — Foundation (docs/superpowers/plans/2026-11-08-pimlo-plan-1-foundation.md); measurements in docs/measurements/2026-11-plan-1.md
- [x] Plan 2a — Building blocks + experiments (docs/superpowers/plans/2026-11-09-pimlo-plan-2a-experiments.md). All four experiments no-go: memory naming (1, 1b), Bonsai-written Laya questions (2), 9B screen navigation (3). Owner: keep every rule and **stream the struggle**.
- [x] Plan 2b — The live learning loop on these blocks: 9B slow brain (screen-first + memory diffs + notebook, thinking off), 27B when stuck, Laya when a question exists, stuck flag, notebook discipline, crash snapshots incl. notebook. Needs its own threading/frame pacing (planner calls block; apply_press steps up to 180 frames).
- [x] Plan 3 — Stream + supervisor (Cockpit overlay process, ffmpeg → Twitch, LaunchDaemon on apple)
- [x] Plan 4 — Admin web UI (mockups first)

## Open going into Plan 2
- [x] **Laya question style decided:** batched yes/no per option (18/20 valid moves, ~31 ms, high confidence); multiple-choice styles were near chance. See docs/measurements/2026-11-laya-styles.md and spec section 5.
- [x] apple can reach Bonsai with its token (`pytest -m aspen` 2 passed on apple, 2026-11-08).
- [x] Slow-brain latency measured: 9B ~2–14 s/turn, 27B ~8–33 s, thinking off (LM Studio needs reasoning_effort "none").
- [ ] Verify Gen 1 HP values against a real party once the bot has a starter (test currently xfails).

## Deferred minors (final review: "can wait")
- [ ] Validate `PIMLO_PLANNER_TIMEOUT_S` with a clear message when the admin UI makes it editable (Plan 4).
- [ ] Reject non-`http` planner URLs when the admin UI makes the URL editable (Plan 4).
- [ ] Planner deadline timer: join the thread; tolerate the exact-deadline race.
- [ ] Laya: replace the message-text match for the option-overflow error now that `usage` is checked; strengthen the empty-options test; wrap the long comment.
- [ ] Overlay: derive tokens/s from completion_tokens/latency (LM Studio sends no `timings`).
- [ ] Deploy notes: uv ≥ 0.13.7, ROM path, optional `required-version`; note the pyglet 2.x bump.
- [ ] Measurements: relabel risk 5 "measured" (encoder/overlay not yet included); capture a real title-menu frame for fixtures.

## Review (Plan 1)
Delivered: settings/secrets, read-only emulator adapter with raw memory reads (stable-retro source-built for the Game Boy core), Pokémon Red integration (observation-only labels), Laya client with budget/truncation errors, planner client with a hard total deadline, Bonsai 2 27B on LM Studio (aspen, token-protected, survives reboot), probe CLI, measurements. Tests: 42 offline, 7 ROM (+1 xfail), 4 Laya, 2 live Bonsai — all passing on hyperion.

## Deferred minors from Plan 2a (final review: "can wait")
- [ ] memory.py defaultdict read side effect; NoiseFilter threshold boundary tests.
- [ ] press_table: probe `_png` imported privately; recorder ROM test could assert before != after.
- [ ] fast_brain: bad-brace tests omit the adversarial forms; error message lacks the fragment.
- [ ] planner_client: request key order changed for reasoning="on" (harmless); `reasoning` defaults to "on" — Plan 2b should default the slow brain to "off".
- [ ] experiments: unused `s` in laya_authored build_parser; no test of score_with's zero-on-error; guess_test catches apply_press ValueErrors too; screen_nav has no fake-client test and misses a map change reverted within one step.
- [ ] Guard test misses `from . import games` style imports.

## Plans 2b + 3 (MVP) — overnight 2026-11-09, unattended
- [x] Plan 2b live loop: runtime, notebook, stuck flag, slow brain, fast loop, bot orchestrator (all reviewed, fixes merged).
- [x] Game-agnostic player brief (goal, controls, every tool); no console named.
- [x] Fast-vision experiments 4 + 5: screenshots → button within 0.5 s is fast enough (Bonsai 2B 0.16 s, Qwen3.6-35B-A3B 0.33 s) but never beat random exploration, even steered by the slow brain (best 33 vs 35 tiles). Fast layer stays RAM-reading Laya (owner's fallback).
- [x] Plan 3 MVP: frame bus, Cockpit overlay, streamer (ffmpeg/VideoToolbox → Twitch), admin page, service + watchdog. Final whole-branch review done; all Important findings fixed.
- [x] Live on Twitch from apple since 00:37 (restarted 00:48, 00:49, 01:12 for fixes). Kill/resume checks passed.
- [x] pimlo survives apple reboots: user LaunchAgent `com.bcraig.pimlo.agent` (auto-login, FileVault off, aspen via Tailscale). Verified 06:26 reboot: final snapshot on shutdown, resumed 06:28 from it, ~70 s off air. Optional (sudo): `pmset autorestart 1` to come back after a power cut.
- [ ] **Owner:** decide console reset — stable-retro has no reset that keeps the battery save. Options: power-cycle with save carry-over, or add retro_reset to the binding.
- [ ] **Owner:** delete candidates on aspen (your pre-existing models): gemma-4-26B (15 GB; 2 tiles in Exp 4), Qwen3.8-27B GGUF (17 GB; 1.3 s/decision). Keep Qwen3.6-35B-A3B if you want to revisit steered vision.
- [ ] **Owner:** review the admin page and overlay (functional design, no mockup round — ruling R14).
- [ ] Streamer ZeroDivisionError (empty frame from the bus): guarded at three layers, root cause not found (see Plan 3 ledger).
- [x] Laya idle on stream: the 9B wrote one unusable fast question (empty options, no named bytes) → 281 low-confidence hand-backs. Now rejected with feedback, and the brief has a worked fast-question example (c69b138). Watch whether it names bytes.
- [x] LM Studio request logs (~100 MB/day, screenshots inline) pruned after 7 days on aspen.
- [x] Plan 4: runs (create/switch/rename/archive from admin; game catalog from stable-retro + pimlo integrations; legacy run migrated) and memory tooling (edit/merge ops, dedupe-as-vote, vote cap 20, recent turns with `expect`, hex addresses without 0x). See docs/measurements/2026-11-memory-tools.md.
- [x] **Owner:** merge PR #5. Consider the 27B as slow brain or earlier escalation (the 9B's reasoning is now the limit).
- [x] Other consoles: generalise the button set (`notebook.BUTTONS`) and memory regions (`REGIONS["GameBoy"]`) so non-Game Boy games can be enabled in the catalog. Done: buttons, memory map and timings come from `src/pimlo/platform.py` (PRs #46, #49).
- [x] Game audio on stream: the game loop writes samples to `runs/<id>/audio.bin`; the streamer writes exactly rate/fps samples per video frame through a writer thread. Silent when the file is absent. Test: `test_game_audio_run_is_audible_and_locked_to_video`.
- [ ] Parked: collapse repeated fast entries in the action log; lessons sub-label; follower loses the old file's tail on rotation; latched turn_now bypasses backoff; flaky test_streamer::test_killed_ffmpeg_is_restarted under load.

## Session 2026-11-09 afternoon
- [x] Admin redesign (PR #8) and Prompts & context panel (PR #11).
- [x] Prompt registry + anti-superstition turn prompt (PR #9,
  docs/measurements/2026-11-turn-prompt.md).
- [x] Renamed look → turn in data and code: event kinds `turn_start`/`turn`/`turn_failed`,
  progress format v2 (`turns`), admin `turn_now` (`look_now` still accepted); old runs are read
  unchanged.
- [ ] Watch #9 over hours of open play: fewer superstitions? any `name`/`fast` notebook ops
  (Laya still never called)?
- [ ] Issue #10: emulator hang holding the GIL defeats the in-process watchdog.
- [ ] Admin feed is ~4 MB/s per viewer (raw frames), compress if remote viewing matters.

## Self-improvement loop (2026-11-17)

- [x] design approved (docs/proposals/self-improvement-loop.md)
- [ ] bench runner, scorer and verdict built (this PR)
- [ ] owner: pimlo setup `uv sync --extra mcp` and checks `uv run pytest -q` in onett's config (precondition)
- [ ] owner: create the onett trigger (cron `0 */2 * * *`, America/New_York, prompt in the proposal section 5)
- [ ] install the bench LaunchAgent on apple after merge (deploy/apple/README.md)
- [x] A/A baseline numbers into docs/measurements/loop-log.md
- [ ] owner: choose the tuning pair count given the A/A spread (12 now; 24 or 36 recommended, see loop-log.md Bench noise)
