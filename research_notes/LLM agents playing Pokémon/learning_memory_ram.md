# Learning over time without weight updates, goal-free exploration, and inferring RAM semantics

## (a) In-context learning and notebook memory for long-horizon agents

### Takeaway
The methods that worked share one pattern: the agent stores only verified, small, retrievable units (code skills, short insights, a capped notes file) and has a counting or review step that deletes or demotes entries. Unverified self-written notes go wrong, and agents are slow to notice (Claude Plays Pokemon). For our notebook-only agent, "verify before writing, vote and expire entries, cap the size" is the transferable core.

### Cited Findings
- Voyager keeps a skill library of executable code. Each verified program is stored in a vector DB, keyed by the embedding of an LLM-written description of the program. — [Voyager HTML](https://arxiv.org/html/2305.16291v2)
- Voyager retrieval: the LLM first writes a general suggestion for the new task. That suggestion plus environment feedback becomes the query, and the top-5 skills are retrieved. — [Voyager HTML](https://arxiv.org/html/2305.16291v2)
- Voyager only stores a skill after a separate GPT-4 critic judges the task done (self-verification). There are at most 4 code-generation rounds per task, and failed tasks are skipped, not stored. — [Voyager HTML](https://arxiv.org/html/2305.16291v2)
- Voyager ablations: a random curriculum cut discovered items by 93%. Removing self-verification cut them by 73%, the most important feedback type. Without the skill library it plateaus later (no percentage found in the text I read). — [Voyager HTML](https://arxiv.org/html/2305.16291v2)
- Voyager headline results: 3.3x more unique items, 2.3x longer distances travelled, tech-tree milestones up to 15.3x faster than prior methods. — [Voyager abstract](https://arxiv.org/abs/2305.16291)
- Reflexion: after each attempt the agent writes a text reflection on the feedback and keeps it in an episodic buffer that conditions later trials. No weight updates. 91% pass@1 on HumanEval vs 80% for GPT-4. — [Reflexion abstract](https://arxiv.org/abs/2303.11366)
- ExpeL extracts natural-language insights from experience with operators ADD, EDIT, UPVOTE, DOWNVOTE. A new insight starts at importance count 2. UPVOTE or EDIT raises it, DOWNVOTE lowers it, and the insight is removed at 0. This is the paper's guard against noise from suboptimal "successful" trajectories. — [ExpeL HTML](https://arxiv.org/html/2308.10144v3)
- ExpeL results: ALFWorld 40.0% (ReAct) to 59.0% (full ExpeL). HotpotQA 28.0% to 39.0%. Learned insights beat hand-crafted ones (32.0% vs 39.0% full). Retrieving examples by task similarity (59.0%) beat random sampling (42.5%). Adding reflections to insight extraction hurt (29.0%). Note: the paper's own text on the Reflexion comparison is internally inconsistent. — [ExpeL HTML](https://arxiv.org/html/2308.10144v3)
- Generative Agents memory stream: retrieval scores each memory on recency (exponential decay), importance (LLM-rated 1-10) and relevance (embedding cosine). Reflections are written back into the stream as higher-level memories. The paper's claim is that observation, planning and reflection each matter for believability; I could not verify per-factor numbers. Secondary sources only. — [Summary](https://pumacp.github.io/puma-vault/30---Permanent/31-Concepts/PN-GenerativeAgents-Simulacra); [Emergentmind](https://www.emergentmind.com/papers/2304.03442)
- MemGPT/Letta: main context (like RAM) plus external archival storage (like disk). The model itself calls functions such as core_memory_replace and archival_memory_search to page memory. Secondary source only. — [Summary of Park/Packer comparison](https://arxiv.org/pdf/2605.17625)
- Claude Plays Pokemon (secondary write-ups, approximate): a knowledge base with sections (status, progress, objectives, inventory) is edited via tool calls and capped around 8,000 tokens. History is summarized when long, and the knowledge base carries facts across summaries. A second LLM reviews the knowledge base after summarization for inconsistent or outdated entries. Claude was "incredibly slow" to notice that a wrong self-written entry was misleading it. Cross-game transfer was only proposed. A 2026 community post describes a leaner harness with screenshot, few tools and md notes files. — [Search-result summary of blogs](https://michaelyliu6.github.io/posts/claude-plays-pokemon); [So how well is Claude playing Pokémon?](https://www.greaterwrong.com/posts/HyD3khBjnBhvsp8Gb/so-how-well-is-claude-playing-pokemon)
- Surveys: the six atomic memory operations are Consolidation, Updating, Indexing, Forgetting, Retrieval and Compression-style management — [Rethinking Memory in LLM based Agents](https://arxiv.org/abs/2505.00675v3). The Mar 2026 survey frames memory as a "write-manage-read loop", lists contradiction handling and learned forgetting as open challenges, and the search summary reports it warns stale recall can be worse than none (the abstract alone does not say this; unconfirmed). — [Memory for Autonomous LLM Agents](https://arxiv.org/abs/2603.07670); [Memory in the Age of AI Agents](https://arxiv.org/abs/2512.13564v2)

### Inferences
- Fit for our agent: use the notebook as (1) a small always-in-prompt "beliefs" file with a hard token cap (Claude Plays Pokemon style), (2) a larger searchable log/archive of raw experiments (MemGPT style).
- Each belief should carry: claim, evidence (frame/RAM diff reference), confidence count (ExpeL-style up/down votes), and last-confirmed time. Delete at 0. Entries are written only after a test that could have failed (Voyager's critic idea). This is the main anti-staleness mechanism found; it is my synthesis, not a measured result.
- Voyager's "skills" map to saved, re-runnable button sequences or routines ("walk to door", "open menu"), described in text so they can be retrieved.
- Periodic review pass by a fresh prompt (Claude Plays Pokemon's second reviewer) fits as a cheap consolidation step; evidence for its effectiveness is anecdotal.
- Reflections alone may hurt (ExpeL HotpotQA 29% vs 39%): prefer insights tied to outcomes over free-form self-commentary.

### Gaps
- Did not read primary text of Generative Agents or MemGPT; ablation numbers unverified.
- No primary Anthropic source for Claude Plays Pokemon's memory design; only blogs and forum posts.
- Did not review 2025-2026 memory papers beyond abstracts and surveys (e.g. AutoMem 2607.01224 appeared in search but was not read).
- Voyager skill-library ablation numbers not retrieved.

## (b) Exploration without task rewards

### Takeaway
Go-Explore's recipe (archive of reached states, return to a rarely-visited one, then explore) is the closest transfer to an LLM that picks its own goals, with "new tile or new screen" as the novelty signal. The Pokemon RL paper shows novelty alone works but needs balancing, and every extra reward gets exploited.

### Cited Findings
- Go-Explore principles: remember previously visited states; return to a promising state without exploration, then explore from it. Montezuma's Revenge average over 43k, nearly 4x prior SOTA; Pitfall scored above zero (mean near 60k) with domain knowledge. — [Go-Explore abstract](https://arxiv.org/abs/1901.10995)
- Go-Explore cells without domain knowledge: grayscale frame downscaled to 11x8 with intensities 0-8. With domain knowledge: agent x,y (16x16 grid), room, level, keys. Cells get selection weights favouring rarely visited cells, cells that recently produced new cells, and cells likely near undiscovered ones; no weight is zero. — [Go-Explore ar5iv](https://ar5iv.labs.arxiv.org/html/1901.10995)
- The downscaled-image cells in Pitfall found only about 22 rooms and no reward; domain-knowledge cells (x,y,room) visited all 255 rooms. In Montezuma, image cells solved level 1 in 57% of runs; domain-knowledge cells averaged 148,220 before robustification. — [Go-Explore ar5iv](https://ar5iv.labs.arxiv.org/html/1901.10995)
- Pokemon Red RL paper (Whidden et al., PPO): +0.005 per new overworld coordinate visited in an episode. Removing it gave 0 milestones. Scaling it 10x made the agent explore almost exclusively and rarely beat Brock. — [Pokemon Red via RL (ar5iv)](https://ar5iv.labs.arxiv.org/html/2502.19920)
- Observation includes a 48x48 binary crop of visited coordinates around the player, a 72x80 grayscale screen with 3 stacked frames, and a state vector (party HP/levels, event flags). — [ar5iv](https://ar5iv.labs.arxiv.org/html/2502.19920)
- Stuck handling: no explicit stuck detector. They used a dynamic step budget (10,240 steps plus 2,048 per completed event) and random button presses at reset. — [ar5iv](https://ar5iv.labs.arxiv.org/html/2502.19920)
- Reward-shaping failures: agents farmed the heal reward on wild Zubats; large navigation reward made the agent skip battles and menus; discounting biased starter choice; nothing solved the Cut tree blocking Vermilion. — [ar5iv](https://ar5iv.labs.arxiv.org/html/2502.19920)
- Video write-ups (secondary): novelty reward got fixated on Pallet Town because animations kept triggering it; one heavy penalty (losing Pokemon) made the agent avoid Pokemon Centers entirely. — [Search summary of Whidden coverage](https://www.techeblog.com/peter-whidden-training-ai-play-pokemon-red/)
- The paper suggests curiosity / Random Network Distillation as future work and says reading RAM to detect decision points could reduce wasted steps. — [ar5iv](https://ar5iv.labs.arxiv.org/html/2502.19920)

### Inferences
- Notebook version of the Go-Explore archive: a table of "places/states" keyed by a cheap signature (screen hash, plus any RAM bytes the agent believes are map/position), each with visit count, how to return (save-state or button route), and untried actions. Pick goals by lowest visit count or most untried actions.
- Pitfall result suggests a purely pixel-hash cell is too coarse for some games; once the agent has a belief about position/map bytes it should upgrade its cell key to them. Animation noise (the Pallet Town issue) says: exclude bytes/pixels that change without player action from the signature.
- Counting "new coordinates" needs a position belief from RAM discovery (question c); before that, screen-hash novelty is the fallback.
- Exploration bonus and self-set goals should be capped per episode; the 10x navigation result implies pure novelty-seeking skips game progress.
- Stuck detection is an addition the RL paper did not have: LLM can compare recent N states for no new signatures and force a goal change.

### Gaps
- Did not read Whidden's own repo/video; only the paper and secondary summaries. The paper does not describe KNN novelty (my search snippet suggested it; the paper text did not confirm).
- No find on LLM-specific self-goal-setting exploration beyond Voyager's automatic curriculum (ablation: random curriculum -93% items).
- Count-based and curiosity (RND/ICM) methods not researched in detail.

## (c) Discovering RAM semantics from observation

### Takeaway
The TAS RAM-search technique (filter candidate addresses by greater/less/equal/changed-N-times against a previous value across controlled actions) is mechanical and fits an agent well. AtariARI shows the full task is feasible (labels exist for position, score, lives, clock), but I found no documented case of an LLM agent autonomously inferring RAM meaning end to end.

### Cited Findings
- TASVideos RAM Search operators: less than, greater than, equal variants, "different by" a value, modulo (helps find timers). "Compare to" can be previous value or a specific value. Previous value updates at the last Search or each frame depending on the setting. Autosearch can run every frame. — [TASVideos RAM Search](https://tasvideos.org/EmulatorResources/RamSearch)
- Heuristics from forum users: moving right usually increases an X value, left decreases it, but Y axis is often inverted. Change-count searches: "equal to 0 changes" while standing still, "greater than 60 changes" while moving. Signed vs unsigned must be watched. — [TASVideos RAM Search](https://tasvideos.org/EmulatorResources/RamSearch); [forum](https://tasvideos.org/Forum/Topics/4844)
- AtariARI: ALE exposes 128 bytes of RAM; the authors labelled 308 variables across 22 games from commented disassemblies and community archives. Categories: agent localization, small-object localization, other localization, score/clock/lives/display, misc (room, facing). — [AtariARI ar5iv](https://ar5iv.labs.arxiv.org/html/1906.08226)
- AtariARI probing: variables with entropy below 0.6 were pruned; each variable is a single byte (256-way classification). Linear probes on frozen representations: majority 0.14 F1, random CNN 0.44, ST-DIM 0.68, supervised 0.82. Small-object and agent localization were hardest; score/clock/lives easiest. In Boxing the on-screen clock was easy to predict. — [AtariARI ar5iv](https://ar5iv.labs.arxiv.org/html/1906.08226)
- Existing LLM-and-RAM work is tool-assisted: CEGM and Cheat Engine Bridge give an LLM access to Cheat Engine for locating addresses, offsets and pointer chains; Pokemon LLM agents read RAM via PyBoy at fixed US-release addresses taken from the pret decompilation (given, not discovered). An Animal Crossing hacker found a dialogue buffer by scanning RAM and cross-validating across repeated conversations using a custom scanner, not an LLM. — [CEGM](https://mcpmarket.com/server/cegm); [pokemon-agent](https://hn.jakechampion.name/reader/https://github.com/papercomputeco/pokemon); [Animal Crossing](https://ai-paper-delta.vercel.app/en/papers/hn_45192655)

### Inferences
- Concrete agent procedure (my synthesis of the TAS method): keep a candidate set per hypothesis. Experiment loop: (1) take a baseline snapshot; (2) perform one controlled action (step right, open menu, take damage); (3) read the diff; (4) record which bytes changed with direction; (5) repeat with the same action and with a contrasting action; intersect. Bytes that change on action A but not on idle, and with sign consistent across repeats, are candidates (e.g. X). Verify by predicting the next change and being right.
- Noise handling: first run an idle control (no input, N frames) and add every byte that changes to a "noisy" blacklist (timers, RNG, animation counters). Use change-count and modulo-style tests: a byte that increments every frame is a timer/frame counter; a byte that changes only on input is more likely state. Re-test the blacklist periodically because screen transitions can activate other counters.
- Observation count: I found no source measuring this. Likely a handful (roughly 3-5) of controlled repeats suffice for position-like bytes with an idle control; this is an estimate, not evidence. Treat low-entropy bytes (AtariARI pruned entropy < 0.6) as uninformative for discovery.
- Multi-byte values (16-bit counters, BCD scores, and pairs of coordinates) are a known complication in TAS tools (size and endianness choices); the agent should test 1-, 2-byte readings.
- Link to exploration: once X/Y/map bytes are confirmed, they feed the Go-Explore cell key and visited-coordinate count (as in the RL paper).
- Notebook format: a RAM map table with address, hypothesized meaning, evidence (experiment ids), confidence count, and "noisy" flag; confidence downvoted when a prediction fails (ExpeL-style).

### Gaps
- No peer-reviewed or documented work found where an LLM autonomously infers RAM semantics from diffs; the searches surfaced only tooling and manual cases.
- No quantitative source for the number of observations needed; TASVideos pages are procedural guides, not measurements.
- BizHawk-specific current docs not retrieved (only the general TASVideos RAM Search page).
- AtariARI is about Atari (128 bytes); Game Boy (8 KB of WRAM) has a much larger candidate space, which I did not find sources on.
