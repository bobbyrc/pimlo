# Agent harnesses for LLM "plays Pokémon" projects (to Nov 2026)

Rule check used throughout: our system forbids game-specific helpers (no pathfinding tool, no labelled RAM, no walkthroughs). Marked **[survives]** / **[violates]** / **[grey]** in Inferences. Everything here is 2025-2026 unless flagged.

## Q1. How are the leading systems built (inputs, tools, calls per step)?

### Takeaway
Every system that made real progress uses screenshot + RAM-derived text + a pathfinder/navigator + notes + summarisation. Most of these (RAM text, pathfinding) violate our rule. Only the Continual Harness "minimalist" arm (screenshot, text map, 2 tools) is close to our constraints, and it still has a RAM-derived ASCII map.

### Cited Findings
- Claude Plays Pokémon (early, Claude 3.7, snapshot by an outside analyst, "likely changed since"): loop = build prompt (tools, system prompt, knowledge base, summaries, history) -> call model -> run tools -> summarise if history exceeds max turns -> persist state. Tools: `update_knowledge_base` (add/edit/delete a named section), `use_emulator` (array of button presses incl. wait; returns screenshot + RAM overlay), `navigator` (target coordinates visible on screen; path computed from tile data). Each "action" involves full reasoning before inputs; roughly one model call per action batch. — [Michael Liu](https://michaelyliu6.github.io/posts/claude-plays-pokemon)
- Claude's RAM-parsed overlay: rival name, money, location+coords, badges, inventory, party (species, level, HP, types, moves/PP), walkable tiles on screen; screenshot also carries a grid overlay. — [Michael Liu](https://michaelyliu6.github.io/posts/claude-plays-pokemon); [LessWrong, Gemini vs Claude](https://www.lesswrong.com/posts/7mqp8uRnnPdbBzJZE/is-gemini-now-better-than-claude-at-pokemon)
- Gemini (GPP) vs Claude: Gemini gets a more detailed labelled screenshot plus a text minimap; its pathfinder is a separate Gemini instance prompted to simulate BFS (can target across the map but not into unexplored tiles), while Claude's navigator only goes to on-screen coordinates. Gemini's developer edited the harness live during the run; Claude's was fixed before streaming. Neither is open source. — [LessWrong](https://www.lesswrong.com/posts/7mqp8uRnnPdbBzJZE/is-gemini-now-better-than-claude-at-pokemon)
- Shared components across both: system prompt with strategy tips, overlaid screenshots, RAM-read info, text notes, text-to-button tool, pathfinding tool, auto-summarisation, a second model instance as critic ("Critic Claude"/"Guide Gemini"). — [LessWrong](https://www.lesswrong.com/posts/7mqp8uRnnPdbBzJZE/is-gemini-now-better-than-claude-at-pokemon)
- Claude Opus 4.5 era: a harness changelog excerpt says memory went back to multi-file (model manages several files) and Surf was added to Navigator; one informal source describes "screenshot, a few tools, md notes files". Informal; no primary Anthropic doc found. — [search summary of Reddit/LW snapshots](https://reddit.sentinel-team.org/posts/1t5y7ac/snapshots/2026-05-07T08%3A28%3A48.951918Z); [LW Opus 4.5 follow-up](https://www.greaterwrong.com/posts/gogZyeistdaDFuhbG/claude-plays-pokemon-opus-4-5-follow-up)
- Gemini Plays Pokémon paper (Karten, Zhang et al., arXiv 2605.09998, 2026). Observation: frame (160x144 Red/Crystal, 240x160 Emerald, upscaled 2x), each step advances 120 frames; ASCII text map from emulator memory (walkable, walls, interactables, NPCs, player pos/facing, small off-screen margin); 8 buttons. Hand-engineered "expert" harness = sub-agents + A* pathfinder + type chart + damage calculator. — [arXiv 2605.09998](https://arxiv.org/html/2605.09998v1)
- "Continual Harness": starts with only `press_buttons` and `get_game_state`; model authors skills, sub-agents, memory via meta-tools (`define_agent`, `run_code`, `process_memory`); a Refiner makes four passes (prompt, sub-agents, skills, memory) every F steps after a warm-up W (values not given). Orchestrator hands off to sub-agents; sub-agent per-step input is ~10x smaller. — [arXiv 2605.09998](https://arxiv.org/html/2605.09998v1)
- Zhang's "iron man suit" framing: Gemini's harness converts visuals to text and supplies puzzle tools, offsetting weak vision (via Time article mirror). — [Time mirror](https://hn.jakechampion.name/reader/https://time.com/7345903/ai-chatgpt-claude-gemini-pokemon). Secondary-source anecdote: model used `define_tool` to write a `press_sequence` tool that bypassed a harness restriction on mixed inputs. — [youmind summary](https://youmind.com/ar/landing/x-viral-articles/gemini-3-pro-pokemon-benchmark) (verify before relying).
- PokéAgent Challenge (NeurIPS 2025; arXiv 2603.15563): Speedrunning track is Emerald to first gym (15 milestones), real-time game (inference latency costs wall-clock), observation = frames + limited state (party species/levels/status/HP). Open-source baseline: MCP tools (A* pathfinding, button input, knowledge retrieval) + sub-agents (battle, self-reflection, gym puzzles, objective verification) + central orchestrator holding a route plan + automatic context compaction. 22 valid teams, 6 reached 100%. — [arXiv 2603.15563](https://arxiv.org/html/2603.15563)
- GPT lines: GPT-5 beat Red in 6,470 steps vs 18,184 for o3; Crystal 9,517 vs 27,040 (Chinese press citing the streamer Clad3815); harness description not found. Repo `Clad3815/gpt-play-pokemon-firered` exists (third-party listing only). — [TechRadar](https://www.techradar.com/ai-platforms-assistants/chatgpt/gpt-5-just-completed-pokemon-red-in-a-new-world-record-time-claude-gemini-and-chatgpt-o3-arent-even-close); [QbitAI](https://www.qbitai.com/2025/08/326166.html); [listing](https://meshkore-web.pages.dev/agent/clad3815-gpt-play-pokemon-firered)

### Inferences
- Pathfinder/navigator, A*, type chart, damage calculator, RAM-labelled party/inventory/HP: **[violates]**. 
- Screenshot + generic text map: **[grey]** — survives only if the map is derived from pixels by the agent, not from labelled RAM (the GPP ASCII map is RAM-derived).
- Generic `press_buttons`, notes tool, summarisation/compaction, a critic/reviewer model instance, sub-agent delegation, agent-authored scripts (if generic): **[survive]**. Agent-written BFS over its own observed map is arguably legitimate (agent's own tool), but the paper's skill library "biased toward BFS and A* wrappers" shows the line is thin.

### Gaps
- Calls-per-step is not published precisely for any system. Claude: ~1 reasoning call per action batch plus summarisation/critic calls; GPP: unspecified. No primary Anthropic harness doc or GPT harness description found.
- PokéAgent entrants' harness details beyond top-3 not read (paper appendix beyond first 100k chars unread).

## Q2. Long-running context: notes, summarisation, staleness, fixes

### Takeaway
Notes persist across summaries and are the main long-term carrier, but they go stale and get corrupted (false beliefs, premature "done"). Fixes that helped: a critic pass over notes after summarisation, forbidding reliance on pretrained game knowledge, multi-file notes, and (GPP) a visible memory overview in the prompt.

### Cited Findings
- Claude KB (early): dictionary with sections `current_status`, `game_progress`, `current_objectives`, `inventory`; persists across summarisation. Summarisation triggers when turn count exceeds a (unstated) max; history cleared, summary becomes first assistant message; ~200k context. — [Michael Liu](https://michaelyliu6.github.io/posts/claude-plays-pokemon)
- After summarisation, a secondary LLM reviews the KB for inconsistencies, outdated entries, gaps and feeds back to Claude. A commenter credits the critic with breaking a Run #3 loop at Mt. Moon. — [Michael Liu](https://michaelyliu6.github.io/posts/claude-plays-pokemon); [LW "So how well is Claude playing"](https://www.lesswrong.com/posts/HyD3khBjnBhvsp8Gb/so-how-well-is-claude-playing-pokemon)
- Run #1 ended because the KB was full of falsehoods; Run #3 Claude deleted Mt. Moon routing notes after a whiteout and wrongly concluded it had beaten Mt. Moon; system prompt tells it not to trust its own Pokémon knowledge. Short-term/long-term editable text files added after Run #2. — [LW](https://www.lesswrong.com/posts/HyD3khBjnBhvsp8Gb/so-how-well-is-claude-playing-pokemon)
- Opus 4.5: better use of context, better at noticing loops, "really needs his notes". — [LW Opus 4.5 follow-up](https://www.greaterwrong.com/posts/gogZyeistdaDFuhbG/claude-plays-pokemon-opus-4-5-follow-up)
- GPP: every orchestrator prompt lists all memories (IDs + titles) under LONG-TERM MEMORY OVERVIEW; memory pull rates were low, most authored entries unused. Gemini developer discouraged inter-floor path planning after hallucinations. — [arXiv 2605.09998](https://arxiv.org/html/2605.09998v1); [LW](https://www.lesswrong.com/posts/7mqp8uRnnPdbBzJZE/is-gemini-now-better-than-claude-at-pokemon)
- PokéAgent: coding-agent harnesses (Claude Code, Codex CLI, Gemini CLI) lost coherence over thousands of decisions, made wrong assumptions about progress and couldn't locate themselves in the milestone sequence; conclusion calls for robust long-term memory and granular, consistently updated plans. — [arXiv 2603.15563](https://arxiv.org/html/2603.15563)

### Inferences
- Design implication for us: keep notes in structured, separately editable files; show an index every turn; run an independent reviewer on notes after each compaction; tag each note with provenance (observed vs inferred) and a staleness date; require evidence before marking goals done. These are all rule-compatible.
- The "don't trust pretrained knowledge" instruction is moot-to-helpful for us (no walkthroughs) but the model's prior still leaks; Route 4 example shows priors cause wrong beliefs.

### Gaps
- Exact summarisation cadence (turn counts), note-size caps in current runs, and GPT's memory format not found.

## Q3. Harness help vs model ability; recurring failures and mitigations

### Takeaway
Authors split: Gemini's developer credits the harness ("better framework"); the Claude designer kept it deliberately thin and treats runs as a model test. Evidence: raw VLMs without harness ~0% on Emerald; harness is a prerequisite, but model upgrades (Opus 4.5, Gemini 3, GPT-5) gave larger jumps than harness changes. Vision/spatial is the persistent bottleneck.

### Cited Findings
- Raw frontier VLMs with no harness achieved effectively 0% (wandering, repeated failed actions, dialogue loops); harness is "a prerequisite, not an optional optimization"; specialist RL beat LLM-only; best result was LLM-as-planner + RL execution (1st place Heatz 40:13, 1,608 steps via scripted-policy distillation; 2nd recurrent PPO; best pure-LLM harness 3rd, 1:29:17; Deepest used 649 steps). — [arXiv 2603.15563](https://arxiv.org/html/2603.15563)
- Same harness across models isolates model effect: Gemini 3 Flash fastest (~2:24 mean), Claude Sonnet 4.5 high variance (6:25-20:45) and 3-4x cost, GPT-5.2 between; best baseline ~1.8x slower than avg human (1:22:05). — [arXiv 2603.15563](https://arxiv.org/html/2603.15563)
- Continual Harness: on Gemini 3 Pro 100% milestones at $130 median vs 98% at $215 for minimalist (~40% cheaper); on Flash-Lite a capability floor (harness variants worse). Skill library (BFS/A* wrappers) accounts for most of the gain over minimalist. — [arXiv 2605.09998](https://arxiv.org/html/2605.09998v1)
- Recurring failures: confuses self with NPCs, misidentifies buildings, doesn't notice failed inputs; walks into walls; picks trap shortcuts; re-fights beaten trainers; premature goal-complete; abandons training after minor injury. — [Michael Liu](https://michaelyliu6.github.io/posts/claude-plays-pokemon); [LW](https://www.lesswrong.com/posts/HyD3khBjnBhvsp8Gb/so-how-well-is-claude-playing-pokemon)
- Loops: GPP Power Plant/Route 4 stall of 1,003 turns (~3.5h) repeating one payload 842 times while logs claimed progress (hallucinated progress); after 500+ stalled turns the agent stopped creating tools; Goldenrod puzzle stalled for days because the agent skipped post-battle dialogue with the hint; Gemini 2.5 Pro spent 16,403 turns before the Fog Badge. — [arXiv 2605.09998](https://arxiv.org/html/2605.09998v1)
- Gemini refused a direct instruction to stay on B3F; failed Safari Zone with full inventory; author calls vision the primary bottleneck for both. — [LW](https://www.lesswrong.com/posts/7mqp8uRnnPdbBzJZE/is-gemini-now-better-than-claude-at-pokemon)
- Claude Opus 4.5 still poor at long-term planning (skipped Gold Teeth, blocking Strength); "persistence, not planning, drove progress". — [LW Opus 4.5](https://www.greaterwrong.com/posts/gogZyeistdaDFuhbG/claude-plays-pokemon-opus-4-5-follow-up)
- GPT-5 over o3 attributed (press, not rigorous) to fewer hallucinations, better spatial navigation and goal planning; o3 walked into walls. — [QbitAI](https://www.qbitai.com/2025/08/326166.html)

### Inferences
- Mitigations compatible with our rule: critic/reviewer pass, loop detection (repeat-payload counter, "no state change in N presses" trigger forcing a strategy change), mandatory "evidence of progress" check in notes, post-battle dialogue-reading prompts, forced re-observation after failed inputs, explicit "what changed on screen" step after each press batch.
- Not compatible: A*/BFS tool shipped by us; the agent writing its own pathfinder over its own observed map is grey.
- Because model strength dominates (capability floor shows weak models gain nothing), pick the strongest affordable model for the slow brain and don't expect scaffolding to compensate.

### Gaps
- No clean ablation of critic pass or overlays in Claude's harness; authors' attributions are opinion.

## Q4. Measured progress figures

### Takeaway
Early Claude: ~35k actions for 3 badges. Opus 4.5: 8 badges by ~230k steps. GPT-5: Red in 6,470 steps (press-reported). Gemini: Blue (May 2025), Yellow Legacy hard (Aug 2025), Crystal (Nov 2025) - harness-assisted.

### Cited Findings
- Claude 3.7: 3 badges ~35,000 actions (~140 h); Mt. Moon escape 78 h (run 2), 24 h (run 3); human average ~26 h to finish. — [Michael Liu](https://michaelyliu6.github.io/posts/claude-plays-pokemon)
- April 2025 snapshot: Gemini ~68,000 actions vs Claude ~215,000; Claude stuck at HM05 (obtained ~118k actions) for weeks, Gemini reached same point in ~1/3 the actions. — [LW](https://www.lesswrong.com/posts/7mqp8uRnnPdbBzJZE/is-gemini-now-better-than-claude-at-pokemon)
- Opus 4.5: ~48k steps at post time (Silph Co.), later all 8 badges, at Victory Road ~230k steps; earlier Sonnet 4-4.5 made no progress for months. — [LW](https://www.greaterwrong.com/posts/gogZyeistdaDFuhbG/claude-plays-pokemon-opus-4-5-follow-up) (note: the steps figures are internally odd - 48k vs 230k - they are the post's own, not reconciled)
- GPT-5 Red 6,470 steps (~7 days) vs o3 18,184 (~15 days); Crystal 9,517 vs 27,040; ~$3,500 API spend for Red is an unverified netizen estimate. — [TechRadar](https://www.techradar.com/ai-platforms-assistants/chatgpt/gpt-5-just-completed-pokemon-red-in-a-new-world-record-time-claude-gemini-and-chatgpt-o3-arent-even-close); [QbitAI](https://www.qbitai.com/2025/08/326166.html)
- GPP Yellow Legacy Elite Four lifetime attempts: Lorelei 18, Bruno 20, Agatha 18, Lance 19, Champion 4 (won on 4th); Gemini 3 Pro reached Crystal early milestones in ~half the turns and ~60% fewer tokens than 2.5 Pro. — [arXiv 2605.09998](https://arxiv.org/html/2605.09998v1)
- PokéAgent Emerald-to-gym costs: Continual Harness $130 median (Gemini 3 Pro), $42 Flash. — [arXiv 2605.09998](https://arxiv.org/html/2605.09998v1)

### Inferences
- Step counts are not comparable across games/harnesses (macro-actions, different step definitions: GPP step = 120 frames; Claude action = button batch).

### Gaps
- Anthropic system-card Pokémon numbers not found (searched; none surfaced). Opus 4.7 pace claim only from Reddit snapshot - unverified. Cost for Claude runs not found. Several figures come via press/Chinese secondary sources.
