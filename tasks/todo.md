# pimlo — work tracker

Spec: docs/superpowers/specs/2026-11-08-pimlo-emulator-bot-design.md (revision 2, approved)

## Plans
- [x] Plan 1 — Foundation (docs/superpowers/plans/2026-11-08-pimlo-plan-1-foundation.md); measurements in docs/measurements/2026-11-plan-1.md
- [x] Plan 2a — Building blocks + experiments (docs/superpowers/plans/2026-11-09-pimlo-plan-2a-experiments.md). All four experiments no-go: memory naming (1, 1b), Bonsai-written Laya questions (2), 9B screen navigation (3). Owner: keep every rule and **stream the struggle**.
- [ ] Plan 2b — The live learning loop on these blocks: 9B slow brain (screen-first + memory diffs + notebook, thinking off), 27B when stuck, Laya when a question exists, stuck flag, notebook discipline, crash snapshots incl. notebook. Needs its own threading/frame pacing (planner calls block; apply_press steps up to 180 frames).
- [ ] Plan 3 — Stream + supervisor (Cockpit overlay process, ffmpeg → Twitch, LaunchDaemon on apple)
- [ ] Plan 4 — Admin web UI (mockups first)

## Open going into Plan 2
- [x] **Laya question style decided:** batched yes/no per option (18/20 valid moves, ~31 ms, high confidence); multiple-choice styles were near chance. See docs/measurements/2026-11-laya-styles.md and spec section 5.
- [x] apple can reach Bonsai with its token (`pytest -m aspen` 2 passed on apple, 2026-11-08).
- [x] Slow-brain latency measured: 9B ~2–14 s/look, 27B ~8–33 s, thinking off (LM Studio needs reasoning_effort "none").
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
