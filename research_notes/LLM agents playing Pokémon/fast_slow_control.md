# Fast/slow (System 1 / System 2) agent architectures for games and real-time control

Scope note: ~14 tool calls. Many pages were read through a summarizing fetcher, not verbatim; per-number claims below are as relayed by it. Several sources are dated mid-2026 (after my training data), so they rest on the search/fetch results only. Not found: any published system that is "Pokémon + planner + tiny encoder classifier"; nothing on Bonsai 2.

## 1. Which 2024-2026 systems use a large planner plus a small fast executor, and how is the hand-off represented?

### Takeaway
The hand-off is almost always a short natural-language subgoal/command (Hi Robot, DSADF), a partial reasoning trace (AgileThinker), or code/PDDL (DUPLEX, Eureka); only the newest work uses a trained latent channel (Latent Bridge). Gains are large when the fast layer alone is weak and the slow layer's output stays relevant, but small or zero when the slow model is not already better than the fast one.

### Cited Findings
- Hi Robot (Physical Intelligence, ICML 2025): a high-level VLM emits short atomic language commands (skill labels like "pick up one piece of lettuce") that a low-level flow-matching VLA executes as action chunks. The VLM can also emit a spoken utterance, stripped before reaching the low-level policy. — [Hi Robot arXiv](https://arxiv.org/html/2502.19417v2)
- Hi Robot reports >40% higher instruction accuracy than a GPT-4o high-level baseline; with expert human commands the low-level policy executes nearly flawlessly, so failures are mostly high-level reasoning errors. Removing the hierarchy or the synthetic data both hurt. — [Hi Robot arXiv](https://arxiv.org/html/2502.19417v2)
- AgileThinker (Nov 2025, Real-Time Reasoning Gym: Freeway, Snake, Overcooked): two LLMs in parallel threads. A planning thread streams long reasoning over a frozen state; a reactive thread runs in the last T_R tokens of each env step and reads the latest observation plus the planner's PARTIAL reasoning trace. Environment keeps stepping; a default action fires if no action arrives. — [Real-Time Reasoning Agents in Evolving Environments](https://arxiv.org/html/2511.04898v1)
- AgileThinker scores at 8k tokens/step, hard load (Reactive V3 / Planning R1 / AgileThinker): Freeway 0.06/0.10/0.51; Snake 0.30/0.01/0.39; Overcooked 0.09/0.00/0.60. Planning-only collapses under time pressure; truncating a reasoner's thinking often yields no-ops. Used DeepSeek models only. — [same](https://arxiv.org/html/2511.04898v1)
- DSADF (May 2025; Crafter, Housekeep): System 2 VLM makes a goal list; goals are routed to the RL agent (System 1, with a "memory space" of proficiency values) or kept by the VLM. RL agent consumes image embedding + text embedding of observation + text embedding of current goal. VLM issues "emergency instructions" when an object not in memory is near the agent. Reported: e.g. Crafter Task 8 91.67% vs GPT-4o 55%, Qwen 35%; Housekeep AOSR 92-96% vs best baselines 85-89%. (Paper has internal numbering inconsistencies.) — [DSADF v2](https://arxiv.org/html/2505.08189v2)
- Latent Bridge (Li & Shi, June 2026 preprint; 7 Atari games + MetaDrive): frozen fast VLM (MiniCPM-o 4.5, 9B, 15 Hz loop) and frozen slow reasoner (Qwen3-VL-8B-Thinking, ~1.5 s/response). Text Bridge (slow writes text) vs Latent Bridge (slow activations projected into fast model's embedding space). Latent matches or beats text everywhere; big gains only on MsPacman (+57%) and RoadRunner (+28%). Bridges help only when the slow model alone already beats the fast model; using both channels at once can wreck performance (RoadRunner -96%). — [arXiv abs 2606.24470](https://arxiv.org/abs/2606.24470)
- DUPLEX (Mar 2026; household/classical planning, not a game): lightweight LLM only extracts structured info that is deterministically mapped to a PDDL problem for a classical solver; a bigger LLM is invoked only when the planner fails, reads error diagnostics and edits the PDDL. — [DUPLEX](https://arxiv.org/pdf/2603.23909) (secondary summary via search; full numbers not checked)
- Eureka (ICLR 2024): coding LLM writes reward-function code, RL trains a fast policy on it, training statistics are fed back as text for revision; beats human-written rewards on 83% of 29 tasks. LLM writes the reward, not the policy. — [Eureka](https://arxiv.org/abs/2310.12931v2)
- Hierarchical Language Agent (Dec 2023, Overcooked): earlier slow-LLM planner / reactive executor precursor. — [arXiv 2312.15224](https://arxiv.org/pdf/2312.15224.pdf) (only seen in search snippet)

### Inferences
- Our setup (slow model writes questions + live-filled state; frozen Laya picks) is closest to the "language subgoal/command" and "LLM writes the spec for a fast scorer" patterns, with DUPLEX as the nearest "slow edits the fast layer's problem definition" analogue. Unlike Hi Robot/DSADF the fast layer is not trained on the slow layer's vocabulary, so the burden of making hand-off text in-distribution falls on prompt/question wording.
- Latent Bridge's predictive rule (help only if slow > fast) and DSADF's proficiency routing suggest tracking, per goal, whether the fast layer actually succeeds before delegating more to it.
- AgileThinker's finding that a stale plan's long-horizon insight stays useful while a fast layer corrects it with fresh state maps onto "slow writes durable questions; live-filled state carries the fresh facts".

### Gaps
- No Pokémon- or Game Boy-specific fast/slow system found. No distilled-small-policy-from-LLM-rules game paper found (Dualformer, FAIR, is non-game).
- Did not retrieve Helix/GR00T-style latent-vector System 2 -> System 1 designs (search failed); no Voyager/Cradle details.
- Latent Bridge details came only from the abstract page; per-game numbers unverified.

## 2. Escalation / confidence triggers, and confident-but-wrong small models

### Takeaway
Raw softmax confidence is a weak trigger; better signals are calibrated confidence on held-out rows, conformal prediction-set size (empty/large = escalate), explicit failure/no-effect signals (planner failure, state not changing), and novelty (object not in memory). Confident-but-wrong is documented, including for Laya itself.

### Cited Findings
- KnowNo (CoRL 2023): LLM gives candidate steps with confidences; conformal prediction forms a set; act if the set is size 1, ask for help if more. Gives coverage guarantees with no fine-tuning. — [KnowNo](https://proceedings.mlr.press/v229/ren23a.html)
- Conformal Cascade (2026 preprint): LLM confidences are miscalibrated; uses prediction-set size, with large or empty sets read as uncertain/OOD, to defer. — [alphaxiv summary](https://www.alphaxiv.org/abs/2607.25018.md) (summary only)
- Cascade robustness (2026): confidence-threshold routing (Gatekeeper-style) has mostly been tested in-distribution; behavior under distribution shift is largely unexplored; Gatekeeper trains the small model to push wrong-answer confidence toward uniform. — [arXiv 2608.17711](https://arxiv.org/pdf/2608.17711) (via search summary)
- ReDAct: agent runs small model by default and re-runs a step with the large model when small-model uncertainty is high; threshold calibrated on small-model rollouts, with acknowledged shift between calibration and hybrid rollouts. — [research log summary](https://beancount.io/bean-labs/research-logs/2026/07/01/redact-uncertainty-aware-deferral-llm-agents) (secondary)
- Cascaded LMs (2025): calibrate YES/NO-token probabilities with Bayesian Platt scaling on ~100 samples; verification by the larger model gave the best cost-benefit; no clear gain from 50 vs 500 calibration samples; label noise hurts; cascade did not beat the single model on MedQA. — [arXiv 2506.11887](https://arxiv.org/html/2506.11887v3)
- DUPLEX: slow system triggered only by planner failure; DSADF: slow system triggered by an unfamiliar object or low proficiency for a goal. — [DUPLEX](https://arxiv.org/pdf/2603.23909), [DSADF](https://arxiv.org/html/2505.08189v2)
- Laya itself: English checkpoint scored 0.000 on Khmer at 0.952 raw confidence, so confidence gating alone does not protect against out-of-distribution input. — [Laya README](https://github.com/NandhaKishorM/laya)
- Local measurement (this repo, own spec, not independently verified): one yes/no variant was confidently wrong; the spec adds a check on whether fast moves actually change named values. — repo file docs/superpowers/specs/2026-11-08-pimlo-emulator-bot-design.md (commit f8148bd)

### Inferences
- For a frozen, memoryless fast model, the most robust trigger set is likely: (a) low P(yes) margin among options, (b) no-progress: named values unchanged after N fast moves (this does not depend on model confidence), (c) novelty: a screen/state the slow model has not annotated. (b) is the one the literature treats as independent of calibration; it can be implemented as a slow-written check rather than a game rule of ours.
- Confidence is only trustworthy after calibration on the actual question wording; Laya's README says a reliable routing band needs "a few hundred" labeled rows.

### Gaps
- No paper found directly comparing no-progress detection vs confidence for escalation in games.
- Cascade/conformal sources are mostly secondary summaries of 2026 preprints.

## 3. Laya and laya-coreml: question formats, batching, calibration

### Takeaway
Laya is a 322M-421M ModernBERT/mmBERT-family non-autoregressive classifier with `choice`, `score` and `noul` (yes/no probability) question types; the Core ML ANE bundle is fixed at 96 tokens and ~5 ms on M3 Max in vendor numbers. Base checkpoints are weak zero-shot on typed decisions, so format and per-task calibration matter.

### Cited Findings
- Released Sept 2026, Apache 2.0, by Convai Innovations; typed-decisions checkpoint 0.766 accuracy on its own benchmark vs 0.362 for base checkpoints (random 0.318, majority 0.461); vendor-reported, T4 GPU, ~39.5 ms (421M English) / 32.8 ms (322M multilingual). Sources disagree on context (512 vs 1024) and exact date. — [AI Weekly](https://aiweekly.co/node/13777), [Gradually](https://www.gradually.ai/en/ai-models/laya-typed-decisions/)
- Input is a state (string/dict/list) plus questions each with `type`, `instructions`, and `criteria` for choice/score; output includes probabilities, `answer_confidence`, route. Calibration: checkpoints trained against proper scoring rules; `agent.fit()` trains a small logistic head per question over frozen features, served only if it beats zero-shot on held-out rows; temperature + conformal threshold (alpha 0.1, ~90% coverage) + review line at precision 0.95; example needs >=35 labeled rows, a reliable band a few hundred. Option budgets: 192 tokens (English), 256 (others); server caps choice at 100 options. 72.3 ms for 10 batched questions vs 32.8 ms for one (multilingual, GPU). — [Laya README](https://github.com/NandhaKishorM/laya)
- laya-coreml: ANE FP16 bundle P50 4.98 ms / P95 5.31 ms for one 91-token question padded to 96 (M3 Max), W8 4.88 ms; MLX FP16 6.94 ms. ANE bundles take 96 tokens total for question + options + state; longer state truncated, oversized question/options error. ANE bundles run at batch 1; CPU+GPU adaptive bundles batch 1/2/4/16; `predict_batch` exists. 1,024-token ANE graph ~91.7 ms. Across a full Snake game ANE is not consistently faster than compiled MLX. Parity checks (59 questions fit in 96 tokens) match upstream's answers; these are conversion checks, not task accuracy. "Confidence values don't guarantee accuracy on new tasks." — [laya-coreml README](https://github.com/mizorewww/laya-coreml)
- Local measurement (this repo): batched yes/no per option picked a valid move 18/20 at ~31 ms; every multiple-choice style was near chance (4-6/20). Consistent with vendor claim that base checkpoints are poor zero-shot and with `noul` being the simplest head. — repo spec commit f8148bd (own data, 20 cases; small sample)

### Inferences
- The 96-token ANE limit means each batched yes/no item must fit question + option + live facts in ~96 tokens; the slow model must write terse templates (the README says over-long question/options error rather than truncate).
- Small `agent.fit()` heads need labeled rows; with "no memory, frozen" constraints this is probably unavailable, so P(yes) ranking (relative) is safer than absolute thresholds. Ranking among options is robust to miscalibration; absolute abstain thresholds are not.
- Our ~31 ms (vs 5 ms vendor) includes batching/tokenization and different hardware; expect real-loop numbers to differ.

### Gaps
- Read only the first 100k of ~157k characters of the Laya README; training data, per-format guidance and prompt-design advice in the unread part were not checked. No independent (non-vendor) benchmark of Laya found.
- Did not find Convai guidance comparing yes/no-per-option vs multiple-choice beyond our own measurement.

## 4. Cadence and stale guidance

### Takeaway
Reported cadences: fast loop 10-15 Hz, slow loop ~1 Hz or event-triggered (Hi Robot: once per second or on user interjection; Latent Bridge: 15 Hz fast, ~1.5 s slow). No source here handles 5-40 s slow calls; stale handling is by re-grounding on fresh state, letting the fast layer read partial/old plans, or interrupts.

### Cited Findings
- Hi Robot: high-level reruns about once per second or immediately on user interjection; high-level step ~60 ms on RTX 4090, low-level ~73 ms per step, ~10 Hz control (50 Hz possible with chunking). Handler sees current camera images so situated feedback works. — [Hi Robot](https://arxiv.org/html/2502.19417v2)
- AgileThinker: wall-clock fit T = 0.0473*N + 334.55 s; at ~6 min/step (~8k tokens), still beat both baselines (Freeway 0.88 vs 0.24 reactive, 0.12 planning). Planning thread's plans are made on stale frozen state but the reactive thread adapts them to the current observation; T_R best when it matches reactive thread's natural token use (~5k Freeway, ~2k Snake/Overcooked). — [AgileThinker](https://arxiv.org/html/2511.04898v1)
- Latent Bridge: slow model async at ~1 Hz so fast loop never waits. — [arXiv abs 2606.24470](https://arxiv.org/abs/2606.24470) (search summary; abstract page says ~1.5 s per response)
- DSADF: slow model re-invoked on novelty (emergency instructions), otherwise plans at start and routes goals. — [DSADF](https://arxiv.org/html/2505.08189v2)

### Inferences
- With a 5-40 s slow model, the AgileThinker pattern (fast layer keeps acting on the last plan with fresh live state) is the best precedent; guidance should be written as durable questions/templates with live-filled values, not as time-ordered commands, so it degrades gracefully when stale.
- Event-triggered re-planning (no progress, novelty, low margin, screen change) is the natural substitute for Hi Robot's 1 s cadence.

### Gaps
- No source evaluates re-planning at tens-of-seconds latency in a turn-based or grid game; Pokémon agent (e.g., LLM-plays-Pokémon harness) writeups were not covered here.
