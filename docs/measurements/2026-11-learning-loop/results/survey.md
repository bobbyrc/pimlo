# Survey: how LLM game agents improve themselves (within a run or across trials)

Scope note: most arXiv pages were opened through WebFetch, which returned only the abstract page for many papers. Where a mechanism is described below from an abstract alone, that is marked "(abstract only)". Anything marked "unverified" was not confirmed from a primary source. No full papers were read end to end.

## 1. Reflexion (Shinn et al., 2023)

- Source: "Reflexion: Language Agents with Verbal Reinforcement Learning", Noah Shinn, Federico Cassano, Edward Berman, Ashwin Gopinath, Karthik Narasimhan, Shunyu Yao. arXiv:2303.11366, 2023. https://arxiv.org/abs/2303.11366 (abstract only)
- Mechanism: after a failed attempt the agent writes a verbal reflection on the feedback (scalar or free-form, from the environment or simulated) and keeps it in an episodic memory buffer. The next trial is conditioned on that text. The same LLM writes the reflection; no weight updates.
- Reported effect: "91% pass@1 accuracy on the HumanEval coding benchmark," compared with 80% for GPT-4 (abstract). AlfWorld and HotPotQA numbers unverified (not on the abstract page).
- Depends on: (a) yes, an evaluation or success/failure signal drives each reflection; (b) yes, it retries the same task across trials; (c) no game-specific tools; (d) runs its own code tests for HumanEval; (e) a frontier model (GPT-4 in the paper).
- Failure modes: unverified from the abstract. The method assumes the feedback signal is accurate.

## 2. Voyager (Wang et al., 2023)

- Source: "Voyager: An Open-Ended Embodied Agent with Large Language Models", Guanzhi Wang, Yuqi Xie, Yunfan Jiang, Ajay Mandlekar, Chaowei Xiao, Yuke Zhu, Linxi Fan, Anima Anandkumar. arXiv:2305.16291, 2023. https://arxiv.org/abs/2305.16291 (abstract only)
- Mechanism: a growing library of executable JavaScript skills (Minecraft). A new skill is written by the LLM when a task is attempted, checked by environment feedback, execution errors and a self-verification step (an LLM critic that judges task success), then stored and retrieved for later tasks. Iterative prompting uses that feedback to fix the program.
- Reported effect (abstract): "3.3x more unique items, travels 2.3x longer distances," and "unlocks key tech tree milestones up to 15.3x faster than prior SOTA."
- Depends on: (a) yes, environment feedback and the self-verifier; (b) it runs continuously rather than resetting; (c) Minecraft API wrappers (mineflayer) are supplied by the developers, so it depends on game-specific code access; (d) yes, it executes code against the game API; (e) GPT-4.
- Failure modes: the abstract states none. Ablations were not on the abstract page.

## 3. ExpeL (Zhao et al., 2023)

- Source: "ExpeL: LLM Agents Are Experiential Learners", Andrew Zhao, Daniel Huang, Quentin Xu, Matthieu Lin, Yong-Jin Liu, Gao Huang. arXiv:2308.10144 (AAAI 2024). https://arxiv.org/abs/2308.10144 (abstract only)
- Mechanism: in a training phase the agent collects trajectories, then extracts natural-language insights from success/failure comparisons and stores them with a set of successful experiences. At test time it retrieves insights and similar past experiences into the prompt. No weight updates. The exact insight-writing procedure is not on the abstract page.
- Reported effect: numbers unverified (ALFWorld, WebShop and HotPotQA results are not on the abstract page).
- Depends on: (a) yes, success/failure labels from the environment; (b) yes, repeated trials on training tasks; (c) no game-specific tools; (d) none beyond the environment interface; (e) GPT-3.5/GPT-4 class models.
- Failure modes: not stated on the abstract page.

## 4. Generative Agents (Park et al., 2023)

- Source: "Generative Agents: Interactive Simulacra of Human Behavior", Joon Sung Park, Joseph C. O'Brien, Carrie J. Cai, Meredith Ringel Morris, Percy Liang, Michael S. Bernstein. arXiv:2304.03442, 2023. https://arxiv.org/abs/2304.03442 (abstract only)
- Mechanism: every observation is stored as a natural-language memory. Periodically the agent synthesises higher-level reflections from recent memories and stores those too. Retrieval combines recency, importance and relevance to plan. The same LLM writes both memories and reflections. No environment reward is involved.
- Reported effect: no numbers on the abstract page. The abstract says an ablation shows observation, planning and reflection "each contribute critically to the believability of agent behavior" (no figures).
- Depends on: (a) no reward; it is a simulation; (b) no resets, it runs continuously; (c) a custom sandbox world; (d) none; (e) GPT-3.5 class model.
- Failure modes: not on the abstract page.

## 5. CLIN (Majumder et al., 2023)

- Source: "CLIN: A Continually Learning Language Agent for Rapid Task Adaptation and Generalization", Bodhisattwa Prasad Majumder, Bhavana Dalvi Mishra, Peter Jansen, Oyvind Tafjord, Niket Tandon, Li Zhang, Chris Callison-Burch, Peter Clark. arXiv:2310.10134, 2023. https://arxiv.org/abs/2310.10134 (abstract only)
- Mechanism: a persistent, dynamic textual meta-memory of "causal abstractions" (what action in what situation causes what), updated after each trial. The abstract does not say whether the LLM or a separate module writes entries; the writer is unverified.
- Reported effect (abstract): on ScienceWorld, "outperforming state-of-the-art reflective language agents like Reflexion by 23 absolute points" over repeated trials. Transfer: zero-shot performance improved "by 4 points (13 for new tasks)," and continual memory updates added "an additional 17 points (7 for new tasks)." No ALFWorld figures on the abstract page.
- Depends on: (a) yes, environment success signal per trial (inferred from the trial setup; unverified in detail); (b) yes, repeated trials; (c) no game tools; (d) none; (e) GPT-4 class.
- Failure modes: not stated on the abstract page.

## 6. Cradle (Tan et al., 2024)

- Source: "Cradle: Empowering Foundation Agents Towards General Computer Control", Weihao Tan et al. (28 authors). arXiv:2403.03186, 2024. https://arxiv.org/abs/2403.03186 (abstract only)
- Mechanism: described as six modules. The abstract page does not name them, so the self-reflection and skill curation mechanism is unverified from this source. The full paper would be needed.
- Reported effect (abstract): completes 40-minute-long real missions in Red Dead Redemption 2; builds a city of a thousand people in Cities: Skylines; "maximal weekly total profit of 87%" in Dealer's Life 2; evaluated on four unexplored commercial games, five software applications and OSWorld.
- Depends on: screenshot input and keyboard/mouse output, no game API; (a) unverified; (b) unverified; (c) no game-specific API, general interface; (d) none in the sense of game APIs; (e) GPT-4o class.
- Failure modes: the abstract calls it "a preliminary attempt towards GCC" and states no limits.

## 7. Claude Plays Pokemon (Anthropic-run stream, 2025; harness by David Hershey)

- Source: no Anthropic primary write-up was found. The best detailed source is the Latent Space write-up of a conversation with David Hershey, "Browse · Writeups". https://latent.space/reading/claude-plays-pokemon/ (secondary, but detailed). Anthropic's launch-page claims about a later model beating FireRed are unverified; they were only reported second-hand.
- Mechanism: the model writes its own knowledge base (a Python-dict-like text store, capped around 8,000 tokens) that is appended to every prompt. Every 30 steps the accumulated history is replaced by a summary (context reset). A stuck reminder fires after roughly 30 steps of no movement. The model itself writes the notes; the harness only enforces the cap and the summary.
- Reported numbers (from the Latent Space source): 52 hours stuck in Mount Moon at one point (confirmed by the creator); about 12 hours lost to a red-doormat misread; about 12 hours chasing a wrong eastern exit; about 12 up/down oscillations at Oak's Lab; roughly 35,000 actions to reach the third gym in one analysis (with a thicker harness); system prompt about 1,000 tokens.
- Depends on: (a) no game reward; the model judges progress from the screen and its own notes; (b) no reset of the game; the context is reset but the game continues; (c) yes, the harness reads game RAM for location state text, and it has a "Navigator" tool that walks the character to a coordinate on screen; (d) button-press tool only plus the Navigator; (e) a frontier model (Claude 3.7 Sonnet and later).
- Struggles, per the source: misreading the screen (a red doormat taken as a dialogue box; an unrelated figure taken for Professor Oak); walking into walls and random-walk-like progress through mazes; acting on confident wrong beliefs about exits; noticing a mistake without stopping the action that caused it. Its own summary: "when Claude had to choose to read, load, and save external memories, it could underuse them or forget information," and "better memory management remained a promising improvement."

## 8. Gemini Plays Pokemon (independent harness by Joel Zhang, 2025)

- Source: the detailed harness description is in the 2026 paper by Karten, Zhang et al., "Continual Harness" (see section 13), plus a LessWrong post (secondary): https://www.lesswrong.com/posts/7mqp8uRnnPdbBzJZE/is-gemini-now-better-than-claude-at-pokemon. The Google-side statements were not verified.
- Mechanism (per the LessWrong post, secondary): a second model instance is a critic ("Critic Claude" / "Guide Gemini") that reviews the main model's play. A notepad tool lets the model record strategies, discoveries and plans. A pathfinder is a Gemini instance prompted to follow an algorithm; it routes across visited maps only, not unexplored tiles. The model also gets a text version of the minimap.
- Reported effect: Gemini beat Pokemon Blue, the hard-mode Yellow Legacy Elite Four and Crystal according to the Continual Harness paper (section 13 gives the details). Exact numbers for the independent harness vs. a bare harness are unverified.
- Depends on: (a) no game reward; the game's progress is observed; (b) no reset, runs continuously; (c) yes: minimap, pathfinder and map data are game-specific tools built by the developer; (d) code and tool calls; (e) frontier Gemini model.
- Failure modes: Zhang cautioned that the project is not a benchmark for comparing LLMs (jawbreaker.transistor.fm, secondary). Ars Technica reported that Gemini needed significant outside help (secondary, via tagteam.harvard.edu). The Continual Harness paper reports that human-in-the-loop refinement was used.

## 9. Other public LLM Pokemon harnesses (GPT Plays Pokemon)

- Source: no primary write-up found. A fan-run page (shapes.inc/fandom/pokegpt/author, weak) says the GPT_Plays_Pokemon channel's developer added a "memory bank" that lets the model reference past mistakes, reportedly cutting time in repetitive areas such as Mt. Moon. No numbers are given. Treat as unverified.
- Other secondary items from search: The Decoder reports a Gemini 2.5 Pro run on Pokemon Blue that used helper agents for route planning and puzzles plus periodic memory updates ("wouldn't work nearly as well without these support tools"). Unverified beyond this.
- Depends on: unverified.

## 10. lmgame-Bench (Hu et al., 2025)

- Source: "lmgame-Bench: How Good are LLMs at Playing Games?", Lanxiang Hu, Mingjia Huo, Yuxuan Zhang, Haoyang Yu, Eric P. Xing, Ion Stoica, Tajana Rosing, Haojian Jin, Hao Zhang. arXiv:2505.15146, v2 June 2025 (later ICLR 2026 per secondary sources). https://arxiv.org/abs/2505.15146 (abstract only)
- Mechanism: the benchmark is paired with "lightweight perception and memory scaffolds." The abstract says plain LLMs fail partly because of "brittle vision perception." The memory module's mechanism is not on the abstract page. Secondary search summaries say the harness has perception (vision to symbolic or text), memory (game history plus reflective insights) and reasoning (chain-of-thought toggle); these come from a search summary, not the paper, so unverified.
- Reported effect: with-vs-without-harness numbers were not on the abstract page. The secondary summary's claim that perception gave the biggest gains on Sokoban, Tetris and Candy Crush is unverified (the two secondary accounts disagree about memory's role in Sokoban).
- Depends on: (a) game score from the environment; (b) multi-episode, not explicitly; (c) yes, perception and memory scaffolds are game-specific; (d) yes; (e) 13 frontier and open models tested.
- Failure modes: the abstract says the benchmark is challenging, with no failure analysis.

## 11. VideoGameBench (Zhang et al., 2025)

- Source: "VideoGameBench: Can Vision-Language Models complete popular video games?", Alex L. Zhang, Thomas L. Griffiths, Karthik R. Narasimhan, Ofir Press. arXiv:2505.18134 (v3 revised 14 May 2026 per the page). https://arxiv.org/abs/2505.18134 (abstract only)
- Mechanism: no self-improvement is the focus. It is a benchmark. Models get raw frames plus a high-level text on objectives and controls. A VideoGameBench Lite variant pauses the game during inference. The baseline agent (VG-Agent, ReAct-style with a textual scratchpad) is from secondary sources.
- Reported effect (abstract): "The best models, Gemini 2.5 Pro and Claude 3.7 Sonnet, complete only 0.48% of VideoGameBench and 1.6% of VideoGameBench Lite." The abstract gives these figures for the two models together.
- Depends on: (a) game progress is measured against checkpoints; (b) one attempt per game; (c) no game tools; (d) none; (e) frontier models.
- Failure modes (abstract): frontier models "struggle to progress beyond the beginning of each game"; inference latency is "a major limitation." Secondary summaries add loops, overwritten memory, forgotten objectives and a "knowing-doing gap". These are unverified against the full paper.

## 12. BALROG (Paglieri et al., 2024)

- Source: "BALROG: Benchmarking Agentic LLM and VLM Reasoning On Games", Davide Paglieri et al. arXiv:2411.13543 (v1 Nov 2024; ICLR 2025). https://arxiv.org/abs/2411.13543 (abstract only)
- Observations: the abstract says "current models achieve partial success in the easier games, they struggle significantly with more challenging tasks," with NetHack as the hard example. No in-context-learning or memory findings are on the abstract page. The in-context learning claims could not be verified (the full paper would be needed).
- Depends on: benchmark only; no self-improvement mechanism is described.
- Failure modes: unverified.

## 13. Continual Harness (Karten, Zhang et al., 2026): the closest match to the bot's design

- Source: "Continual Harness: Online Adaptation for Self-Improving Foundation Agents", Seth Karten, Joel Zhang, Tersoo Upaa Jr, Ruirong Feng, Wenzhe Li, Chengshuai Shi, Chi Jin (Princeton); Kiran Vodrahalli (Google DeepMind). arXiv:2605.09998, submitted 11 May 2026. https://arxiv.org/html/2605.09998v1 (full text read through WebFetch; numbers are as the page reports them; not independently checked).
- Mechanism: four harness components are self-edited during play: system prompt, sub-agents, skills (text heuristics and executable programs such as BFS/A* pathfinders), and memory. A "Refiner" uses the same model as the agent and runs every F steps after a warm-up of W steps (values not on the page). Each cycle makes four passes, one per component. It works from failure signatures in the recent trajectory (navigation loops, tool-call failures, stalled objectives, missed exploration), not from an explicit game-progress signal. It updates mid-episode, with no reset, contrasting with GEPA-style methods that reset between updates.
- Reported effect (Pokemon Emerald, with Gemini 3.1 Pro): from-scratch Continual Harness reaches "100%" of milestones at a median "$130"; the minimalist harness reaches "98%" for "$215" (about 40% cost reduction). With Flash, bootstrap-updating reaches 80% at $42 vs. 77% at $30 for the minimalist harness. Flash-Lite: minimalist 20% at $11; every Continual Harness variant falls to 33-13%. On skill quality, the path-cost deficit vs. a Dijkstra oracle starts near half and falls to "single digits" early in from-scratch runs.
- Depends on: (a) milestone progress as the measure (the game's milestones); the refiner's trigger is trajectory-based; (b) no reset, but bootstrapping from a prior successful run is studied; (c) yes, the minimal harness has frames, a text map and buttons; expert harness has A* pathfinding, type chart and damage calculator; the self-written skills converged on BFS/A* wrappers; (d) yes, run_code tool; (e) frontier Gemini 3.1 Pro, plus a co-learning experiment that fine-tunes Gemma-4 with a process reward model.
- Failure modes (authors): Flash-Lite never exceeds 20%; Red bootstrap-updating regresses around step 213 when new sub-agents overtake inherited ones; tool creation stops after 500 turns of stall; in a 1,003-turn loop the agent repeated a schema-mismatched payload 842 times while logging progress ("schema fragility and feedback blindness"); most authored memory entries go unused; co-learning not converged.

## 14. Agent Workflow Memory (Wang et al., 2024)

- Source: "Agent Workflow Memory", Zora Zhiruo Wang, Jiayuan Mao, Daniel Fried, Graham Neubig. arXiv:2409.07429, 2024. https://arxiv.org/abs/2409.07429 (abstract only)
- Mechanism: the agent induces reusable multi-step "workflows" from its own past trajectories, either offline from training examples or online from test queries. The relevant workflows are retrieved and inserted into later prompts.
- Reported effect (abstract): "improves the baseline results by 24.6% and 51.1% relative success rate on Mind2Web and WebArena"; online AWM "surpassing baselines from 8.9 to 14.0 absolute points" as train-test gaps widen.
- Depends on: (a) yes, success labels to keep trajectories (inferred; unverified in detail); (b) yes, repeated tasks; (c) no game tools (web tasks); (d) browser environment; (e) GPT-4 class.
- Failure modes: not on the abstract page.

## 15. AutoManual (Chen et al., 2024)

- Source: "AutoManual: Constructing Instruction Manuals by LLM Agents via Interactive Environmental Learning", Minghao Chen, Yihang Li, Yanting Yang, Shiyu Yu, Binbin Lin, Xiaofei He. arXiv:2405.16247 (NeurIPS 2024). https://arxiv.org/abs/2405.16247 (abstract only)
- Mechanism: three LLM roles. Planner writes plans from the current rule set; Builder revises a structured rule system with "case-conditioned prompting" to reduce hallucinated rules; Formulator compiles a human-readable manual. The loop is online, interactive, in the environment. No separate verifier is stated on the abstract page.
- Reported effect (abstract): ALFWorld "97.4% with GPT-4-turbo and 86.2% with GPT-3.5-turbo," with only one simple demonstration.
- Depends on: (a) yes, environment outcome; (b) yes, repeated interactions; (c) no game tools; (d) environment interface; (e) GPT-4-turbo and GPT-3.5-turbo.
- Failure modes: not stated on the abstract page.

## Take-aways for the pimlo bot (evidence only)

- The strongest analogue is Continual Harness (section 13): a same-model refiner edits memory, skills and sub-agents from failure signatures, with no reset. Its results are mixed for a weak model: the weakest model (Flash-Lite) stays below 20%, so self-editing does not rescue a model that cannot follow the schema.
- Across Claude Plays Pokemon, Gemini Plays Pokemon and Continual Harness, the same failure repeats: confident wrong beliefs and screen misreads; loops; and memory the model fails to read or consult (the Claude write-up's "underuse them or forget" and the paper's "most authored entries go unused").
- Most of the reported gains come with game-specific help: pathfinders, minimaps, RAM state, Navigator-style movement tools. The evidence that a model improves with no such tools is weak (Continual Harness's minimalist harness without a pathfinder did worse than the expert one, and Flash-Lite did not improve under self-editing).
- Reflexion, ExpeL, CLIN and AWM all need an environment success signal and repeated trials. Generative Agents needs neither, but is a simulation and reports no numbers.

## Summary table

| system | mechanism (≤10 words) | needs env reward? | needs resets? | game-specific tools? | measured gain |
|---|---|---|---|---|---|
| Reflexion | verbal self-reflection kept in episodic buffer | yes (feedback) | yes (trials) | no | HumanEval 91% vs 80% (GPT-4) |
| Voyager | growing verified JS skill library | yes (feedback, self-verifier) | no | yes (Minecraft API) | 3.3x items, 2.3x distance, 15.3x milestones |
| ExpeL | extracted insights plus experiences recalled | yes (success labels) | yes (training trials) | no | unverified (abstract only) |
| Generative Agents | memory stream and synthesised reflections | no | no | no (sandbox) | none reported on abstract |
| CLIN | persistent causal-abstraction meta-memory | yes (trial outcome) | yes (trials) | no | ScienceWorld +23 vs Reflexion; transfer +4/+13 |
| Cradle | six modules (self-reflection, skills; unverified) | unverified | unverified | no (screen and input) | RDR2 40-min missions; 87% profit in Dealer's Life 2 |
| Claude Plays Pokemon | model-written notes capped ~8k tokens, summary resets | no | no (context reset only) | yes (RAM text, Navigator) | no metric; hours lost to specific errors |
| Gemini Plays Pokemon | critic, notepad, pathfinder, minimap | no | no | yes (minimap, pathfinder) | beat Blue, Yellow hard, Crystal (secondary) |
| GPT_Plays_Pokemon | "memory bank" of past mistakes (fan page) | unverified | unverified | unverified | unverified |
| lmgame-Bench | perception and memory scaffolds for games | game score | unverified | yes (scaffolds) | with-vs-without numbers not on abstract |
| VideoGameBench | benchmark; raw frames and text objectives | checkpoints | no | no | 0.48% full, 1.6% Lite (Gemini 2.5 Pro, Claude 3.7) |
| BALROG | benchmark; games' partial success observed | game score | no | no | unverified (abstract only) |
| Continual Harness | same-model refiner edits prompt, skills, memory | milestones (trajectory triggers) | no | yes (BFS/A* skills, minimap-style text map) | Emerald 100% vs 98% at $130 vs $215; Flash-Lite 20% max |
| AWM | induced reusable workflows from trajectories | yes (success labels, inferred) | yes (repeated tasks) | no | Mind2Web +24.6%, WebArena +51.1% relative |
| AutoManual | three-role rule manual builder | yes (env outcome) | yes (interaction) | no | ALFWorld 97.4% (GPT-4-turbo), 86.2% (GPT-3.5-turbo) |

## Sources opened

- https://arxiv.org/abs/2303.11366 (Reflexion)
- https://arxiv.org/abs/2305.16291 (Voyager)
- https://arxiv.org/abs/2308.10144 (ExpeL)
- https://arxiv.org/abs/2304.03442 (Generative Agents)
- https://arxiv.org/abs/2310.10134 (CLIN)
- https://arxiv.org/abs/2403.03186 (Cradle)
- https://latent.space/reading/claude-plays-pokemon/ (Claude Plays Pokemon, secondary)
- https://www.lesswrong.com/posts/7mqp8uRnnPdbBzJZE/is-gemini-now-better-than-claude-at-pokemon (Gemini, secondary; seen in search results, not opened directly)
- https://arxiv.org/html/2605.09998v1 (Continual Harness)
- https://arxiv.org/abs/2411.13543 (BALROG)
- https://arxiv.org/abs/2505.15146 (lmgame-Bench)
- https://arxiv.org/abs/2505.18134 (VideoGameBench)
- https://arxiv.org/abs/2409.07429 (AWM)
- https://arxiv.org/abs/2405.16247 (AutoManual)
- https://shapes.inc/fandom/pokegpt/author (GPT channel, weak)
