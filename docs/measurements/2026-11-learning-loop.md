# The learning loop: is pimlo learning within a run, and where does the loop break? (2026-11-12)

Phase 1 of the learning-loop stream: diagnosis and proposals only. No product code or settings changed.
The owner's question: "pimlo is stagnant, so we need to figure out how to improve pimlo's self-improvement
loop." Every number below names its source; the commands to rerun are at the end. Scripts and small data
files are in `docs/measurements/2026-11-learning-loop/`.

## Result

**No run shows a learning curve.** Across five runs (about 21,000 turns, four models, two games) no measure of
competence improves from the start of a run to its end, with two exceptions. Exact repeats of presses that
already did nothing fall a little in three of six model groups. And the one run that made progress (Qwen 3.8
Flash Next, 4 milestones in 1,015 turns) reached more new screens late than early; by inference it got there
on what the model already knew about the game, not on what it learned: its notebook names places and rules from
the real game that its screens had not shown, it cast 1 vote in its first 824 archived turns (62 more came in
its last 90, after its last milestone), and it never removed an entry.

**The loop breaks at evaluation and credit assignment, not at recall.** The notebook is always in the prompt,
and in 424 of 460 turns a model judge found an entry bearing on what the bot was doing. What is missing is the step
after acting:

- **Nobody checks the prediction.** When the model wrote an `expect`, the next screen matched it in 11 of 314
  judged turns, partly in 39. The model took its previous prediction into account in 51 of 457 turns (11%).
- **Votes do not track what happened.** The rank correlation between an entry's votes and how often relying
  on it led to a new screen is −0.16, 0.00 and −0.04 in the three runs with enough voted entries. Entries relied on in 10 or
  more turns without one new screen held up to 20 votes.
- **The notebook churns instead of accumulating.** In the three long runs 66–93% of entries end voted out, and 25–68%
  of new entries re-add the topic of an entry that was voted out earlier.
- **Failed plans are repeated.** In 346 of 460 turns (75%) the judge found the model retrying a plan that its
  own recent turns show failing at least twice.
- **Evidence the harness already gives is not acted on.** Haiku 5.5 walked up and down one staircase for 73
  minutes (41 or more floor changes). All 1,373 of its prompts carried an operator message about those stairs
  pinned as the instruction to keep following, and a sampled prompt also said "seen it 193 times before", "new
  screens in your last 50 turns: 0" and "stuck 34 times under it".

**Two small replays (one sample per case) point away from fixes that only add text for the model.** (A) Writing next to each misleading entry
how often relying on it led anywhere moved Gemma 4 26B from acting on the entry in 2 of 24 replies to 5 of 24,
and Haiku 5.5 from 3 of 23 to 7 of 23; the pass bar was 40%. (C) Asked whether its own prediction came true,
Gemma agreed with the judge on came-true against did-not in 60 of 90 cases (55 of 90 on the three-way answer)
and called 20 of 72 failed predictions a success. By inference, votes driven by the model's own grading would
be wrong roughly one time in three for this model.

**Recommendation:** direction 1, let the harness do the credit assignment from outcomes it measures itself
(new screen, seen screen, changed, unchanged), instead of relying on the model's votes. It costs about 10 extra output tokens a
turn, it cannot leak game knowledge, and its offline test runs on recorded data for free. It changes
how the notebook keeps entries, so it needs the owner's approval. Directions 2 (a separate slot for "what the
screen shows now") and 3 (predictions in a form the harness can score) are below.

Spend: **$0.278** of the $2.00 cap (judge $0.245, Haiku replay $0.033); Gemma ran locally on aspen, already
loaded, at no cost. No model was loaded or unloaded.

## Terms

- **Turn:** one cycle: the model gets the screen and the prompt, replies with presses, an `expect` (one
  sentence predicting the next screen) and notebook operations.
- **Notebook:** the bot's only memory. Entries (beliefs, lessons, places) carry votes; the model adds, edits,
  votes and forgets them. At 0 votes an entry is deleted; when the notebook is full, low-vote entries go first.
- **Screen cluster:** the harness's 64-bit screen fingerprint, with fingerprints within 4 bits counted as one
  screen (`pimlo.screens.nearest`). "New screen" means a cluster never seen before in the run.
- **Outcome of a turn:** compares the screen at the start of the turn with the screen at the start of the next
  one: *new* (new cluster), *seen* (another known cluster), *changed* (same cluster, some pixels differ),
  *unchanged* (identical pixels). Measured from the archived frames; no game knowledge.
- **Relied on an entry:** the turn's thought names the entry's id or repeats four words in a row from it.
- **Judge:** Claude Haiku 5.5 on OpenRouter, shown the screen before and after a turn, the prompt the bot saw
  and its answer, asked nine fixed multiple-choice questions (`judge_call.py` holds the exact text).

## Data

| Run | Game | Slow model | Turns | Hours | Milestones (turn reached) | Stuck events |
|---|---|---|---|---|---|---|
| `qwen3-8-flash-next-20261112-120814` | Pokémon Red | bt0/qwen3.8-flash-next (thinking on from about 13:44) | 1,015 | 4.4 | starter 401, rival 418, Route 1 466, Viridian City 578 | 531 (445 repeat) |
| `qwen3-8-flash-next-press-20261112-163457` (live, copied at 18:56) | Pokémon Red | same, plus press_cap | 141 | 2.3 | none; still in the first room | 5 |
| `pokemon-ornith-gemma-fre-20261111-161647` | Pokémon Red | mostly the 27B Qwen fine-tune; Haiku 5.5 for 1,373 turns (20:58–22:11) | 6,134 | 19.8 | starter 5,261 | 629 |
| `ps2-press-outcomes-2h-be-20261111-041725` | Phantasy Star II | Ornith 1.5 35B | 10,077 | 12.0 | no plug-in, so no positions or milestones; 1,430 distinct screen fingerprints | 805 |
| `pure-ornith-2h-bench-20261110-201030` | Pokémon Red | Ornith 1.5 35B | 3,737 | 4.8 | none | 198 |

Turns, milestones and stuck events: `progress.json` and `events.jsonl` of each run. Per-turn records (prompt,
answer, frame) come from the history archive: 915, 82, 6,141, 10,078 and 3,751 records (the archive misses
some turns of the two Qwen runs). Copies were taken read-only from apple to a scratch folder.

Two archive facts that cost time: a frame's PNG is stored only the first time its hash appears, and later
records carry only the hash (resolve by hash; all 20,967 records resolve); and the stuck line's wording changed
on 2026-11-12, so counting "You are flagged as stuck" in old prompts undercounts (36 flagged turns against 629
stuck events in the 2026-11-11 run). Stuck counts here come from `events.jsonl`.

## 1. Is the bot learning within a run?

A learning bot should, over a run, reach new places more often, repeat dead ends less, predict better, and
keep a notebook that converges on entries that work. Each run's play turns are split into 10 equal parts;
"early" is the first two, "late" the last two (`metrics.py`, full tables in `results/metrics.md`).

| Group (play turns) | New screen, early → late | Repeat of a press set that did nothing on this screen | Thought near-copy of one of the last 20 | Notebook entries at ≤1 vote |
|---|---|---|---|---|
| Qwen Flash, 1,015-turn run (913) | 13.6% → 37.4% | 0.0% → 0.0% | 34.8% → 4.4% | 31% → 47% |
| Qwen Flash, live press_cap run (82) | 27.8% → 0.0% | 0.0% → 6.2% | 16.7% → 6.2% | 0% → 0% |
| Qwen 27B fine-tune, 2026-11-11 run (4,393) | 11.8% → 2.2% | 6.0% → 1.5% | 23.0% → 7.9% | 13% → 48% |
| Haiku 5.5, same run (1,373) | 0.7% → 0.0% | 0.4% → 1.5% | 25.4% → 36.1% | 6% → 6% |
| Ornith, Phantasy Star II (9,369) | 8.5% → 3.7% | 9.4% → 5.2% | 3.3% → 11.1% | 46% → 36% |
| Ornith, pure bench (3,634) | 10.3% → 4.5% | 4.9% → 3.6% | 3.0% → 1.9% | 39% → 58% |

- **New places:** the share of turns on a never-seen screen falls in every run except the 1,015-turn Qwen run,
  which reached new areas mid-run. Its notebook then held entries such as "the fence around Viridian City north
  is a story gate (needs Boulder badge)": names and rules from the real game that its screens had not shown.
  Its progress is what the model already knew, not something it learned in the run.
- **Dead ends:** exact repeats of a press set that previously left the same screen unchanged fall in three
  runs (9.4% → 5.2%, 6.0% → 1.5%, 4.9% → 3.6%). Apart from Qwen Flash's late new screens (above), this is the only measure that improves, and it is small.
- **Predictions** (judge, 460 turns sampled evenly over each run's quarters): turns whose prediction did not
  come true, first quarter against last: the 27B Qwen 16 → 13 of 20, Ornith on Phantasy Star II 14 → 17,
  Ornith pure 14 → 11. No trend. (Qwen Flash and Haiku mostly left `expect` empty, so they are not compared.)
- **Notebook:** see section 2.4. It does not converge in any run.
- **Milestones:** 4 for Qwen by turn 578 and none in its last 437 turns; 1 in 6,134 turns; 0 in 3,737; 0 in
  141. The Phantasy Star II run has no position data; its new-screen share fell from 8.5% to 3.7%.

## 2. Where does the loop break?

The loop has six steps: see the screen, recall the notebook, act, predict, check the prediction, and update
the notebook (vote, edit, forget) so the next turn does better. Counts from the judge (460 turns; per-group
numbers in `results/judge_scores.json`), the notebook lifecycle (`metrics.py`, `entry_outcomes.py`) and the
name-screen trace (`name_trace.py`).

### 2.1 Failure counts by step

| Step | What was counted | Count | Source |
|---|---|---|---|
| See | misread the screen in the detail the plan depends on | 37% of name-screen turns misread, 46 of 79 self-position claims wrong | `2026-11-input-effects.md` (simulator truth) |
| Recall | a notebook entry bears directly on what the bot is doing | **424 / 460 present** | judge |
| Act on the note | of those 424: followed / ignored / went against it | 231 / 156 / 37 | judge |
| Note quality | the entry relied on is false (of entries the judge could verify) | 65 / 173 (38%) | judge |
| Record | this turn's new or edited entries contain something false (of verifiable) | 94 / 121 (78%) | judge |
| Predict | `expect` missing | 146 / 460 (32%); Qwen Flash 817 of 915 records (89%), Haiku about 95% of its turns | judge, `extract.py` |
| Check | the next screen matched the prediction | 11 yes, 39 partly, 241 no, 23 unclear of 314 with an `expect` | judge |
| Check | the thought or votes take the previous prediction into account | **51 / 457 (11%)** | judge |
| Update | votes vs measured outcome of relying on the entry (Spearman) | −0.16 (25 entries), 0.00 (137), −0.04 (44) | `entry_outcomes.py` |
| Give up a bad plan | repeats a plan that failed at least twice in its visible recent turns | **346 / 460 (75%)** | judge |

Every model fails the same two steps. Few turns check the last prediction (turns that do: Qwen Flash 12 of
137, the 27B Qwen 6 of 80, Haiku 5 of 80, Ornith 19 and 9 of 80) and most repeat a failed plan (Qwen Flash 117
of 140, then 66, 60, 57 and 46 of 80). Haiku, a remote frontier model, fails them at rates like the local
models'.

How far to trust the judge: on three cases checked by eye its "prediction did not come true" was right each
time (the bedroom still on screen after "leave the room"; an identical screen after "a dialogue will open"; no
dialogue box after "pressing A should open dialogue"). Its *perception* label is not trustworthy on fine
detail: on the 9 sampled name-screen turns where the thought states both name and cursor, it called the 4
correct reads partly right or wrong and 4 of the 5 misreads correct or partly right (judge labels joined to the
`input_effects.py episode` truth; command at the end). Perception numbers therefore come
from `2026-11-input-effects.md`, not from the judge. "Repeats a failed plan" is the judge's reading of the
six recent turns in the prompt.

### 2.2 Episode: the name screen (Qwen Flash, 109 player-name turns, 52 rival-name turns)

`name_trace.py` over the input-effects episode table (true name and cursor decoded from every frame).

- **Seen:** 37% of turns misread the screen (input-effects doc).
- **Written down:** one entry, p5, was rewritten **123 times**, nearly every turn, as a snapshot of the screen
  ("Name field shows 'qjwr____'. Cursor is on 5th slot."). Its name claim was true of the screen the bot had
  just seen in 62 of 97 versions, and true of the screen it was then shown in **3 of 97**: by the time the
  note is read, the presses have changed the screen.
- **Read and used:** the thought repeated the note's wrong name in 12 turns and its wrong cursor in 13.
- **Rules written:** 49 versions of p5 carry "UP goes to row1, DOWN goes to row3", true only from the second
  row and stated without that condition. On the nickname screen (rec 359, entry p6) the model wrote how to reach each
  letter of "pimlo" from the first key; 1 of the 5 routes is right (p), and the other four have the wrong
  column or a needless UP.
- **Corrected:** never by vote. There were **0 vote operations in all 224 name-entry turns** (player, rival and
  nickname screens), and 1 lesson in
  the whole episode (about the title screen). The wrong rule was never tested.

### 2.3 Episode: Haiku 5.5 on the stairs (2026-11-11, 20:58–22:11, 1,373 turns)

Position from `progress.jsonl` (one sample a minute): 979 of 1,373 turns at position (7, 1), the staircase
tile, on floor 1 or floor 2; at least 41 floor changes between consecutive one-minute samples (a lower bound). The operator had
written, at 19:17, "The rug exit is on floor one, which you can get to using the stairs in the top, right hand
corner of the room". The prompt shows the latest operator message as "keep following it until they say
otherwise", and all 1,373 Haiku prompts carried this one, including those on floor one. A sampled prompt
(record 3100) also said the screen had been seen 193 times, 0 new screens in 50 turns, and stuck 34 times
under a goal held 281 turns. Haiku left `expect` empty in about 95% of its turns. The loop needed none of the missing
evidence; it needed something that acts on evidence already there.

### 2.4 The notebook does not converge

Whole-run lifecycle of every entry id (`metrics.py`, `results/metrics.md`):

| Run | Entries | Voted out | Forgotten | Dropped for space | Still there at the end | New entries on the topic of an entry voted out earlier |
|---|---|---|---|---|---|---|
| 2026-11-11 Pokémon | 112 | 95 | 5 | 0 | 12 | 76 |
| Phantasy Star II | 288 | 269 | 3 | 9 | 7 | 144 |
| Ornith pure | 76 | 50 | 0 | 16 | 10 | 19 |
| Qwen Flash 1,015 turns | 17 | 0 | 0 | 0 | 17 | 0 |

Two failure shapes: the local models and Haiku vote entries out and write the same idea back (in the 2026-11-11
run, 76 of the 112 entries ever written re-add a voted-out topic); Qwen Flash cast 1 vote in its first 824
turns (62 in its last 90) and keeps 17 entries, 14 of them places, most of them descriptions of
the screen it was on.

What followed the turns that relied on an entry (`entry_outcomes.py`): relying on an entry led to a new screen
in 3.4%, 3.7% and 9.8% of uses (2026-11-11 Pokémon, Phantasy Star II, Ornith pure) and 29.5% for Qwen Flash.
"Barren" entries, relied on in 10 or more turns with no new screen, number 12, 52 and 9. Example: l46 in the
2026-11-11 run, relied on in 13 turns, all of them leading to a screen already seen, reached 20 votes. Median
share of uses that led to a new screen, entries later voted out against entries that survived: 0% against 0%
(2026-11-11 run), 0% against 4% (Phantasy Star II, only 2 survivors), 7% against 11% (Ornith pure). The
votes carry almost no signal about outcome.

### 2.5 What the existing review turn does

The `reflect` switch (a review turn every 50 turns, no presses) was on for 44 review turns in the 2026-11-11
run. 43 set a goal and 29 of those a goal on a new topic, but the share of new screens over the next 20 turns
(4.3%) equals that after 44 random turns (4.4%). Changing the goal is not the missing step.

## 3. What other LLM game agents do

Full notes with sources in `results/survey.md` (most papers were read at the abstract only; numbers are quoted
from the source).

| System | How it improves itself | Needs a reward from the environment | Needs resets | Game-specific tools | Reported gain |
|---|---|---|---|---|---|
| Reflexion (Shinn et al. 2023, arXiv 2303.11366) | writes a verbal lesson after a failed trial, reads it on the next trial | yes | yes | no | HumanEval pass@1 91% vs 80% |
| Voyager (Wang et al. 2023, arXiv 2305.16291) | library of code skills, kept only after self-verification | yes | no | yes (Minecraft API) | 3.3x unique items, 15.3x faster tech milestones |
| ExpeL (Zhao et al. 2023, arXiv 2308.10144) | compares successful and failed trajectories into insights | yes | yes | no | not on the abstract |
| CLIN (Majumder et al. 2023, arXiv 2310.10134) | memory of causal abstractions ("X is necessary for Y") updated after each trial | yes | yes | no | +23 points over Reflexion (ScienceWorld) |
| AutoManual (Chen et al. 2024, arXiv 2405.16247) | a builder revises a rule set from interaction | yes | yes | no | ALFWorld 97.4% (GPT-4-turbo) |
| Claude Plays Pokémon (Anthropic 2025; secondary write-up) | model-written knowledge base, history summarised, navigator tool | no | no | yes | no metric; misread screens and confident wrong beliefs reported |
| Gemini Plays Pokémon (J. Zhang 2025) | notepad, critic instance, pathfinder, minimap | no | no | yes | finished several games, with human harness refinement |
| Continual Harness (Karten, Zhang et al. 2026, arXiv 2605.09998) | the same model refines its prompt, sub-agents, skills and memory every few steps, triggered by failure signatures such as navigation loops | no (milestones measured) | no | yes (text map, self-written pathfinders) | Emerald 100% of milestones vs 98% for a minimal harness, at lower cost; the weakest model (Flash-Lite) stays at or below 33% |
| VideoGameBench (Zhang et al. 2025, arXiv 2505.18134) | benchmark, no self-improvement | — | — | no | best models complete 0.48% |

What carries over: every method with a measured gain gets its success signal from outside the model (a test
suite, a task-success flag, a game milestone) or resets and retries. The one exception in the table is
Voyager, whose skills are kept after a second model, acting as critic, judges success. Continual Harness is the closest to pimlo (one long run, no resets), and its weakest model
did not improve under self-editing; its authors also report that most memory entries the agent wrote went
unused. Claude Plays Pokémon reports the same symptoms seen here: misread screens, confident wrong beliefs,
long loops.

Fit with the owner's rules: pimlo has no reward and no resets, and must not get game tools. What it does have
is a set of outcomes the harness measures itself without knowing the game: new screen, seen screen, changed,
unchanged, stuck trips, memory bytes changed. Those can play the part of the outside success signal.
Voyager-style verified skills fit routines, but `2026-11-framework-authoring.md` found the models cannot yet
write a working closed-loop tool. Reflexion-style review turns already exist (`reflect`) and did not change
outcomes (section 2.5).

## 4. Design directions

Each needs the owner's approval: none is in the allowed generic aids. None names a game, gives advice, issues
an input, rewinds, or writes RAM.

### Direction 1 (recommended): the harness does the credit assignment

**Change.** Each turn's reply names the entries its plan relies on, in a required field `uses` (a list of ids,
may be empty). The harness records the measured outcome of that turn (new / seen / changed / unchanged) against
each named entry, and adjusts the entry's standing itself: an entry relied on in N turns without a new screen
loses standing; an entry relied on just before a new screen gains it. The existing eviction then keeps entries
by measured usefulness instead of by the model's votes. Model votes can stay as a second, weaker input, or be
dropped. Optionally the render shows the tally ("relied on 13 turns: 0 new screens").

**Why the evidence says it helps.** Votes barely track outcomes (Spearman −0.16, 0.00, −0.04 over 25, 137 and
44 entries; +0.63 for Qwen Flash, but over only 7 entries); barren entries reach 20 votes; 25–68% of new entries
re-add a voted-out topic; Qwen Flash cast 1 vote in its first 824 turns. Replay A showed that telling the model
the tally helps only partly (2 → 5 of 24 for Gemma, 3 → 7 of 23 for Haiku, short of the pass bar), and replay C
showed Gemma's judgment of its own success disagrees with the judge about one time in three. So the tally has to act on the notebook
mechanically, the way eviction and vote halving already do, rather than go through the model.

**Owner rules.** Changes notebook mechanics and adds a reply field: needs approval. It is memory management,
like eviction and halving, not advice. The outcome measure is generic. Limits: "new screen" undervalues
entries about menus and dialogue, where progress keeps the same screen; a menu-heavy game would need "changed"
to count for something, chosen by measurement, not by game.

**Cheapest offline test (free, no model calls).** Simulate the policy on the four recorded runs from
`out/<run>.turns.jsonl`, with use detected by id or a shared four-word sequence (as in `entry_outcomes.py`)
standing in for `uses`. Pass bar: (a) the share of prompt-notebook entries that are barren at each turn falls
by at least half against what the runs actually showed, and (b) at least 90% of entries that were relied on
just before a new screen are still present 50 turns later. A second step, a replay with a `uses` field, checks
that the models fill it (pass: at least 90% of replies name an id that exists).

**Cost per turn.** Model: about 10 output tokens for `uses`. Harness: one counter update per named entry.
Optional render: about 15 prompt tokens per entry.

### Direction 2: a separate slot for "what the screen shows now"

**Change.** A required one-line reply field `now` (what the model reads on this screen), shown on the next
turn as "your read of the previous screen, before your presses", and then discarded. Notebook entries keep
lasting facts; an add or edit that describes the current screen state is not where state goes.

**Why.** On the name screen one entry was rewritten 123 times as a screen snapshot, true of the shown screen
in 3 of 97 versions, and repeated in the thought in 25 turns (name 12, cursor 13); Qwen Flash's notebook is 14 places of 17, mostly
screen descriptions; 78% of verifiable new or edited entries contain something false (judge). State in the
notebook crowds out rules and goes stale between writing and reading.

**Owner rules.** Interface change (a reply field and a prompt line): needs approval. No game knowledge.

**Cheapest offline test.** Replay the 8 name-screen prompts from the input-effects replay with p5's state
sentences moved into the labelled `now` slot, on Gemma (free) and Haiku (cents), scored with the existing
simulator (`input_effects_score.py`). Pass bar: misreads that copy the stale note fall by at least half, and
correct name reads do not fall (7 of 8 today).

**Cost per turn.** About 30 output and 30 prompt tokens.

### Direction 3: predictions the harness can score

**Change.** Next to the free-text `expect`, a required enum `expect_outcome`: unchanged, same screen changed,
a screen seen before, or a new screen. The harness scores it against the measured outcome every turn, shows the
running score ("your last 20 predictions: 3 came true"), and can feed scored predictions into direction 1.

**Why.** Free-text predictions came true in 11 of 314 judged turns and were checked by the model in 11% of
turns; the model's own check is unreliable (replay C: 67% agreement, 28% of failures called a success). A
prediction in the harness's own terms can be checked without the model's eyes. Evidence that showing a score
changes behaviour is missing: replay A suggests information alone moves these models little, which is why this
is third.

**Owner rules.** A reply field and a feedback line: needs approval. No advice.

**Cheapest offline test.** Replay 40 recorded prompts with the enum added, on Gemma and Haiku, and score the
predicted category against the recorded outcome. Pass bar: the field is filled in at least 95% of replies, and
accuracy beats always guessing the commonest outcome by at least 15 points (showing the model predicts rather
than guesses).

**Cost per turn.** About 8 output tokens and 15 prompt tokens.

### Rejected

- **More review turns, or review turns on stuck:** reviews already change the goal 67% of the time without
  changing outcomes (section 2.5).
- **More loop evidence in the prompt:** the Haiku loop had all of it.
- **Asking the model to grade its own previous prediction and voting from that:** replay C.

## 5. The two replays

Both use recorded prompts rebuilt with the product's own request code (`replay.py`; the image goes through
`screen.grid_png` as live turns do). One sample per case, so counts show direction, not size. Pass bars were
fixed before the calls.

**A. Entries annotated with their measured outcomes.** 24 turns (12 from the 2026-11-11 Pokémon run, 12 from
Phantasy Star II) where the thought relied on an entry that had already been relied on 10 or more times with
no new screen. Variant: every entry relied on at least 3 times gets " — measured: relied on in N earlier turns;
after them: new screen A, a screen seen before B, same screen changed C, no change D.", and the brief gets one
sentence explaining it. Pass bar: the model votes down, edits or forgets the barren entry in at least 40% of
replies and at least 25 points more than the unchanged prompt, and relies on it at least 20 points less.

| Model | Variant | Acted on the barren entry | Still relied on it | Same press set as recorded |
|---|---|---|---|---|
| Gemma 4 26B (local) | unchanged | 2 / 24 | 8 / 24 | 7 / 24 |
| Gemma 4 26B (local) | measured | 5 / 24 | 5 / 24 | 7 / 24 |
| Haiku 5.5 | unchanged | 3 / 23 | 6 / 23 | 3 / 23 |
| Haiku 5.5 | measured | 7 / 23 | 8 / 23 | 3 / 23 |

**Fail.** Both move in the right direction on "acted on", neither reaches the bar, and Haiku relied on the
entry more, not less. (One Haiku case failed in both variants; 23 scored per variant.)

**C. Can the model tell whether its prediction came true?** 90 judged turns that had an `expect` (30 each from
three runs). Gemma got the `expect` text and the screen after the presses and answered yes, partly or no.
Pass bar: at least 75% agreement with the judge on came-true (yes or partly) against did-not, and at most
20% of the judge's "no" answered "yes".

| Judge \ Gemma | yes | partly | no |
|---|---|---|---|
| yes (7) | 5 | 0 | 2 |
| partly (11) | 5 | 0 | 6 |
| no (72) | 20 | 2 | 50 |

**Fail.** Agreement 60 of 90 (67%); 20 of 72 failures (28%) answered "yes".

## Measured, inferred, not checked

- **Measured:** every count and share above, from the archives, event logs and progress files; the replay
  results.
- **Judged by a model:** the section 2.1 rows marked "judge" (Haiku 5.5, one answer per turn). Its
  prediction labels matched my check on three cases; its perception labels did not match simulator truth and
  are not used.
- **Inferred:** that Qwen Flash's progress came from prior knowledge of the game (from its notebook text naming
  real places and rules the screens had not shown, and from its notebook never being voted on); that the
  pinned operator message drove the Haiku loop (the timing and the prompts fit; no counterfactual run); the
  ranking of the three directions.
- **Not checked:** the offline tests of directions 1–3 were specified, not run; replays are one sample each;
  thinking-on turns were not separated from thinking-off turns within the Qwen run.

## Found along the way (not acted on)

- The operator's latest message is shown as "keep following it until they say otherwise" with no end. In the
  2026-11-11 run the stairs message sent at 19:17 stayed pinned from then until the run ended the next day
  (it was in all 1,373 Haiku prompts) while the bot looped on those stairs.
  Worth an owner decision on whether a delivered instruction should stay pinned.
- `input_effects.py episode` labels the nickname screen (records 338–400 of the Qwen Flash run) as "rival".
  The counts above use records 126–177 for the rival.

## Commands

`$SCR` is any scratch folder. Copies, read-only (repeat for each run id in the Data table):

    rsync -a --exclude frame.bin --exclude audio.bin --exclude '*.state' --exclude journey --exclude stream.jpg \
        apple:.local/share/pimlo/runs/$RUN/ $SCR/runs/$RUN/
    rsync -a apple:/Volumes/Data/pimlo/history/$RUN/ $SCR/hist/$RUN/

Per-turn tables, learning curves, notebook lifecycle, entry outcomes and review turns:

    for RUN in ...; do uv run python docs/measurements/2026-11-learning-loop/extract.py --hist $SCR/hist/$RUN --out $SCR/out/$RUN.turns.jsonl; done
    uv run python docs/measurements/2026-11-learning-loop/metrics.py --scr $SCR --out-json $SCR/out/metrics.json --out-md $SCR/out/metrics.md
    uv run python docs/measurements/2026-11-learning-loop/entry_outcomes.py --scr $SCR --out-json $SCR/out/entry_outcomes.json --out-md $SCR/out/entry_outcomes.md

Name-screen trace:

    uv run python docs/measurements/input_effects.py episode --hist $SCR/hist/qwen3-8-flash-next-20261112-120814 --out $SCR/out/episode.jsonl
    uv run python docs/measurements/2026-11-learning-loop/name_trace.py --hist $SCR/hist/qwen3-8-flash-next-20261112-120814 \
        --episode $SCR/out/episode.jsonl --out-json $SCR/out/name_trace.json --out-md $SCR/out/name_trace.md

Judge (cases built on hyperion; sent from a temp folder on apple with the product's venv, which reads the
OpenRouter key through `pimlo.config.secret`; the temp folder was deleted afterwards):

    uv run python docs/measurements/2026-11-learning-loop/judge_build.py --hist-root $SCR/hist --seed 1 --out $SCR/out/judge_cases.jsonl
    ~/code/pimlo/.venv/bin/python judge_call.py --cases judge_cases.jsonl --log judge_replies.jsonl --budget-usd 0.80 --gap 0.5 --max-calls 500
    uv run python docs/measurements/2026-11-learning-loop/judge_score.py --cases $SCR/out/judge_cases.jsonl --log $SCR/out/judge_replies.jsonl --out $SCR/out/judge_scores.json

Judge perception against name-screen truth (the 9 cases in section 2.1):

    python3 -c "import json;R={j['id']:j['reply'] for j in map(json.loads,open('$SCR/out/judge_replies.jsonl')) if j['ok']};C={c['id']:c for c in map(json.loads,open('$SCR/out/judge_cases.jsonl'))};E={e['rec']:e for e in map(json.loads,open('$SCR/out/episode.jsonl'))};[print(k,E[C[k]['i']]['claimed_name'],E[C[k]['i']]['true']['name'],E[C[k]['i']]['claimed_cursor'],E[C[k]['i']]['true']['cursor_char'],v['perception']) for k,v in R.items() if C[k]['run']=='qwen3-8-flash-next-20261112-120814' and C[k]['i'] in E and E[C[k]['i']]['claimed_name'] is not None and E[C[k]['i']]['claimed_cursor'] is not None]"

Replays (Gemma from hyperion against aspen's already-loaded instance; the script refuses to run unless the
model is loaded and never loads or unloads; Haiku from a temp folder on apple):

    uv run python docs/measurements/2026-11-learning-loop/replay.py build-a --scr $SCR --out $SCR/out/replay_a_cases.jsonl
    uv run python docs/measurements/2026-11-learning-loop/replay.py call --cases $SCR/out/replay_a_cases.jsonl --log $SCR/out/replay_a_gemma.jsonl --model google/gemma-4-26b-a4b-qat --gap 2
    ~/code/pimlo/.venv/bin/python replay.py call --cases replay_a_cases.jsonl --log replay_a_haiku.jsonl --model anthropic/claude-haiku-5.5 --budget-usd 0.30 --gap 1
    uv run python docs/measurements/2026-11-learning-loop/replay.py build-c --scr $SCR --replies $SCR/out/judge_replies.jsonl --out $SCR/out/replay_c_cases.jsonl
    uv run python docs/measurements/2026-11-learning-loop/replay.py call --cases $SCR/out/replay_c_cases.jsonl --log $SCR/out/replay_c_gemma.jsonl --model google/gemma-4-26b-a4b-qat --gap 1
    uv run python docs/measurements/2026-11-learning-loop/replay.py score --cases $SCR/out/replay_a_cases.jsonl --log $SCR/out/replay_a_gemma.jsonl --out $SCR/out/replay_a_gemma_score.json

The judge replies, replay logs, scores, metric tables, name trace and survey are in
`docs/measurements/2026-11-learning-loop/results/`.
