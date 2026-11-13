# Framework mode: the bot builds its own tools to play with

Status: **not built**: the owner's final gate failed (2026-11-12, section 9) · design record · switch `framework_mode` (never added)

## Why, in one paragraph

The friend who lends pimlo his model server proposed (owner, 2026-11-12) that pimlo should not play the game
directly but **build a framework to play it**: one model builds tools, one model plays through them, and a
coordinating model watches both, keeps a rule-book of how the game works, and tells the builder what to fix.
In his follow-up he asked that the framework be **Python with a simple I/O channel**: the script sees the
screen at 30 frames a second, presses buttons, and can use power and reset. The evidence for trying it is
`docs/measurements/2026-11-input-effects.md` (on branch `bobbyrc/input-effects`, not yet on main): the single agent loses most name-screen turns to counting
(37 % miscounted cursor moves) and reading (37 % misread cursor), and sends a median of 7 blind presses after
its first mistake, because it sees the screen once a turn. A tool that runs inside the emulator can look after
every press and stop when something is true. This spec says what the framework is, who does what, how it keeps
every owner rule, what it costs, how we measure it and how we build it, and lists the decisions only the owner
can make (section 9).

Terms used below:

- **Player**: today's slow brain (the model that sees the screen each turn and replies with presses).
- **Tool**: something a model wrote that the player can call in place of presses; the harness runs it.
- **Harness**: pimlo's own code (bot loop, game loop, prompts). It never chooses a button.
- **Rule-book**: the shared notebook (today's `Notebook`: beliefs, lessons, places, goal), which the
  coordinator curates in this mode.
- **Settle**: pimlo already waits `Platform.repeat_settle` (0.26 s) of idle frames after a repeated press
  before it compares screens; tools use the same wait.
- **Slot**: one concurrent request a model server serves. bt0 has 4 for its model (the friend's figure); aspen's LM Studio has 4
  that share one 16,384-token context, so in practice two medium requests fit at once.

## 1. What "the framework" is

Three options. All three share the same perception: what a tool can look at is the screen (frames), whether
the screen changed, and memory bytes (read-only). They differ in who interprets the tool and how much it can
express.

### (a) Declarative tools the harness interprets

A tool is JSON: a name, one-sentence purpose, up to 3 whole-number parameters, and up to 12 steps. Steps:

| Step | What it does |
|---|---|
| `press` | press buttons `times` times (1–16, or from a parameter) |
| `until` | press, settle, test a condition; repeat until it holds, at most `max` (1–32) presses, else stop |
| `check` | stop the tool unless a condition holds now |
| `tool` | run another tool (depth 2), with arguments |

Conditions: a named memory byte compared with a number or a parameter (`==, !=, <, >, <=, >=`); the screen
changed / stayed the same over the latest press; and two recognisers, both model-named and both measured by
existing generic code: `screen_is: <name>` (the screen's 64-bit fingerprint, `screens.py`, matches a screen
the builder named from an image it was shown) and `region_is: <name>` (a grid-aligned rectangle of pixels the
builder cut from an image it was shown, matched exactly or within a small pixel tolerance at the same place;
`region_at` finds where on the grid it appears). A tool runs at most 64 presses. The interpreter is pure code
(a step machine: given the tool, arguments and the settled observation, return the next press or "stop: why"),
so it is fully testable without an emulator, and it runs in the game thread the way repeat presses do today.

- **What a weak local model can author.** JSON under a constrained grammar, so every reply parses unless it is cut off at the reply cap (1 of 7 in the experiment, a reply that planned at length inside `thought`). The schema
  needs no `anyOf` (the bt0 engine allows at most 8), so it works on every engine we have. The hard part is
  not syntax but finding a byte or region that tracks what it wants (see the experiment, section 8).
- **Errors back to the builder.** Two kinds, both plain sentences: refusals at definition ("step 2: button Z
  is not a button; buttons are …", "byte `cur` is not named") and run results ("step 0: until never held
  after 16 presses; cur went 3, 4, 5 … 2"), with the screen where it stopped. Every run result also lists,
  **for each press, the few memory bytes that changed** (a new rule: after `memory.NoiseFilter` drops the
  bytes that change all the time, at most 8 per press, smallest change first), because the experiment showed the builder cannot find the byte that tracks
  something from per-turn diffs that mix 12 presses. This is the existing memory-diff aid measured per press
  over a run a model started; it is computed for every run without being asked for, so it is a new aid and
  needs the owner's approval with the rest of this mode.
- **How the player uses it.** One more press form, next to today's `{"routine": "name"}`:
  `{"tool": "right_until", "args": [{"param": "target", "value": 8}]}`. The next turn shows one result line.

### (b) Model-written Python with a simple I/O channel (the friend's preference)

A tool is a Python file the builder writes, with `def run(pad, **args)`. Worked design:

**Where it runs.** On apple, in a child process of the bot ("script host"), one at a time, started only when
the player's reply calls the tool. Command: `sandbox-exec -p <profile> <python> -I -S -B host.py`, with
`resource` limits set before `exec`. `host.py` and the `pad` module are ours; the tool's file is the model's.

**I/O contract: one pair of pipes, length-prefixed binary messages.** The child's stdin/stdout carry
`<4-byte length><JSON header>[raw bytes]`. Reasons: a pipe is the only channel the sandbox needs (no socket,
no file access to the frame bus), the parent sees and validates every request, and request/response gives
natural back-pressure. Frames are 69 KB (160×144 RGB) to 215 KB (320×224), so even 60 requests a second is
under 13 MB/s, which a pipe handles easily.

| Call | Meaning |
|---|---|
| `pad.frame()` → `(frame_no, width, height, rgb_bytes)` | the **newest** frame, never a queue: a slow script skips frames instead of falling behind, and `frame_no` says how many it skipped |
| `pad.wait_frames(n)` → `frame_no` | block until `n` more frames have run (`n=2` at 60 fps paces the script at 30 fps) |
| `pad.read(address, length=1)` → `bytes` | memory, from the readable regions only (`Platform.regions`); read-only by construction: there is no write call |
| `pad.press(buttons, hold=tap, wait=0)` → `frame_no` | queue one press through the normal game loop; returns when its frames have run |
| `pad.hold(buttons)` / `pad.release()` | keep buttons down across frames for real-time control; released automatically when the script ends or stops |
| `pad.log(text)` | one line for the builder (kept, capped at 2 KB per run) |
| `pad.buttons`, `pad.fps`, `pad.size` | console facts from the Platform |
| `pad.reset()` / `pad.power()` | **only if the owner approves one of the options in section 9 D3**; otherwise not present |

Every press goes through `Press.validate` and `GameLoop.submit(..., source="tool:<name>")`, exactly like a
model press, so hold and wait limits and the press log apply unchanged.

**What the script may import.** A whitelist enforced by the host's `__import__`: `math`, `itertools`,
`collections`, `functools`, `statistics`, `heapq`, `bisect`, `re`, `struct`, `array`, `dataclasses`, `enum`,
`json`, `random`, `time` (for `monotonic`), and `numpy` (estimate, not measured: template matching at 30 fps is likely too slow in pure
Python on a 320×224 screen). No `os`, `sys`, `subprocess`, `socket`, `importlib`, `ctypes`, `pickle`, `open`
outside the scratch directory. Builtins are the full set minus `eval`, `exec`, `compile`, `input`,
`breakpoint`, `globals`, `vars` and dunder attribute access through `getattr`: a short allow-list broke a
real tool in the experiment (it left out `chr`). The OS sandbox below is the real boundary; the whitelist gives the model a
clear error instead of a permission failure.

**Containment on apple.**

| Limit | How |
|---|---|
| no network | sandbox profile `(deny network*)` |
| no filesystem outside a per-run scratch dir | profile denies all reads except the Python install, numpy and the tool's own folder, and all writes except `runs/<id>/framework/scratch/` (home, `~/.config/pimlo/secrets.env`, other runs are unreadable) |
| scratch size | `RLIMIT_FSIZE` 8 MB per file; the host refuses a run while scratch exceeds 32 MB |
| no child processes | profile `(deny process-fork)` and `(deny process-exec)` after start |
| CPU | `RLIMIT_CPU` 20 s per run (the kernel sends SIGXCPU) |
| memory | macOS does not enforce `RLIMIT_AS`, so the parent samples the child's RSS every 0.5 s and kills it over 512 MB (a soft limit: a burst inside one 0.5 s window can overshoot) |
| wall time and presses | 60 s and 600 presses per run by default (both run data in the tool call's reply, capped); the parent kills the child at the limit |
| threads | the pipe relay runs on its own thread in the bot process, never in the game thread; presses reach the game only through the `GameLoop.submit` queue, so a stuck script cannot stall a frame |
| output | log lines capped at 2 KB per run; a message over 4 MB closes the pipe |

`sandbox-exec` is deprecated by Apple but works on hyperion today (the experiment's selftest blocked a network
connect and a file write, section 8); it must be re-verified on apple's macOS 27.2 before the build. If Apple
removes it, the fallback is a Podman container per script host (no network, read-only image, one bind-mounted
scratch dir); slower to start (about 1 s) but the same pipe contract. On overrun the parent kills the
process group, releases held buttons, clears the tool's queued presses and records why.

**Crash or hang back to the builder.** Each run ends with a result record: `done`, `error` (exception type,
message and the traceback lines inside the tool file only), `killed: cpu`, `killed: memory`, `killed: wall
time`, `killed: presses`, `killed: restart`, or `protocol` (a malformed message), plus the script's log lines,
its presses (count per button and the first 50 in order), frames run, and the screen when it stopped. The
builder sees the last 3 results of every tool it is working on; the player sees one line ("right_until ran 6
presses, stopped: error ValueError at line 12").

**Crash = restart + resume.** Tool files and the library index are written atomically in
`runs/<id>/framework/` and saved with every snapshot, like the notebook. A script running when pimlo dies is
not resumed: on resume its run is recorded as `killed: restart`, and the player's first turn says so. The
scratch dir survives a restart (it is the script's own memory, for example saved templates) and starts empty
in a new run.

**Logging every input.** Presses keep their source (`tool:<name>`) in the game loop's press log, which the
archive and the stuck flag already read. Events: `tool_run_start`, then `tool_progress` at most once a second
(presses so far, the last 8 labels), then `tool_run` at the end (section 4). The overlay's key strip shows tool
presses live from `tool_progress`, the admin lists every press of every run from
`runs/<id>/framework/tool_runs.jsonl`, and a held button shows as held.

**What a script can do with 30 frames a second, without a model.** Compare pixels (did the picture change,
where); match templates it saved earlier in scratch (find a cursor or a figure, tell two screens apart); wait
for a value in memory; time a press to a frame (real-time games); track a moving region frame to frame. **It
must hand back to the player** when nothing it knows matches (a new screen, no template found), when a check
fails, when its budget runs out, and whenever reading or judging the picture is needed (a weak model cannot
write a text reader without templates of every glyph). No model sees 30 frames a second: the player still
sees one screenshot a turn, and the builder sees a few stills from the run's result.

- **What a weak local model can author.** Python is in every model's training data, so syntax is easy, but
  code is long: in the experiment a tool took about 1,000 reply tokens against 220–360 for a JSON tool, so 3
  of 4 Python replies were cut off at the 1,024-token cap; the complete ones took 950–1,090 tokens, so Python needs a cap of 2,048 for margin (section 8). Debugging is harder too: a
  traceback names a line, not the wrong idea, and freedom means many more ways to be wrong (off-by-one
  loops, wrong address arithmetic, scripts that run their whole budget doing nothing useful). Code also
  hides what the bot believes: a viewer can read a 4-step JSON tool on stream; a 40-line script, not.
- **How the player uses it.** Same press form as (a): `{"tool": "name", "args": [...]}`.

### (c) Hybrid

Declarative tools (a) as the framework, plus Python scripts (b) as a second tier the builder may use when a
tool needs what steps cannot express (template search over frames, frame-timed control). One library, one
call form, one result format; the builder brief documents both; each tool records its kind. The owner can
switch the Python tier off separately (decision D1).

### Comparison

| | (a) declarative | (b) Python | (c) hybrid |
|---|---|---|---|
| Expressiveness | bounded: loops only as `until`, perception only bytes, screen fingerprint, fixed regions | anything over frames and memory | both |
| Weak-model authoring (experiment, section 8) | 5 of 7 replies valid; refusals name the field; the only closed-loop attempt | 4 of 7 valid (1 of 4 at the 1,024-token cap, 3 of 3 at 2,048); macros, one crash | weak models mostly stay in (a) |
| Safety on apple | no model code runs | needs the sandbox, deprecated `sandbox-exec` | sandbox needed for the tier only |
| Owner decisions it needs | approval as a new aid (rule 6) | reverses "text routines only, no code written by the bot" (design spec, What the bot may know) and the free-running script question (D2) | both, but (b)'s can be deferred |
| Readable on stream | yes | poorly | mostly |
| Build cost | interpreter ≈ 300 lines + tests | host, pad, sandbox, kill paths ≈ 600 lines + macOS checks | (a) first, then (b) |

**Recommendation: (c), built as (a) first, with (b) as a later phase the owner switches on.** (a) delivers
the thing the evidence says is missing (look after every press, stop when something is true) with no new
attack surface, inside rules the owner has already approved in spirit (text routines, repeat presses that stop
on "unchanged"). (b) is the friend's stated preference and the only way to do frame-level work, but it needs
two owner decisions and a sandbox we must re-verify on apple; building it second costs nothing, because the
library, call form, result records, events and UI are shared. If the owner prefers (b) from the start, the
phases in section 7 reorder without redesign. Section 8's experiment is the evidence on authoring: neither
form produced a working tool on the first try, and the Python form failed more often for reasons that were
not about the game (reply length, a missing builtin). **Whichever option is chosen, build no further than
phase 1 until phase 0b shows that a builder can fix a tool from its run result** (section 7).

**After phase 0b (same day): build nothing yet.** On qwen3.8-flash-next the builder improved once in 12
rounds, by reading the screen better, never by using what its tools measured. That is the same help a second
look by the single agent with thinking on gives (3 of 8 in the input-effects replay), at the cost of two more
roles. Next, the cheapest test of whether the design or the model is the limit: rerun phase 0b's 12 requests
with a stronger builder (a remote model under the daily cap, a few cents). If a strong builder writes tools
that watch the cursor bytes from the per-press feedback, the design holds and the question is which model can
fill the role; if it does not, the tool feedback is not usable and the design must change. The preference for
declarative tools over Python stands: in 0b the Python chain made no progress and two Python macros
committed a wrong name.

**After the stronger-builder gate (same day): shelve framework mode.** Haiku 5.5 on the same 12-request
gate wrote 0 tools that type a correct letter and 0 that look (it never named a byte, and twice turned down
`until`), for $0.008. Two builders of different kinds read the feedback and still answer with blind counts, so
the weak point is the design's core assumption, not the model: builders do not turn measured evidence into
tools that look. Keep this spec as the design record. Reopen it only if a builder with reasoning on passes the
same gate, which is a test of under $0.50 (`2026-11-framework-authoring.md`).

## 2. The agents

Three roles, at most three concurrent requests (the friend's limit is the parent plus 3 sub-agents, 4
slots; we use parent + 2 and leave a slot for the operator or a retry).

| | Player | Builder | Coordinator |
|---|---|---|---|
| Is | today's slow-brain turn, extended | new | new ("parent") |
| Sees | screen, its recent turns, the rule-book, the tool list (name, purpose, parameters, last 3 results as one line each), the coordinator's note to it, operator messages are no longer routed here | the full library (definitions or code), the last 3 run results per tool with the stop screen, open requests from the coordinator, the rule-book, named bytes, refused-op feedback, the player's latest screen | the rule-book (full), the last 20 player turns condensed to one line each (thought, presses or tool call, expect, screen changed/new), the tool list with use counts and success rate, builder status notes, stuck facts, operator messages |
| May | press, call tools, notebook ops as today (add, vote, goal, …), `reply` moves to the coordinator (if the owner chooses that in D4) | define / edit / delete tools, name bytes, name screens and regions from images it was shown, a status note to the coordinator | rule-book ops (add, edit, merge, forget, vote), set the goal, a note to the player (≤ 300 characters, shown every player turn until replaced), up to 3 open requests to the builder, `reply` to the operator |
| Presses buttons | **yes, the only role** (directly or by calling a tool) | never | never |
| Runs | every turn, as today | when it has work: an open request or a tool result it has not seen, at most once per 5 player turns | every 10 player turns, and at once on: a tool stopped with an error twice in a row, a stuck escalation, an operator message |
| Model (profile) | `slow_model` | `builder_model` (new, default = `escalation_model`) | `coordinator_model` (new, default = `escalation_model`) |

**Passing information.** Only through files in `runs/<id>/` that the bot thread applies one reply at a time,
so there are no write races: the rule-book (`notebook.json`, unchanged format), `framework/library.json` (tool
definitions, versions, named screens and regions), `framework/mailbox.json` (the coordinator's note to the
player, open requests with ids and status, the builder's status notes), `framework/tool_runs.jsonl` (results).
All atomic (temp + `os.replace`). A library change takes effect at the next player turn start, never in the
middle of a tool run. Stale ids (an entry the player deleted while the coordinator was thinking) are refused
with the existing tombstone feedback.

**Escalation and operator chat change meaning.** In framework mode a stuck escalation does not switch the
player's model; it triggers a coordinator turn with the stuck facts. Operator messages go to the coordinator,
which must `reply` and can pass guidance on through its note. Review turns (`reflect`) are replaced by the
coordinator's turns.

**Turn loop** (bot thread, one tick):

```
if a player turn is due (queue settled):        start it (daemon thread), as today
if a player turn finished:                       apply notebook ops; submit presses / start the tool run; log
if coordinator due and capacity allows:          start a coordinator request with a snapshot of its inputs
if builder has work, is due, capacity allows:    start a builder request
on coordinator finish:                           apply rule-book ops, note, requests, operator reply
on builder finish:                               validate and apply library ops; refusals become its feedback
on tool run finish (game thread → bot thread):   record result, wake the builder if it owns a request for it
```

**Capacity: parallel or one at a time.** A new profile field `max_concurrent` (data in
`model_profiles/`, a provider's value is the default for its models, like `compact_schema`): bt0 = 3, LM Studio
(aspen) = 1. When the roles share one server, the bot runs at most `max_concurrent` requests on it at once.
With 1, coordinator and builder turns take the player's place in the queue: the game keeps running without
presses while they think, then the player goes on. This is how it works on aspen (Ornith, 16,384 tokens shared
by 4 slots: a 6–7k-token builder request next to a 5k player request would not fit) and on any small server.
Roles on different servers (say the player local and the coordinator remote) each count against their own
server.

**Any provider, any model per role.** Each role names a model id; its profile supplies provider, sampling,
reasoning, schema mode and price. `lmstudio.ModelManager` already loads every role's model; it gains the two
new roles. The daily dollar cap counts all three roles.

**One press, traced from model output to the game.**

1. Builder reply (validated, stored as version 1 of `right_until`):
   `{"op": "define", "tool": {"name": "right_until", "params": ["target"], "steps": [{"do": "until",
   "buttons": ["RIGHT"], "when": {"byte": "cur", "is": "==", "value_from": "target"}, "max": 16}]}}`
   (`cur` is a byte the builder named with `{"op": "name", …}` from evidence in the memory diffs).
2. Player reply: `"presses": [{"tool": "right_until", "args": [{"param": "target", "value": 7}]},
   {"buttons": ["A"]}]`.
3. `slow_brain` parses it: the tool exists, the argument is a whole number; it becomes a `ToolCall` in the
   press list, the `A` a normal `Press`.
4. The bot submits the list to `GameLoop.submit(presses, "slow")`; the game thread, at the tool, asks the
   interpreter for its next press: `Press({"RIGHT"}, hold=tap, wait=0)`, source `tool:right_until`.
5. The game thread holds RIGHT for `tap` frames, idles `repeat_settle` frames, reads `cur` from the frame's
   memory (read-only), and asks the interpreter again: `cur` is 5, not 7 → press RIGHT again … `cur` is 7 →
   the step ends; the tool ends `done`; the queued `A` runs.
6. Logged: `tool_run` (tool, args, presses 2, stop done), the press log entries with source `tool:right_until`.

Every button that reached the game (RIGHT, A) was written by a model in this run: RIGHT by the builder, A and
the target 7 by the player. The harness supplied only the default timing (`tap`, settle), as it does for every
press today. In (b) step 5 is the script calling `pad.press(["RIGHT"])` after its own reading of a frame or a
byte; the same validation and log apply.

## 3. Owner rules, one by one

1. **The bot learns the game itself.** The builder and coordinator briefs are interface documentation: you
   are on a team playing a game on an emulator, the goal is to beat it, here are your inputs, your operations
   (with made-up examples, as the player brief has today) and your limits. No game, genre or console words:
   the friend's "learn the screens, controls, menus, navigate the world, battles" become "work out how the
   game works and write it in the rule-book; build tools for what the player keeps getting wrong". `menu`,
   `world` and similar words stay out; the source files holding the new prompt texts are added to
   `TEXT_FILES` in `tests/test_no_game_knowledge.py`. Game facts (`facts_*`) stay exactly as they are and reach only the player. Nothing in the
   library or rule-book is ever written by the harness. What the models write themselves (the coordinator's
   note, rule-book entries, tool code) can carry what a model remembers about a game from its training; that
   is true of the player's notebook today, and a remote frontier coordinator would carry more of it (D5).
2. **Interface documentation is complete.** Each role's brief documents every operation it has, with an
   example, and the builder brief documents the tool language (or `pad`) with a made-up example, as the brief
   does for the fast question today. A builder that cannot use its tools from its brief alone is a bug.
3. **Game- and model-agnostic.** The tool language uses only Platform facts (buttons, fps, tap, settle,
   readable memory) and generic measures (fingerprints, pixel regions). Models per role come from profiles;
   concurrency from profile data (`max_concurrent`), never from code branches.
4. **Player name "pimlo".** Unchanged; the name rule stays only in the player brief's RULES line, and the new briefs only say the team is pimlo's.
5. **No rewinds, mistakes stand; RAM read-only.** No role and no tool can load or save an emulator state:
   there is no such operation in the language, and in (b) the `pad` has no such call and the script host has
   no access to the emulator object. Memory reads come from the published observation; there is no write
   path. Power and reset are an open question (D3); every reset option needs an owner ruling under this rule.
6. **Allowed generic aids.** Framework mode is a new aid and needs the owner's approval (this spec). The
   conditions tools test are evaluated only because a model wrote them; the per-press memory changes in run
   results (section 1a) are the one measurement computed without being asked for, and are part of what the
   owner approves.
7. **Models.** Per-role profiles, as rule 7 says; the live stream's model is never used for benchmarks.
8. **Operator steering.** Operator messages go to the coordinator and are shown on stream as today.
9. **Stream the struggle.** The overlay shows every role thinking and every tool failing; nothing is hidden.
10. **aspen serves LLMs only.** Nothing new runs on aspen; tools run on apple.

**"The harness never issues inputs; the model presses every button."** For (a): every press of a tool is a
step written by a model this run, run only because the player called it; `until` and `check` are the same kind
of authored stop rule as `repeat` (approved 2026-11-10), with a model-chosen condition instead of the fixed
"screen unchanged". For (b) the argument both ways, for the owner (D2):

- *For:* the script is model-authored in this run, started only by a player turn, bounded in time and
  presses, and logged press by press. The fast loop (Laya) already presses buttons between slow turns from a
  question the slow model wrote; a script is the same idea with more expressive authorship.
- *Against:* between two player turns a script may make hundreds of decisions no model looked at, from frames
  no model saw. Functionally it is a bot the model wrote, which is close to the "no action helpers" anti-goal
  of the original design, only with the model as the helper's author. Bounds help (600 presses, 60 s) but do
  not change the kind of thing it is.

**Each run starts from zero.** Library, mailbox, results, scratch and rule-book live in `runs/<id>/`; a new
run creates them empty and there is no import path. A **rule-book and library export for humans** (admin:
download as Markdown or JSON, read-only) is allowed by this design: it is display only and never read back by
any code. Owner may forbid it (D6).

**Never-raise boundaries; crash = restart + resume.** The three role turns go through the existing
`take_turn`-style boundary: bad model output becomes feedback strings, never exceptions. A malformed tool is
refused, never stored. A tool run that throws inside the interpreter (a bug of ours) logs `fatal` and exits,
as any bot-loop bug does today; a script that misbehaves is the model's problem and becomes a result record.
Framework files are atomic and saved with snapshots; a restart resumes them and marks an interrupted run.

## 4. Switch and scope

**`framework_mode`**, a run setting, default off; `run_settings.DEFAULTS` and `admin_static/app.js`
`RUN_SETTINGS` (group "Framework"). Off: no framework file is read or written, no new prompt text, schema
field, event or role request exists, so prompts and behaviour are byte-identical to today (a test builds the
system and turn prompts and the reply schema with the switch off and compares them with the current output,
as the other switches' tests do). Flipping it mid-run applies from the next turn; measurement runs set it
before turn 1. If D1 approves the Python tier, it is a second switch `framework_scripts` (needs
`framework_mode`), default off.

**New events** (every one through `Bot._event`; the overlay reads the ones marked *):

| Kind | Fields |
|---|---|
| `role_start`* | role (`builder` / `coordinator`), model, trigger (`interval`, `request`, `tool_result`, `tool_failed`, `stuck`, `operator`) |
| `role_turn`* | role, thought, ops (count), notebook_ops, library_ops (described one line each), note (coordinator), requests (opened / closed ids), reply (coordinator), model, latency_s, ttft_s, finish_reason, prompt_tokens, completion_tokens, problems, cost_usd |
| `role_failed`* | role, error, retry_in_s |
| `tool_defined`* | tool, action (`define` / `edit` / `delete`), version, kind (`steps` / `python`), purpose |
| `tool_refused` | tool, error |
| `tool_run_start`* | tool, version, args, by (`player`) |
| `tool_progress`* | tool, presses, last (up to 8 labels); at most 1 per second |
| `tool_run`* | tool, version, args, presses, frames, stop (`done`, `until never held`, `check failed`, `error`, `killed: …`), message |
| `framework_load_failed`, `framework_save_failed` | error |

`turn` gains `tools` (tool names called) only when the switch is on. `turn_early` (PR #77, on main) is unchanged.
`escalate` is not logged in framework mode (a stuck trip logs `stuck` and then a `role_start` with trigger
`stuck`). Admin `/status` gains `framework` {mode, in_flight: [roles], library_size, open_requests}.

**Admin.** Experiment page: the switch, and per-role model pickers for builder and coordinator on the Models
card (hot-swap, written to `models.json` as `builder` and `coordinator`). Live page, for three agents: one lane
per role with its state (idle / thinking for N s / next due in N turns), model, last thought and latency; the
library (each tool: purpose, version, runs, success rate, last stop reason; click for its definition or code);
open requests and the coordinator's current note; the rule-book with this hour's changes marked; the tool-run
log with every press.

**Stream overlay** (mockups later; what must be shown): which agent is thinking right now (three chips, lit
while in flight); the coordinator's note to the player as the "plan"; the newest tool defined (name and
purpose) and the running tool with its press count; the latest tool result, failures included; the rule-book
growing (entry count and the newest entry); presses made by a tool marked as such in the key strip.

## 5. Cost and pace

Requests per game minute (one game minute is one minute of wall time; the game runs at normal speed). All rows are estimates from those turn times and the cadences in section 2, not measurements:

| | qwen3.8-flash-next on bt0, thinking off (≈ 12 s a player turn: 12.5 s mean in the input-effects replay, 5.4 s live) | same, thinking on (15–70 s: the live run's recent turns were 9–56 s, the replay 46–98 s) | aspen, one at a time (Ornith player 2.6 s median, gemma ≈ 3.4 s median, `2026-11-aspen-memory.md`) |
|---|---|---|---|
| Player | 5 | 1–4 | 15–20 (today's pace minus the role turns) |
| Coordinator (every 10 player turns + triggers) | ≈ 0.6 | 0.1–0.5 | ≈ 2 |
| Builder (only with work, ≤ 1 per 5 player turns) | 0.3–1 | 0.1–0.8 | 1–3 |
| Total vs single agent | +20–30 % requests, same player pace (parallel) | same | player pace drops ≈ 20–30 % (sequential) |

Token budget per request, estimated (prompt; reply ≤ 1,024 tokens, 2,048 for a Python builder, 4,096 with thinking). For scale, the experiment's builder prompts (brief, one player turn, one image, no library or results) were 2,350–2,860 tokens:

| Role | Prompt | Of which |
|---|---|---|
| Player | today's ≈ 4.4k (the live qwen run) + ≤ 0.8k | tool list ≤ 16 tools × ≈ 40, note ≈ 80, tool results ≈ 150 |
| Builder | ≈ 6.5k | brief ≈ 1.3k (the experiment's was 3.8k characters), library ≤ 2k (cap 8,000 characters), results ≤ 1.5k, 2 images ≈ 0.5k, requests and rule-book ≈ 1.2k |
| Coordinator | ≈ 5.5k | brief ≈ 1k, rule-book ≤ 1.6k (6,000-character cap), 20 condensed turns ≈ 1.2k, tool summary ≈ 0.6k, 1 image ≈ 0.25k, notes and operator ≈ 0.5k |

On bt0 three requests at once total ≈ 17k prompt tokens plus replies, within its slots. On aspen, one at a
time, the largest single request (≈ 7.5k with reply) fits easily in 16,384. The live run uses bt0 too, so a
framework benchmark must not run while the live stream uses the same model on bt0 (AGENTS.md: never bench
against the live model), or the friend must confirm the extra slots are free. Remote frontier models per role
are allowed under the daily cap; at Haiku 5.5 prices a coordinator plus builder adds well under $1 an hour.

## 6. How we would know it helps

**Design.** The same model for every role (`bt0/qwen3.8-flash-next`, thinking off), Pokémon Red from power
on, the same four run switches as the live run (memory_diffs, affordances, goal_staleness, repeat_presses),
2 hours of wall time each, framework on vs off, two runs each (run-to-run spread is large; one run per arm
proves nothing, and two per arm shows direction only: the owner may want three). A second pair on a genre with no plug-in (the Genesis homebrew used in tests, or Phantasy
Star II) checks it is not tuned to one game. Runs only when the live stream is off bt0 or on a different model.

**Generic measures** (`pimlo.benchmark report`, `docs/measurements/short_bench.py`): first-seen screens per
hour; time from the first name-screen turn to the first turn after it (from the plug-in's facts where one
exists, else from screen fingerprints); time to the first area change that enters a building (plug-in);
stuck trips per hour (these four are the progress measures the decision rule uses); milestones from the
plug-in; requests and dollars per hour.

**Mode-specific measures:** tools defined, refused, and run; share of player presses made by tools; tool
success rate (stop `done` and the player's next `expect` matched); reuse (runs per tool, distinct turns that
called it); rule-book entries that prove true (the owner or a script checks a sample of 20 against the
plug-in's ground truth and the frames); builder requests opened vs closed; time the player waits for role
turns (sequential mode).

**Decision rule.** Framework mode "helps" if it beats both single-agent runs on at least two of the four
generic progress measures by more than the spread between the two single-agent runs, at no more than 1.5×
the requests. If it doesn't, the owner may still keep it for the stream (rule 9); that is the owner's call.

## 7. Build plan

Every phase merges on its own behind `framework_mode` (off = byte-identical, tested in each phase).

| Phase | What | Files | Depends on |
|---|---|---|---|
| 0 | Authoring experiment, first attempt (done, section 8) | `docs/measurements/framework_authoring_*` | — |
| 0b | **Gate (run 2026-11-12: not met on qwen3.8-flash-next, not met on Haiku 5.5; section 8).** Iteration: feed each phase-0 tool's run result back (stop reason, screen after, per-press memory changes) for 2 fix rounds; 3 states × 2 forms × 2 rounds = 12 requests. Go on if at least one state ends with a tool that types a correct letter by watching memory or the screen. Then the same with the coordinator writing the request and the player choosing the call | `docs/measurements/framework_authoring_*` | 0 |
| 1 | Tool language (may start before 0b; it is small and needed by 0b's scorer anyway): schema fragment (compact, no `anyOf`), validator, pure step-machine interpreter, recognisers over fingerprints and regions, library store (atomic, versioned) | `src/pimlo/framework/tools.py`, `library.py`, tests | — |
| 2 | Player side: `{"tool": …}` press form when on; tool runs in the game thread (generalising `_Repeat` in `runtime.py`); result line in the turn prompt; tool list in the prompt; `tool_run*` events; switch | `runtime.py`, `slow_brain.py`, `brief.py`, `prompts.py`, `run_settings.py`, `app.js` (switch only), `overlay.py` (`EventFollower` reads the new `turn` field and `tool_run*` events, per the events contract), tests | 1 (frozen: `ToolCall`, `Library.lookup`, `Interpreter.next_press(obs) -> Press | Stop`) |
| 3 | Role runner: a generic role turn (prompt, schema, never-raise apply, events), capacity from `max_concurrent`, sequential mode; the builder role | `src/pimlo/framework/roles.py`, `builder.py`, `bot.py` (hooks only), `model_profiles/` (`max_concurrent`), `prompts.py` (builder texts), tests | 1; parallel with 2 if the hook names are frozen |
| 4 | Coordinator role: rule-book ownership, mailbox, note, requests, operator and stuck routing | `framework/coordinator.py`, `mailbox.py`, `bot.py` (routing), `prompts.py`, tests | 3 |
| 5 | Per-role models: `models.json` roles, admin pickers, `ModelManager` roles, spend per role | `admin.py`, `service.py`, `lmstudio.py`, `app.js` (Models card), tests | 3 |
| 6 | Admin Live page lanes and overlay (after mockups, figma-ui workflow) | `overlay.py` (`EventFollower`), `admin_static/*`, tests | event contract frozen in this spec; parallel with 3–5 |
| 7 | Benchmark (section 6) | `docs/measurements/` | 2–5 |
| 8 | Only if D1 approves: Python tier: script host, `pad`, sandbox profile and checks on apple, result records | `src/pimlo/framework/script_host.py`, `pad.py`, `sandbox.sb`, tests (including network, file and kill tests on the real sandbox) | 2, 3 |

Phases 1 and 6 can start at once; 2 and 3 in parallel after 1; 4 and 5 in parallel after 3.

**Riskiest assumption:** that a weak local model can turn what it saw into a tool that works when run, which
needs it to find a byte or picture that tracks the thing it wants. Section 8 tested the first attempt: it
fails. The remaining form of the assumption is that it can get there by iteration, which phase 0b tests for
12 requests before anything else is built. Next riskiest: that the player calls tools when they would help,
and that role turns don't cost more pace than tools save (sequential mode).

## 8. Experiment: can qwen3.8-flash-next author a working tool?

Full note and commands: `docs/measurements/2026-11-framework-authoring.md`. 14 requests (12 distinct prompts; two were repeats that came back identical) to
`bt0/qwen3.8-flash-next`, sent one at a time from apple with the live-run guard (it never paused; 0 errors).

**Setup.** Three real start states from the live run's snapshots (the player-name screen twice, the
rival-name screen once, each with an empty name and the cursor on "r", "o", "b"), and the archived player
turn matching each. The builder was shown that turn (notebook, recent turns, memory diffs, the screen) under
a game-agnostic builder brief for (a) or (b), and asked for one tool and the call to make now. Each tool was
then run in the emulator from the snapshot: the declarative one by an interpreter of the brief's semantics,
the Python one in a `sandbox-exec` child (no network, no file writes, CPU limit) that reached the emulator
only through press and read messages. Score: the name on screen afterwards, against "pimlo".

It tested a subset of each option: (a) without `tool`, `screen_is` and `region_is` steps; (b) with a simpler
`game.press → changed` / `game.read → int` API, not the full `pad` contract. It tests authoring, not the I/O.

**Result: no tool worked.**

| Variant | Replies | Valid | Watched memory or screen | Typed a correct letter | Latency |
|---|---|---|---|---|---|
| (a) thinking off | 4 | 3 | 0 | 0 | 8–31 s |
| (a) thinking on | 3 | 2 | 1 | 0 | ≈ 100 s |
| (b) 1,024-token cap | 4 | 1 | 0 | 0 | 25–29 s |
| (b) 2,048-token cap | 3 | 3 | 1 (reads only) | 0 | 28–32 s |

For comparison, the single agent on 8 other name-screen prompts from the same run (input-effects replay, one sample each, direction only): 0 of 8 correct next letters with thinking off, 3 of 8 with it on. Almost
every tool was a fixed macro: a remembered keyboard layout, a guessed start on the first letter, the whole
name hard-coded. The one closed-loop tool (`until` on two bytes it named as the cursor) was called
with targets a byte can never reach (row 150, col 256), nothing shows its bytes were the cursor, and it
stopped after 17 presses. Identical prompts gave identical replies, so a builder retried on the same
input never changes its tool. The sandbox held: the selftest blocked a network connect, a file write, an
import and a runaway loop (CPU limit); one real tool died on a builtin our allow-list left out.

**Phase 0b, iteration (12 more requests, same guard).** Chained rounds: each fix ran from where the last
tool left the game, and the builder saw its own reply, the stop reason, and per press whether the screen
changed and which bytes changed. Over 4 chains × 3 rounds, **one tool typed the right name** ("pimlo", the
declarative builder at the second state, round 2). It was still a fixed macro: the builder used round 1's
refusal and read the cursor's real position off the screen. **No builder used the per-press memory
changes**, although the two cursor bytes (one moving by 2 per LEFT/RIGHT, one by 1 per UP/DOWN) were in the
Python chain's feedback every round. The Python chain made no progress in 3 rounds (two runs hit the 64-press
limit), the rival-screen declarative chain was cut off at the reply cap in all 4 rounds, and two Python
round-0 macros had already accepted a wrong name, which cannot be undone. **The gate below is not met.**

**Stronger builder (Haiku 5.5, 12 requests, $0.008).** 0 of 12 tools typed a correct letter in place, 0
watched memory or the screen, and no byte was named. It described the wrap and the cursor's real start
correctly and still fixed every tool with blind counts. Details: `2026-11-framework-authoring.md`.

**What changed in this design because of it:** run results carry per-press memory changes (section 1a); the
Python tier needs a 2,048-token reply cap and the full builtins minus the dangerous ones (section 1b); and
phase 0b, iteration from run results, gates every phase after 1 (section 7). After 0b, the gate is not met
on this model; the recommendation in section 1 changes accordingly.

## 9. Decisions for the owner

**Decided by the owner (2026-11-12).** D0: "One final gate, then decide": build only if a builder with
reasoning on passes. **Result: the final gate failed** (`2026-11-framework-authoring.md`, "Final gate"). On
the name screen no counted tool reached its goal by watching memory or the screen (Haiku 5.5 with reasoning,
12 requests; GPT-6.1 Terra, 6). Walk-until-blocked passed, but it restates what repeat presses already do. So,
by the owner's rule, framework mode is **not built**. The one positive sign: Terra named the right cursor
bytes from the per-press feedback and wrote a working closed-loop tool, which was refused by a defect in the
experiment's strict schema and works when run offline. That was one state, uncounted. D3: **no reset for
now** (owner, 2026-11-12). D1, D2 and D4–D7 lapse with D0.

**D0. Build framework mode at all** (a new aid under rule 6, default off). Options: build it as specified
*(recommended)*; build only the player's tool calls and the builder, no coordinator (cheaper, loses the
rule-book curation and the friend's three-role shape); don't build.

**D1. What the framework is.** Options: (c) declarative tools first, the Python tier later behind its own
switch `framework_scripts` *(recommended)*; (a) declarative only; (b) Python from the start (the friend's
preference; needs D2 and the sandbox re-verified on apple first). Choosing (b) at all reverses the original
design's "button routines as text only, no code written by the bot".

**D2. Free-running scripts** (only if D1 includes Python). Between two player turns a script presses
buttons from its own reading of frames and memory, with no model looking. Options: allow, bounded (started
only by a player turn; 600 presses and 60 s per run; every press logged and shown) *(recommended if D1
includes Python)*; allow only with a model in the loop (the script stops and hands back every N presses,
for example 32), which keeps "a model looks at least every N presses" but loses frame-timed play; don't allow
(Python tools may only compute, every press goes through declarative steps).

**D3. Power and reset.** Facts: our stable-retro build's Python binding exposes no console
reset, so the admin's Reset logs `command_failed`. `env.reset()` is not a console reset: with pimlo's
`State.NONE` env it neither restarts the console nor changes the save bank; only an env started from a save
state restores that state, with the save RAM it held when the state was made. A bound `retro_reset` keeps the
save RAM (both measured, `docs/measurements/2026-11-emulator-service.md` rows 3-4). Rule 5: "No rewinds; mistakes stand. Save states are only for crash recovery and
tests." A real console's reset button is a legitimate player action, but reset followed by loading the last
in-game save undoes everything since that save. Many games also have their own soft-reset button combination;
that is already reachable today, because it is only presses. Options:
- *No reset at all* *(recommended for now; **decided by the owner, 2026-11-12**)*: nothing changes; fully within rule 5.
- *Reset that keeps the in-game save*: the libretro core keeps the battery save in its save-RAM area; we would
  copy that area before `env.reset()` and write it back before the first frame, which needs a binding to the
  core's save-RAM in our pinned stable-retro build (to be checked; not exposed in the Python API we use today)
  and a test that an in-game save survives on each console. The harness would be writing the cartridge's save RAM (emulating the battery, not the
  bot writing RAM), which rule 5's "RAM is read-only" does not clearly allow: an owner ruling. Rule 5 also: the reset itself is not a rewind, but reset + reload is the "save scum" a
  human can do on hardware; if allowed, limit it (for example at most once an hour) and show every reset on
  stream.
- *Reset that wipes everything*: a true restart from zero inside the run (game and in-game save; the
  rule-book and library stay, as a human who restarts still remembers). It returns to power-on and loses all
  progress rather than restoring an earlier point, so it reads as within "mistakes stand", but it is still a
  reset the rule never anticipated: an owner ruling; the risk is a weak model pressing it as an experiment and
  losing hours, so it would need the coordinator to confirm it.

**D4. Who answers the operator in framework mode.** Options: the coordinator *(recommended: it sees the most
and is the stronger role)*; the player, as today.

**D5. Default models for the new roles.** Options: builder and coordinator use the escalation model
*(recommended)*; all three use the slow model; a remote model for the coordinator under the daily cap. Note
for the last: the coordinator writes the rule-book and a note the player sees every turn, so a frontier
coordinator's memory of a game would reach the player as plans; that is allowed under rule 7 today (remote
models in either role), but it weakens "the bot learns the game itself" more than a remote player does.

**D6. A human-readable export of the rule-book and library** (admin download, display only, never read
back). Options: allow *(recommended)*; don't.

**D7. When to benchmark on bt0.** The live stream uses `bt0/qwen3.8-flash-next` too, and benchmarks must not
share the live model. Options: run the benchmark while the live stream is on another model or paused
*(recommended)*; run alongside with the friend's agreement that 3 more slots are free; benchmark on a
different model for all roles.
