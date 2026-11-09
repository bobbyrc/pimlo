# VLM agents playing games from the screen with raw controller input (no game-specific tools)

Scope note: ~15 tool calls; several papers were only read via search snippets or partial fetches (flagged "snippet-level"). Fit column = fit with our rules (screen + unlabelled raw memory in, buttons only out, no helpers, normal-speed live game).

## Q1. What do benchmarks report for VLMs playing retro/real-time games from screenshots with raw inputs?

### Takeaway
Plain frontier VLMs with raw inputs and a minimal ReAct scaffold almost never progress (VideoGameBench: best 0.48% real-time, 1.6% paused). Real progress in published Pokémon runs comes from heavy harnesses (state text, pathfinding, memory), which our rules exclude. The only strong screen-and-keys result is Lumine, which needed 1,700+ hours of human-play training data, not prompting.

### Cited Findings
- VideoGameBench (May 2025): 10 public + 3 secret 1990s Game Boy/MS-DOS games, raw frames plus a short objectives/controls description, no hints or tools; best models Gemini 2.5 Pro and Claude 3.7 Sonnet complete 0.48% of the benchmark and 1.6% of the Lite (paused) version — [arXiv abs](https://arxiv.org/abs/2505.18134)
- VG-Agent scaffold: ReAct + text scratchpad the model rewrites each step; one frame ~0.5 s after each action plus last few frames/observations in context; actions can be single presses, sequences or timed (default press ~0.1 s); temp 0.7, 2048 max output tokens; no human hints beyond objectives and controls — [VGB HTML](https://arxiv.org/html/2505.18134v3)
- VGB full-game scores: Gemini 2.5 Pro 0.48%, Sonnet 3.7 0.48%, GPT-4o 0.09%; Llama 4, Gemini 2.0 Flash, Qwen2.5-VL 7B and 32B all 0%. Only nonzero per-game: GPT-4o 0.9% Pokémon Crystal; Sonnet 3.7 and Gemini 2.5 Pro 4.8% Kirby's Dream Land DX — [VGB HTML](https://arxiv.org/html/2505.18134v3)
- VGB Lite (emulator pauses during inference; Game Boy gets latest frame, DOS gets 5 past frames 0.1 s apart): GPT-4o, Sonnet 3.7, Gemini 2.5 Pro 1.6% each; open/small models still 0%; Doom II and Zelda Link's Awakening stayed 0% — [VGB HTML](https://arxiv.org/html/2505.18134v3)
- VGB failure modes: "knowing-doing gap" (in Zelda all models saw the exit at the bottom but kept pressing "down" regardless of position); misperception (GPT-4o believed it had talked to an NPC after seeing its own sprite beside it; Gemini Flash wasted ammo on a dead Doom enemy); memory overwrite (GPT-4o overwrote its scratchpad on entering a new Doom zone, then retraced; forgot Pokémon Crystal delivery goal) — [VGB HTML](https://arxiv.org/html/2505.18134v3)
- VGB practice tasks (10 targets in 250 actions): location clicking Sonnet 3.7 and Gemini 2.5 Pro 100%, GPT-4o 30%; mouse dragging only Sonnet 3.7 (10%); 2D navigation Sonnet 3.7 80%, Gemini 2.0 Flash 60%, Gemini 2.5 Pro 50%, Qwen2.5-VL-32B 50%, Qwen2.5-VL-7B 10% — [VGB HTML](https://arxiv.org/html/2505.18134v3)
- BALROG (ICLR 2025; BabyAI, Crafter, TextWorld, Baba Is AI, MiniHack, NetHack): adding the image to the observation made most models worse: GPT-4o 32.34% -> 22.56%, Llama 3.2 90B 23.66% -> 13.43%, Llama 3.2 11B 13.54% -> 6.91%; Claude 3.5 Sonnet flat (29.98 -> 29.08); Gemini 1.5 Pro up (21.00 -> 25.76). Zero-shot only; history length 16 with one image per observation, rest text — [BALROG HTML](https://arxiv.org/html/2411.13543v1)
- BALROG leaderboard snapshot (secondary, dated): DeepSeek-R1 34.9% vs Claude 3.5 Sonnet 32.6% avg progression — [NVIDIA blog](https://developer.nvidia.com/blog/benchmarking-agentic-llm-and-vlm-reasoning-for-gaming-with-nvidia-nim/). Note BALROG envs are symbolic/grid games, not button-level retro.
- Lumine (ByteDance Seed, Nov 2025): Qwen2-VL-7B-based, raw pixels in, text-encoded keyboard/mouse out, no game API/state; trained on 1,731 h human Genshin play + 15 h reasoning annotations; finishes the 5-hour Mondstadt storyline at ~human efficiency; zero-shot 100-min Wuthering Waves missions and 5-hour Honkai: Star Rail chapter; >80% on simple tasks in all four categories, but hard/unseen tasks lower (puzzles worst; one boss 0%) — [Lumine HTML](https://arxiv.org/html/2511.08892v1)
- Lumine failure modes: nearly half of errors are multimodal understanding (missing small objects, trusting vision over on-screen text); poor dodging; stamina-inefficient navigation — [Lumine HTML](https://arxiv.org/html/2511.08892v1)
- Game-TARS (ByteDance, Oct 2025): device-level mouse/keyboard action space, trained on 500+ games / ~20k h, sparse reasoning only at critical decisions; no latency/chunk detail found — [search summary](https://www.themoonlight.io/review/game-tars-pretrained-foundation-models-for-scalable-generalist-multimodal-game-agents), [arXiv](https://arxiv.org/abs/2510.23691v1) (snippet-level)
- CRADLE (background, 2024, GPT-4o): six-module framework (information gathering, self-reflection, task inference, skill curation, etc.) completed ~40-minute RDR2 missions; authors say GPT-4's visual limits remain a gap; also Stardew Valley, Cities: Skylines — [arXiv](https://arxiv.org/abs/2403.03186v1), [project](https://baai-agents.github.io/Cradle/). Uses auxiliary skill/OCR/detection modules, so not "no helpers".
- PokéAgent Challenge (paper Mar 2026), Pokémon Emerald to first gym (15 milestones): raw frontier VLMs with no harness ~0% completion; Gemini 3 Flash best mean ~2:24 (their time units as reported), Claude Sonnet 4.5 finished but 6:25-20:45 and 3-4x costlier, GPT-5.2 between; best baseline ~1.8x slower than average human (1:22:05); fastest human 18 min. Baseline harness = multi-agent orchestrator with MCP A* pathfinding, button input, knowledge retrieval, reflection/objective-verifier sub-agents, context compaction, plus limited state text (party/HP). Winner (Heatz, 40:13): LLM-generated subgoals and scripted policies distilled to RL; 2nd place pure recurrent PPO. Environment does NOT pause during inference — [PokéAgent arXiv](https://arxiv.org/html/2603.15563)
- Gemini Plays Pokémon team (Continual Harness paper, May 2026): started from a screenshot-and-buttons setup and hand-refined the harness over several games (Blue May 2025, Yellow Legacy Aug 2025, Crystal Nov 2025); Continual Harness automates the refine loop and cuts button-press cost on Red/Emerald vs a minimalist baseline — [arXiv 2605.09998](https://arxiv.org/html/2605.09998v1), [summary](https://dev.to/pickuma/continual-harness-the-gemini-pokemon-agent-that-rewrites-its-own-loop-2blk) (snippet-level)
- Gemini's GPP run fed text overlays/labelled minimaps alongside the screen; a LessWrong post argues this is a large advantage making Gemini/Claude comparisons unfair — [LessWrong](https://www.greaterwrong.com/posts/7mqp8uRnnPdbBzJZE/is-gemini-now-better-than-claude-at-pokemon) (commentary, not primary)
- GameWorld (Apr 2026): 34 browser games / 170 tasks with state-verifiable metrics; compares computer-use agents (raw keyboard/mouse) against semantic-action agents; best agent "far from human"; includes real-time, memory-sensitivity and action-validity studies — [arXiv abs](https://arxiv.org/abs/2604.07429). Per search summary, UI-TARS-1.5-7B ran 0.4 s/step in the real-time variant but scored <0.1 success (unverified, from a search snippet).

### Inferences
- A screen-only, no-tools VLM prompt loop is well within the "near-zero" regime; our system should expect the harness (memory, history, chunking) and the model to both matter, and should not expect 2024-25 VGB numbers to improve much without the memory input we have.
- Our unlabelled raw memory is a large advantage versus VideoGameBench (pixels only). Whether the model can use unlabelled bytes without a map to meaning is unstudied in what I found.
- The documented "wins" (Gemini/Claude Pokémon, PokéAgent baselines) mostly violate our no-helpers rule (pathfinding, state text, knowledge retrieval), so they bound what is possible rather than what is allowed.
- Fit: Lumine-style fine-tuning on human play fits the input/output rules (pixels in, buttons out) but requires a large demonstration dataset; not obviously compatible with a prompt-only plan.

### Gaps
- No peer-reviewed number for pure screen+buttons Pokémon progress with a current frontier model and minimal harness (2026); PokéAgent harness-less ~0% is the nearest.
- VideoGameBench leaderboard updates after mid-2025 (newer models) not found.
- No source found on using raw RAM bytes unlabelled as an agent input.
- CRADLE/VisualAgentBench/Mind2Web-style details not deeply read; VisualAgentBench (2024) not researched.

## Q2. Which generic (game-agnostic) techniques measurably helped?

### Takeaway
Evidence is thin and mixed. Best-supported: pausing the game (consistently helps, small), short frame history (Lumine: peak at ~10 frames, 20 worse), and explicit memory/reflection (helps long-horizon puzzle games in lmgame-Bench; memory mistakes also a top failure in VGB). Images can hurt weak VLMs (BALROG). Overlays/grid and change-detection signals: no measured results found.

### Cited Findings
- Pausing during inference: every model scored higher on VGB Lite, but overall Lite scores remained ~1.6% so reasoning, not latency, is the main limit — [VGB HTML](https://arxiv.org/html/2505.18134v3). Fit: improves results, but conflicts with our live-stream requirement unless we pause inside the emulator (see Q4).
- Frame history: Lumine history (20 image-action pairs) beat no-history, most clearly on Collection and Puzzle; performance peaked at 10 frames and fell beyond — [Lumine HTML](https://arxiv.org/html/2511.08892v1). Fit: yes (game-agnostic). Caveat: this is a fine-tuned 7B, not a prompted model.
- Action chunking: Lumine emits six 33 ms chunks per 200 ms step, each with 0-4 keys; VGB lets the model emit action sequences or timed presses — [Lumine HTML](https://arxiv.org/html/2511.08892v1), [VGB HTML](https://arxiv.org/html/2505.18134v3). No ablation of chunk size vs success found. Fit: yes.
- Memory + reflection: lmgame-Bench/modular harness (ICLR 2026): perception module helps spatial tasks (Sokoban), memory (last N state-action pairs + reflection of failed moves) helps long-horizon games (2048, Candy Crush) especially non-reasoning models; models near random without harness — [lmgame-Bench](https://proceedings.iclr.cc/paper_files/paper/2026/hash/83a4ea71b13bc86308a2bd0b5e07fb61-Abstract-Conference.html), [harness paper](https://www.emergentmind.com/papers/2505.15146) (snippet-level; numbers not verified). Perception module there may include game-specific symbolic extraction, so check fit before reuse.
- Self-reflection is a core CRADLE module, but the paper's main results are GPT-4o with auxiliary modules; no isolated game-agnostic ablation found — [CRADLE](https://arxiv.org/abs/2403.03186v1)
- PokéAgent baselines: automatic context compaction and reflection/verifier sub-agents are part of the working harness; agents still wander, repeat failed actions, get stuck in dialogue loops — [PokéAgent](https://arxiv.org/html/2603.15563). Fit: compaction and reflection yes; A*/knowledge retrieval no.
- Gemini Plays Pokémon: summarises history roughly every 100 actions to fit context — [Continual Harness summary](https://dev.to/pickuma/continual-harness-the-gemini-pokemon-agent-that-rewrites-its-own-loop-2blk) (snippet-level)
- Sparse reasoning: Lumine reasons only on sudden change/task completion (~one thought per 3.2 s, ~37 tokens), otherwise outputs actions directly — [Lumine HTML](https://arxiv.org/html/2511.08892v1). Fit: yes.
- Grid/coordinate overlays, "did the screen change" signals, before/after screenshot pairs: no benchmark ablation found in sources read.

### Inferences
- A cheap "did the frame change" signal computed from pixels or memory deltas is plausibly useful against the VGB loops (pressing down into a wall, thinking an NPC was spoken to), but this is my hypothesis, not a cited result. It is a derived signal, so it may count as a "helper" under our rules; decide explicitly.
- Overlays alter the screen; if "no helpers of any kind" covers drawn grids, they do not fit.
- Short history (~5-10 frames) plus a self-written scratchpad is the best-evidenced generic recipe; pushing history longer likely hurts small models.

### Gaps
- No clean ablations for grids, coordinate overlays, change signals, or chunk size on retro games.
- lmgame-Bench numbers and exact module definitions not read (only snippets); the 2507.11633 PDF was unreadable via fetch.
- GameWorld memory-sensitivity and real-time results not extracted (PDF too large).

## Q3. Small/open models (~2-30B, quantised) versus frontier

### Takeaway
Off-the-shelf small open VLMs score zero in prompt-only real-time play. The one strong small-model result (Lumine 7B) came from heavy game-specific-data fine-tuning; fine-tuning-from-frontier-trajectories is also reported by Orak. Size matters: Lumine's 2B plateaued while 7B kept improving.

### Cited Findings
- VGB: Qwen2.5-VL 7B and 32B, Llama 4, Gemini 2.0 Flash all 0% on both variants; Qwen2.5-VL-32B matched Gemini 2.5 Pro on 2D navigation practice (50%) while 7B got 10% — [VGB HTML](https://arxiv.org/html/2505.18134v3)
- BALROG: Llama 3.2 sizes (language-only) 90B 23.66, 11B 13.54, 3B 8.47, 1B 6.32; with images 90B 13.43, 11B 6.91 — [BALROG HTML](https://arxiv.org/html/2411.13543v1)
- Lumine: 7B (Qwen2-VL-7B-Base) works at 30 Hz; the 2B model's benchmark performance declined after ~1,200 h of data while 7B kept improving — [Lumine HTML](https://arxiv.org/html/2511.08892v1)
- Orak (ICLR 2026, Krafton, 12 games, MCP interface): proprietary generally beats open; small models can compete in battle games; fine-tuning on expert-LLM trajectories transfers game meta-knowledge to smaller models, including unseen games — [Orak](https://arxiv.org/html/2506.03610v3) (abstract-level; Orak uses text game state, not pure pixels)
- UI-TARS-1.5-7B: 0.4 s/step but success <0.1 in GameWorld real-time (search summary, unverified) — [search](https://arxiv.org/pdf/2604.07429)

### Inferences
- Quantised small models likely sit at the VGB zero floor unless fine-tuned. Fit: fine-tuning on our own captured gameplay (screen + buttons) respects the rules; prompting-only does not look viable at 7-32B on evidence found.
- For Pokémon-specific performance of 2-30B models in 2026 I found no data.

### Gaps
- No evidence on quantisation (Q4/Q8) effects on game play.
- No 2026 results for newer open VLMs (Qwen3-VL, Gemma 3, etc.) on VGB-like tasks.

## Q4. How do systems keep the game moving when the model needs seconds per call?

### Takeaway
Three approaches appear: pause the emulator during inference (VGB Lite; simplest, boosts scores slightly), engineer latency down to the frame budget with a small model (Lumine), or let the world run and charge latency to the agent (PokéAgent, VGB full, GameWorld-RT). No source found that uses a fast reflex policy underneath a slow planner with only buttons, aside from PokéAgent's winners training RL policies.

### Cited Findings
- Pause: VGB Lite pauses the emulator until the model returns an action — [VGB HTML](https://arxiv.org/html/2505.18134v3)
- Real time with latency penalty: PokéAgent speedrun runs real time ("game world continues while the agent reasons") — [PokéAgent](https://arxiv.org/html/2603.15563)
- Latency engineering (Lumine): 5 Hz frame input (200 ms), outputs six 33 ms action chunks per step, streams each chunk as produced, StreamingLLM-style KV reuse, draft-free speculative decoding, W8A8 quantisation, 4-GPU tensor parallel, CUDA graphs; first chunk ~114 ms without reasoning, ~234 ms with; 25.3x latency reduction; residual issue: visual input ~200 ms stale and reasoning causes brief idle periods — [Lumine HTML](https://arxiv.org/html/2511.08892v1). Fit: needs a small fine-tuned model and GPU cluster; chunk-per-step design fits button-only.
- Lightweight policies: top PokéAgent entries distilled LLM-written subgoals/scripted policies into RL networks that act without a VLM at inference — [PokéAgent](https://arxiv.org/html/2603.15563), [writeup](https://heatz123.github.io/pokeagent-solution). Fit: the policy code is game-specific scripting by an LLM, likely violates "no helpers".
- Macro/action sequences: VGB allows multi-press sequences and timed holds per call — [VGB HTML](https://arxiv.org/html/2505.18134v3). Fit: yes (a chunk of presses is not a helper).

### Inferences
- For a live stream at normal speed, the fitting designs are (a) multi-press chunks per call, executed while the next call is in flight, with frames since the last call included, and (b) a short-horizon fallback (e.g. repeat last direction) if no response — all buttons-only. None of these are measured in sources found.
- Emulator pause is "invisible" to a stream only if the stream still shows a coherent picture; whether pausing counts as "normal speed" is the user's call.

### Gaps
- No quantified comparison of chunk size vs success under live latency.
- No source on frame-skip / async planner-plus-reflex designs for buttons-only VLM agents.
- GameWorld-RT numbers not verified.
