# pimlo — work tracker

Spec: docs/superpowers/specs/2026-11-08-pimlo-emulator-bot-design.md (revision 2, approved)

## Plans
- [x] Plan 1 — Foundation (docs/superpowers/plans/2026-11-08-pimlo-plan-1-foundation.md); measurements in docs/measurements/2026-11-plan-1.md
- [ ] Plan 2 — Bot learns offline (memory watcher, notebook, slow-brain and fast-brain loops, crash snapshots incl. notebook)
- [ ] Plan 3 — Stream + supervisor (Cockpit overlay process, ffmpeg → Twitch, LaunchDaemon on apple)
- [ ] Plan 4 — Admin web UI (mockups first)

## Open going into Plan 2
- [ ] **Decide how Laya earns its place:** live-slot direction questions scored 5/10, all low-confidence (p 0.30–0.55). Options to test: Snake-demo-style descriptions with a single clear cue, coarser choices, the GPU 1,024-token bundle, or batching.
- [ ] Owner: paste the LM Studio token into `~/.config/pimlo/secrets.env` on apple, then run `uv run pytest -m aspen` there.
- [ ] Measure real slow-brain prompts (notebook + diffs + raw reads), not just the 282-token probe prompt.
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
