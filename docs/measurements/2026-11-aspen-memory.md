# aspen memory and model switching (2026-11-10)

Question from the owner: when the slow model is switched, does aspen load and unload models properly, and is
anything watching its CPU and memory pressure? Everything below was read-only: no model was loaded, unloaded or
reconfigured, no request was sent to a model, and nothing was restarted. Evidence was taken between 15:58 and
16:14 EST, during the live run `9b-facts-v2-2h-bench-20261110-143743`, where the owner switched the slow model from
`ternary-bonsai-2-9b` to `ornith-1.5-35b-a3b` at 15:44:24 (escalation model `google/gemma-4-26b-a4b-qat`).

## Terms

- **LM Studio**: the app on aspen that serves the models over an OpenAI-style HTTP API on port 1234. For each loaded
  GGUF model it starts one **llama-server** child process (the llama.cpp inference server); gemma runs on LM
  Studio's other engine, **MLX** (Apple's machine-learning framework), with no llama-server process.
- **JIT load**: LM Studio loads a model "just in time" when a request names a model that is not loaded. An
  **explicit load** is `lms load <model>` (CLI) or the GUI.
- **GPU layers** (`--n-gpu-layers`): how many of the model's layers llama.cpp puts on the GPU; the rest run on the
  CPU, which is much slower. `999999` means all.
- **Context** and **parallel 4**: the longest prompt plus reply the model accepts, and the number of requests it
  can serve at once (4 slots sharing one context cache, the **KV cache**: per-token attention state kept in memory).
- **Q4_K_M, Q2_0**: weight quantisation formats (about 4 and 2 bits per weight).
- **Wired memory**: memory macOS may not page out; GPU model memory is wired. **Compressed memory**: idle pages macOS
  compresses in RAM before writing them to **swap** (disk). **Pagein**: a page read from a file (e.g. model
  weights); **swap-in/out**: a page read from / written to swap. **Memory pressure level**: macOS's own
  normal / warn / critical signal. **Jetsam**: macOS killing a process for memory.
- **Beszel**: the host monitoring hub on sequoia that samples aspen's CPU, memory, disk and network.
- **TTFT**: time to first token, here llama.cpp's prompt-processing time for the part of the prompt not already
  cached.

## Answer in short

1. **Models are not managed by pimlo at all; LM Studio's JIT loading does it, and it thrashes.** pimlo only puts a
   different model name in its next request. LM Studio then JIT-loads that model, and its setting `developer.unloadPreviousJITModelOnLoad = true` unloads the previously
   JIT-loaded model at the same moment. Ornith and gemma are both JIT-loaded, so, as far as the evidence shows,
   each one evicts the other: an escalation loads gemma (unloading Ornith) and the next slow turn reloads Ornith
   (unloading gemma). This is inferred from process start times and `lms ps`; LM Studio logs no line for this kind
   of unload. One escalation happened after the switch (16:10:29) and cost about 40 s: the gemma turn took 16.4 s
   (median 3.4 s before) and the next Ornith turn 34.6 s (median 7.7 s). Before the switch this did not happen:
   the 9B was loaded explicitly, which the JIT rule does not unload, so only gemma was JIT and it stayed resident.
2. **Ornith is probably slow mainly because LM Studio put only 12 of its layers on the GPU** (full offload is untested, so this is the leading explanation, not a measured one). Its llama-server runs with
   `--n-gpu-layers 12`; both Bonsai models run with `999999` (all layers). The rest of Ornith runs on the CPU: its
   llama-server processes averaged 834-1287% CPU over their lifetimes (ps), and Beszel's aspen CPU, a 10-minute
   average of about 12-13% before the switch, averaged 34.6% in the 15:50 bin and 58.6% in the partial 16:00 bin
   (maximum 64.6%).
   Ornith generates about 40 tok/s with a 4.6 s median time to first token, against 68 tok/s and 1.1-1.8 s for the
   fully offloaded 9B. Why LM Studio chose 12 is not known (Ornith has no per-model load config, so a JIT load uses
   LM Studio's automatic choice; three other models were resident when it loaded).
3. **No sign of hidden thinking, context length or steady swapping.** Every request body carries
   `reasoning_effort: "none"`. Ornith's completions are about 120 tokens for about 448 characters of answer JSON
   (3.7 characters per token; gemma 397/122 = 3.3), which leaves no room for many invisible reasoning tokens, but
   LM Studio never logged an Ornith response, so this cannot be verified directly. Its context is 8192 against
   prompts of about 4,800 tokens plus a 1,024-token reply cap, which fits. In a 15 s sample at 16:10 nothing was
   paged; between 15:58 and 16:10, which includes the 16:10 reloads, aspen read about 1.8 GiB of pages from files
   (119,554 pageins of 16 KiB, consistent with re-reading Ornith's weights) and swapped in only 26 MiB (1,654
   pages).
4. **Memory is full but not under pressure.** 62.8 of 64 GiB in use, 33.3 GiB wired (model memory on the GPU),
   swap 12.5 of 13.0 GiB used, macOS pressure level normal. Two idle Bonsai processes are almost entirely compressed (in RAM or swap; which is not known): the 27B (13 GB, unused today) and the 9B (11 GB). All four models' weights together
   are 49.7 GB before any context cache, so they very likely cannot all be on the GPU at once (macOS's default GPU memory cap was not measured).
5. **Monitoring sees CPU and memory percent only.** Beszel records CPU, memory %, disk, network, load and
   temperatures for aspen, with alerts at memory > 90% for 10 min and CPU > 90% for 15 min; it records no swap and
   no memory pressure for aspen. LM Studio logs loads and TTL unloads, but no line when a JIT model is unloaded to make room for another. pimlo
   records per-turn latency and token counts, nothing about which models are loaded or about aspen's health.

## 1. What happens on a model switch

**pimlo side** (code, read-only):
- The admin page's `set_models` command (`src/pimlo/admin.py:445-466`) only replaces `slow_model` /
  `escalation_model` in the bot's settings and writes `runs/<id>/models.json` (`src/pimlo/bot.py:398-405`).
- Each turn picks the escalation model when stuck twice in a row or on an operator message, else the slow model
  (`src/pimlo/bot.py:504-510`), and posts to `/v1/chat/completions` with that `model`
  (`src/pimlo/planner_client.py:114`). No request carries `ttl`. No code anywhere loads or unloads a model,
  preloads one on a switch, or asks which models are loaded. The admin model list (`src/pimlo/service.py:99-108`)
  reads only each model's `id` and `type` from `/api/v0/models`.

**LM Studio side** (`~/.lmstudio/settings.json` on aspen):

| Setting | Value | Meaning |
|---|---|---|
| `developer.jitModelTTL` | enabled, 3600 s | a JIT-loaded model unloads after 1 h without requests |
| `developer.unloadPreviousJITModelOnLoad` | true | loading a JIT model unloads the previous JIT model |
| `modelLoadingGuardrails.mode` | `high` (custom threshold 4 GiB) | LM Studio refuses loads it thinks will not fit |
| `defaultContextLength` | custom, 8192 | context for models without their own config (Ornith) |

The explicitly loaded Bonsai models currently show no TTL (`ttlMs null`), and the JIT unload rule applies only to JIT-loaded models.

**What was loaded** (`lms ps`, 15:58-16:11):

| Model | How loaded | Size on disk | Context | GPU layers | State |
|---|---|---|---|---|---|
| `ornith-1.5-35b-a3b` (Q4_K_M) | JIT at 15:44:27, again at 16:10:46 | 22.6 GB | 8192, parallel 4 | **12** | in use (slow) |
| `ternary-bonsai-2-27b` | `lms load`, 2026-11-08 | 8.3 GB | 65536, parallel 4 | all | idle, unused today |
| `ternary-bonsai-2-9b` | `lms load`, 2026-11-08 | 3.2 GB | 32768, parallel 4 | all | idle since 15:44 |
| `google/gemma-4-26b-a4b-qat` (MLX) | JIT | 15.6 GB | 65536 | n/a (MLX) | **not loaded** at 15:58-16:11; loaded for one request at about 16:10:30-16:10:45 (inferred) |

**The timeline that shows the thrash** (aspen log + apple events):

| Time | What happened |
|---|---|
| 15:44:24 | apple: `set_models` slow = Ornith |
| 15:44:27-15:44:43 | aspen: Ornith JIT-loaded (16 s); gemma, resident until then, is absent from `lms ps` at 16:06 (no log line) |
| 15:45:08 | first Ornith turn: 42.0 s (load + cold prefill of 4,970 tokens in 22 s) |
| 16:10:28-29 | stuck, escalate to gemma |
| 16:10:39 | aspen: gemma's first log line, about 10 s after the request (its load) |
| 16:10:45 | gemma turn done: **16.4 s** (median 3.4 s before the switch) |
| 16:10:46 | aspen: a new Ornith llama-server starts and listens at 16:10:59 (13 s); the old one (PID 32795) is absent from `ps` at 16:11:10 |
| 16:10:58 | `lms ps`: gemma no longer loaded |
| 16:11:20 | next Ornith turn done: **34.6 s** (median 7.7 s) |

LM Studio writes no line for these unloads (it does log TTL unloads, e.g. the 27B on 2026-11-08 23:37:27); the unloads above are inferred from process start
times and `lms ps`, which is consistent with `unloadPreviousJITModelOnLoad` but is not a logged fact.

Before the switch the same alternation (9B and gemma, 27 escalations between 14:38 and 15:44) cost about 0.9 s
on the 9B's switch-back turns (median 3.6 s vs 2.7 s), no reload: the 9B was not a JIT model.

How often this bites depends on how often the bot escalates: once in Ornith's first 26 minutes (16:10:29), 27
times in the 9B's 66 minutes before the switch.

## 2. Memory

aspen at 15:58 (vm_stat, top, sysctl):

| | GiB |
|---|---|
| Total | 64 |
| Used (active + inactive + wired + compressor) | 62.8 |
| Wired (includes GPU model memory) | 33.3 |
| Compressor (holds 6.9 GiB of data) | 6.6 |
| Free | 0.6 |
| Swap used | 12.5 of 13.0 |

- Pressure: `kern.memorystatus_vm_pressure_level = 1` (normal); `memory_pressure -Q`: 37% free.
- Swap activity: a 15 s sample at 16:10 had 0 swap-ins, 0 swap-outs, 0 compressions. Between 15:58 and 16:10 (including the reloads): +119,554 pageins (1.8 GiB), +1,654 swap-ins (26 MiB), +143,657 compressions (2.2 GiB). Since boot: 827k swap-outs, 6.7k swap-ins; these cannot be dated. `/private/var/vm/` showed no swapfiles to a non-root listing despite the swap in use (unresolved).
- Per process (top): Ornith 19 GB (15:44 instance); 27B 13 GB, nearly all compressed; 9B 11 GB, 10 GB compressed.
  `ps` RSS does not show GPU or compressed memory for llama-server, so use `top` for this workload.
- `iogpu.wired_limit_mb = 0`: macOS's default cap on GPU memory applies (not raised).
- Today: two jetsam kills, both Spotlight helpers at 06:15 and 06:47 for their own per-process limits; no LLM
  process was killed and the pressure level never changed. Beszel's memory peak was 88.6% (56.7 GiB) at 11:40,
  during the hours with the most gemma requests in LM Studio's log (810 at 10:00, 1,156 at 11:00, 498 at 12:00); those were mostly not from this run (27 gemma turns in total), and their source was not identified.

**Can the slow and escalation models fit together?** Weights: Ornith 22.6 GB + gemma 15.6 GB = 38.3 GB, plus their
context caches (Ornith's 8k context is small; gemma is configured for 65,536 tokens, and its MLX prompt cache
limit was logged at 14 GB and later 30 GB). With the idle 27B and 9B still loaded (another 11.4 GB of weights
plus 65k and 32k contexts) they do not fit on the GPU, which is consistent with LM Studio putting only 12 of
Ornith's layers there. With the 27B unloaded and gemma's context cut to what pimlo uses (prompts about 4,300-4,800 tokens plus a 1,024-token reply), the two should fit; this must be measured after the change, not assumed.

## 3. Why Ornith is slower

| | 9B (before) | Ornith (after) | gemma (before) |
|---|---|---|---|
| Turns | 1,094 | 95 (to 15:58) | 27 |
| Median / p90 turn latency | 2.7 / 4.7 s | 7.7 / 10.3 s | 3.4 / 4.4 s |
| Median prompt / completion tokens | 4,252 / 96 | 4,780 / 120 | 4,306 / 122 |
| Generation speed (LM Studio log) | about 68 tok/s | about 40 tok/s | 39-48 tok/s |
| Median time to first token (log, uncached part of prompt) | 1.1-1.8 s | 4.6 s | 0.05-2.4 s |
| GPU layers | all | 12 | MLX |

pimlo's own per-turn figure (completion tokens / whole-turn latency, including prompt processing) is 37, 15.8 and 36 tok/s for the 9B, Ornith and gemma.

- **Partial GPU offload (probable main cause, steady state):** see point 2 of the short answer. Expectation, not measured: a mixture-of-experts model with 3B active parameters per token, fully on the GPU, should come much closer to the 9B's speed (its weights are 4-bit rather than 2-bit, so it reads more memory per token).
- **Reloads (per escalation):** about 40 s per escalation, section 1.
- **Hidden thinking: no sign of it.** `reasoning_effort` is `"none"` in all 33,546 request bodies logged on 11-09 and 11-10, and completion tokens fit the answer JSON length; LM Studio never logged an Ornith response, so `reasoning_tokens` could not be read.
- **Not context length:** 8192 fits the 4,800-token prompts with the 1,024-token cap; no turn failed (0
  `turn_failed`).
- **Not swap in steady state:** no paging in the 15 s sample; memory pressure normal. Reloads do read memory back (1.8 GiB of pageins between 15:58 and 16:10).
- Ornith also runs llama.cpp's speculative decoding (`--spec-type draft-mtp`: the model drafts a few tokens ahead and verifies them in one pass); its effect was not measured.

## 4. Monitoring

| What | Watched by | Alert |
|---|---|---|
| CPU % (avg, max, per core) | Beszel (1 min, 10 min rollups) | > 90% for 15 min |
| Memory % and GiB used | Beszel | > 90% for 10 min |
| Disk, network, load, temperatures | Beszel | disk > 85% for 10 min; host down 5 min |
| Swap | nothing (Beszel has no swap fields for aspen) | none |
| macOS memory pressure level | nothing | none |
| GPU memory / wired | nothing | none |
| Which models are loaded, reloads, evictions, GPU offload | nothing (LM Studio logs loads only for `lms load`; JIT unloads are silent) | none |
| Per-turn latency, prompt and completion tokens | pimlo `turn` events and history archive | none |
| Time to first token, `finish_reason` | not recorded by pimlo | none |

No alert fired for aspen today. The memory alert's 90% line is close to aspen's normal level (72-88% today), since
loaded models are wired memory by design; a pressure-level alert says more than a percentage on this machine.

## Not checked / caveats

- The unloads are inferred from timing, `lms ps` and process lists; LM Studio does not log them.
- Why LM Studio chose 12 GPU layers for Ornith is unknown; the effect of full offload on speed is a prediction to
  measure, not a result.
- Swap since boot cannot be dated; Beszel has no swap history for aspen.
- Only one escalation happened after the switch during the window (16:10:29); the 40 s cost is one measurement,
  though the mechanism (two process starts) is visible.
- During this investigation an evidence-gathering command printed the llama-server child processes' `--api-key`
  values into the investigating agent's session (not into any file). These are LM Studio's internal keys for its
  child servers, which listen on 127.0.0.1 only (`--host 127.0.0.1`, appendix F), not the pimlo API token. A child's
  key is passed at process start, so restarting a model gives it a new process; whether LM Studio generates a new
  key each time was not checked. Rotating is the owner's call.
- The GPU-layer flags (appendix F) and the 16:11 turn latencies were captured by the investigator at 16:13 with the
  commands shown there, not by the evidence gatherers.

## Proposed fixes (not applied; for owner approval)

| # | Fix | Effect | Cost | Touches |
|---|---|---|---|---|
| F1 | Load the two models in use explicitly (`lms load`) instead of relying on JIT, or turn off `unloadPreviousJITModelOnLoad` | Ends the evict-and-reload on every escalation (about 40 s each) | Both stay resident (38 GB of weights), so it needs F3; an explicit load does not survive an aspen restart (F2 covers that) | aspen LM Studio (no pimlo code) |
| F2 | Per-model default load config for Ornith: GPU offload max, context 8192; same idea for gemma | Ornith fully on the GPU: expected large speed-up (to measure), and a JIT reload after a restart gets the same settings | GPU memory for all of Ornith's layers; must be measured with F3 in place | aspen `~/.lmstudio/.internal/user-concrete-model-default-config/...` (the file the LM Studio GUI writes), one reload of Ornith |
| F3 | Unload the idle Bonsai 27B (unused today); decide whether the 9B stays resident for switching back | Frees the 27B's 8.3 GB of weights plus its 65k-token context (its process held 13 GB), or both Bonsai models' (process total 24 GB); should empty much of swap; room for F1 and F2 | A later switch back reloads in seconds | aspen `lms unload` |
| F4 | Cut gemma's context from 65,536 to what pimlo needs (16,384 after checking the largest operator-turn prompt) | Bounds gemma's cache memory (its MLX prompt cache limit was logged at up to 30 GB) | None for current prompts (median 4,300 tokens for gemma, 1,024 reply cap) | aspen gemma load config |
| F5 | pimlo: on `set_models`, ask LM Studio to load the new model (with its settings) and unload the replaced one when no role uses it | Switching becomes deterministic and does not depend on LM Studio defaults or JIT rules | Medium; depends on which load/unload endpoints this LM Studio version exposes (check first); tests | `src/pimlo/admin.py`, `bot.py`, `service.py`, a small LM Studio client, tests |
| F6 | pimlo: show each model's loaded state on the admin page, and log an event when the set of loaded models changes (poll `/api/v0/models` from apple, e.g. every 60 s) | Reloads and evictions become visible; LM Studio itself logs none | Small; runs on apple, nothing on aspen; a new event kind (logged only) | `src/pimlo/service.py`, `admin_static/app.js`, `AGENTS.md` event list, tests |
| F7 | pimlo: record time to first token (`ttft_s`) and `finish_reason` per turn | Separates load and prefill from generation: a reload shows as a TTFT spike | Small | `src/pimlo/planner_client.py`, `bot.py`, `history.py`, `AGENTS.md` turn fields, `overlay.py` `EventFollower` if shown, tests |
| F8 | Monitoring of swap and memory pressure on aspen: first check whether a newer Beszel agent reports swap on macOS; otherwise a tiny LaunchAgent (housekeeping-sized) that reads the pressure level and swap each minute and posts to ntfy.sh/your-topic on warn | Alerts on what actually hurts this machine instead of a memory % that is high by design | Small; owner rule 10 allows small housekeeping | aspen beszel-agent or `deploy/aspen/` new plist + script |
| F9 | Docs: AGENTS.md gotcha (JIT unload rule, partial offload, silent unloads) and `deploy/aspen/README.md` load commands for Ornith and gemma | The next model switch does not rediscover this | Small | `AGENTS.md`, `deploy/aspen/README.md` |

Suggested order: F3 → F2 + F4 → F1 → measure Ornith (latency, tok/s, CPU) → F6 + F7 → F8 → F9. F1-F4 are
settings on aspen with no pimlo code; F5 is optional once F1-F4 hold.

## Appendix: commands and output

Commands and output are copied from the five evidence files. Outputs are cut to the lines the report relies on (`...` marks cut lines). Failed attempts, retries and results the evidence file marks as wrong are left out. Where the evidence file does not record a command, the block says so in a `#` comment. Commands the evidence file elides with `...` are kept as written. Section F was captured by the investigator at 16:13.

### A. LM Studio state

```sh
ssh aspen '~/.lmstudio/bin/lms version; ~/.lmstudio/bin/lms status'
```
```
(banner trimmed)
Server: ON (port: 1234)

Loaded Models
  · ternary-bonsai-2-9b - 3.18 GB
  · ternary-bonsai-2-27b - 8.26 GB
  · ornith-1.5-35b-a3b - 22.62 GB
```

```sh
ssh aspen '~/.lmstudio/bin/lms ps'
```
```
IDENTIFIER              MODEL                   STATUS        SIZE        CONTEXT    PARALLEL    LOAD CONFIG    DEVICE    TTL
ornith-1.5-35b-a3b      ornith-1.5-35b-a3b      GENERATING    22.62 GB    8192       4           LM Studio      Local     1h / 1h
ternary-bonsai-2-27b    ternary-bonsai-2-27b    IDLE          8.26 GB     65536      4           LM Studio      Local
ternary-bonsai-2-9b     ternary-bonsai-2-9b     IDLE          3.18 GB     32768      4           LM Studio      Local
```

Trimmed to the fields that matter, as in the evidence file:

```sh
ssh aspen '~/.lmstudio/bin/lms ps --json'
```
```
ternary-bonsai-2-9b  : sizeBytes 3180869792, contextLength 32768, maxContextLength 262144, status idle, parallel 4, ttlMs null, lastUsedTime 1794343466549, Q2_0
ternary-bonsai-2-27b : sizeBytes 8255255904, contextLength 65536, maxContextLength 262144, status idle, parallel 4, ttlMs null, lastUsedTime 1794273094003, Q2_0
ornith-1.5-35b-a3b   : sizeBytes 22616285280, contextLength 8192, maxContextLength 262144, status generating, queued 0, parallel 4, ttlMs 3600000, lastUsedTime null, Q4_K_M, engineConfigFileEnabled false
```

```sh
ssh aspen '~/.lmstudio/bin/lms ls'
```
```
You have 8 models, taking up 109.04 GB of disk space.
...
google/gemma-4-26b-a4b-qat (1 variant)   26B  gemma4      15.64 GB  Local
ornith-1.5-35b-a3b                       35B  qwen35moe   22.62 GB  Local   LOADED
...
ternary-bonsai-2-27b                     27B  qwen35       8.26 GB  Local   LOADED
ternary-bonsai-2-9b                      9B   qwen35       3.18 GB  Local   LOADED
```

```sh
# command not recorded in evidence file: key-path scan of ~/.lmstudio/settings.json on aspen (matching keys only)
```
```
.developer.unloadPreviousJITModelOnLoad = True
.developer.jitModelTTL.enabled = True
.developer.jitModelTTL.ttlSeconds = 3600
...
.modelLoadingGuardrails.mode = 'high'
.modelLoadingGuardrails.customThresholdBytes = 4294967296
...
.defaultContextLength.type = 'custom'
.defaultContextLength.value = 8192
```

```sh
ls ~/.lmstudio/.internal/user-concrete-model-default-config/
```
```
google/  lmstudio-community/  prism-ml/  qwen/  unsloth/
```

```sh
# command not recorded in evidence file: key-path check of the per-model config files that exist
```
```
gemma-4-26b-a4b-qat.json:  .preset = ''   .load.fields[0].value = 65536
Ternary-Bonsai-2-9B:       .preset = ''   .load.fields[0].value = 32768
```

```sh
ssh aspen 'sysctl iogpu.wired_limit_mb iogpu; sysctl hw.memsize hw.model'
```
```
iogpu.wired_limit_mb: 0
...
hw.memsize: 68719476736      (64 GiB)
hw.model: Mac17,16
```

```sh
# command not recorded in evidence file: ps RSS and CPU of the llama-server processes (Ornith row)
```
```
32795 40587712 pcpu 1003.3  llama-server --model .../ornith-ai/Ornith-1.5-35B-A3B-GGUF  (etime 13:49)
```

### B. LM Studio logs

Pipeline run on aspen, so only the needed lines crossed the network before python summarised them.

```sh
ssh aspen 'cd ~/.lmstudio/server-logs/2026-11 && for f in $(ls 2026-11-09.*.log 2026-11-10.*.log | sort -t. -k1,1 -k2,2n); do grep -h -E "^\[2026-11-(09|10) .*(Finished streaming|Generated prediction)|print_timing|n_gen =|\"prompt_tokens\"|\"completion_tokens\"|\"reasoning_tokens\"" "$f" | grep -v -i -E "bearer|authorization" | cut -c1-2000; done' | python3 lms_log_stats.py
```
```
model                          hour               n   prompt med/p90   compl med/p90 reason med n_tim tim ptok med tim ctok med tok/s med TTFT ms med
ornith-1.5-35b-a3b             2026-11-10 15      0        -/-             -/-                -   108         1016          118      39.8        4574
ornith-1.5-35b-a3b             2026-11-10 16      0        -/-             -/-                -    32         1025          110      39.8        4640
...
ternary-bonsai-2-9b            2026-11-10 13     19     3989/4041         96/199              0  1036         1051          103      69.0        1165
ternary-bonsai-2-9b            2026-11-10 15      0        -/-             -/-                -   729         1088           97      68.8        1195
```

```sh
# command not recorded in evidence file: every lms-cli load and unload line in the 2026-11-09 and 2026-11-10 logs
```
```
...
2026-11-09 00:24:33  UNLOAD  qwen/qwen3.6-35b-a3b
2026-11-09 00:24:34  LOAD    ternary-bonsai-2-2b
2026-11-09 00:31:07  UNLOAD  ternary-bonsai-2-2b
2026-11-10 15:44:27  LOAD    ornith-1.5-35b-a3b                (srv load_model, Ornith-1.5-35B-Q4_K_M.gguf; model loaded 15:44:43)
```

```sh
# command not recorded in evidence file: counts from request bodies, 2026-11-09 and 2026-11-10
```
```
reasoning_effort: "none" in every request body (33546 total)
ttl: no "ttl" key in any request (0)
```

### C. aspen memory and Beszel

```sh
ssh aspen 'date; uptime; sysctl hw.memsize hw.model hw.ncpu; sysctl vm.swapusage; sysctl kern.memorystatus_vm_pressure_level vm.memory_pressure; sysctl iogpu.wired_limit_mb'
```
```
vm.swapusage: total = 13312.00M  used = 12845.06M  free = 466.94M  (encrypted)
kern.memorystatus_vm_pressure_level: 1
vm.memory_pressure: 0
iogpu.wired_limit_mb: 0
```

```sh
ssh aspen 'vm_stat'
```
```
Pages free:                                    41529.
...
Pages wired down:                            2184812.
Pages stored in compressor:                   455181.
Pages occupied by compressor:                 433830.
...
Swapins:                                        6695.
Swapouts:                                     827204.
```

```sh
ssh aspen 'top -l 1 -s 0 -n 15 -o mem | head -30'
```
```
PhysMem: 63G used (33G wired, 6779M compressor), 649M unused.
...
PID    COMMAND          %CPU TIME     #TH  PORTS MEM  PURG  CMPRS
32795  llama-server     0.0  02:20:31 37/13 133   19G  304K  45M
21227  llama-server     0.0  18:44.66 37/13 130   13G  0B    13G
9971   llama-server     0.0  74:52:15 37/13 130   11G  0B    9808M
...
(remaining rows under 40M)
```

```sh
ssh aspen 'memory_pressure -Q 2>&1 | head -20'
```
```
The system has 68719476736 (4194304 pages with a page size of 16384).
System-wide memory free percentage: 37%
```

```sh
ssh aspen 'bash -s' <<'EOF'
log show --start '2026-11-10 00:00:00' --style compact --predicate 'eventMessage CONTAINS[c] "memorystatus" OR eventMessage CONTAINS[c] "jetsam" OR eventMessage CONTAINS[c] "low swap" OR eventMessage CONTAINS[c] "compressor" OR eventMessage CONTAINS[c] "vm-pressure"'
EOF
```
```
(exit 0, 96,843 lines total, mostly multi-line continuation text)
2026-11-10 06:15:38.404 ReportSystemMemory: Process spotlightknowledged.updater [25370] killed by jetsam reason per-process-limit
2026-11-10 06:47:31.678 ReportSystemMemory: Process knowledgeconstructiond [35068] killed by jetsam reason per-process-limit
```

```sh
curl -s http://10.0.2.11:8090/api/collections/systems/records | jq '.items[] | {id, name, status, info}'
```
```
padauk   id 2wad75uny2psf5q  up
aspen    id gm2gxcp79vusb88  up   info: cpu 58.56, mp 81.7, dp 42.06, t 18, la [11.72,10.14,7.09], v 0.21.1
apple    id yn734z0rtuq9m64  up   info: cpu 13.39, mp 74.02, dp 72.77
```

```sh
python3 -I beszel_aspen.py
```
```
10m records today (local EST): 78
Hourly max (local EST) from 10m rollups
hour               n     cpu    cpum      mp   mu GB      mm
...
2026-11-10 14:00   6   13.62   15.61   80.79   51.70   53.87
2026-11-10 15:00   6   34.59   59.42   80.56   51.56   53.39
2026-11-10 16:00   1   58.55   64.63   81.72   52.30   52.59
Overall max today and when
  cpu %: 58.55 at 16:00 local
  mem %: 85.21 at 12:10 local
  mem max GB: 56.73 at 11:40 local
```

```sh
curl -s 'http://10.0.2.11:8090/api/collections/alerts/records?perPage=200' | jq ...
```
The `jq` filter is elided in the evidence file.
```
aspen (gm2gxcp79vusb88):  Status value 0 min 5 (not triggered)
                          Memory value 90 min 10 (not triggered)
                          Disk   value 85 min 10 (not triggered)
                          CPU    value 90 min 15 (not triggered)
apple (yn734z0rtuq9m64):  same four thresholds, all not triggered
```

### D. apple turn latency

```sh
ssh apple 'cat .../runs/current'
cat models.json
```
```
9b-facts-v2-2h-bench-20261110-143743
{"slow": "ornith-1.5-35b-a3b", "escalation": "google/gemma-4-26b-a4b-qat"}
```

```sh
# command not recorded in evidence file (analysis.txt, output of apple/analyse.py)
```
```
== set_models commands
15:44:24 (epoch 1794343464.356) slow=ornith-1.5-35b-a3b escalation=google/gemma-4-26b-a4b-qat <== SWAP

== 4b latency_s per model, before vs after swap
before swap  google/gemma-4-26b-a4b-qat     n=27   median=   3.43  p90=   4.42  max=   6.15
before swap  ternary-bonsai-2-9b            n=1094 median=   2.72  p90=   4.65  max=  10.98
after swap   ornith-1.5-35b-a3b             n=95   median=   7.69  p90=  10.28  max=  42.01
after swap   ternary-bonsai-2-9b            n=1    median=   3.59  p90=   3.59  max=   3.59

== 4b switch vs non-switch (switch = previous completed turn used another model)
all turns   ornith  switch:     n=1    median=  42.01
all turns   ornith  non-switch: n=94   median=   7.69  p90=  10.21  max=  14.91
```

```sh
# command not recorded in evidence file (token fields per model, from the same analysis)
```
```
model     prompt_tokens median   completion_tokens median   sum completion   completion tok/s median
gemma     4306                   122                        3520             36.0
ornith    4780                   120                        12358            15.8
bonsai    4252                   96                         132467           37.1
```

### E. Follow-up (switch window, offload, escalation at 16:10)

```sh
ssh aspen 'date; lms ps'
```
```
Tue Nov 10 16:06:42 EST 2026
IDENTIFIER            MODEL                 STATUS            SIZE      CONTEXT  PARALLEL
ornith-1.5-35b-a3b    ornith-1.5-35b-a3b    PROCESSINGPROMPT  22.62 GB  8192     4        (TTL 1h / 1h)
ternary-bonsai-2-27b  ternary-bonsai-2-27b  IDLE              8.26 GB   65536    4
ternary-bonsai-2-9b   ternary-bonsai-2-9b   IDLE              3.18 GB   32768    4
```

```sh
# command not recorded in evidence file (15:44 window, filtered on the time prefix, aspen logs)
```
```
15:44:15  [google/gemma-4-26b-a4b-qat] Finished streaming response
15:44:27  srv load_model: loading model '.../ornith-ai/Ornith-1.5-35B-A3B-GGUF/Ornith-1.5-35B-Q4_K_M.gguf'
15:44:43  srv load_model: loaded multimodal model, '.../mmproj-Ornith-1.5-35B-BF16.gguf'
15:44:53..15:45:08  ornith prompt processing 4970 tokens in 22.1 s (225 tok/s)
```

```sh
grep -h -n -i -E 'offload|n_gpu_layers|layers to GPU|gpu_layers|n_ctx|n_parallel|kv_unified|n_cpu_moe|cpu_moe|flash_attn|mmap|model buffer size|KV buffer size|compute buffer' *.log | grep -v -E 'data:image|base64' | cut -c1-250 | head -120
```
```
358:   [2026-11-08 19:06:40] srv load_model: initializing, n_slots = 4, n_ctx_slot = 65536, kv_unified = 'true'     (27B, 19:06)
...
6674:  [2026-11-08 22:02:42] ... n_slots = 4, n_ctx_slot = 32768, kv_unified = 'true'                                 (9B)
```

```sh
grep -h -i -E 'gemma' *.log | grep -i -E 'load|unload|jit|evict|ttl' | cut -c1-250 | head -40
```
```
[2026-11-08 23:43:18] [LMSAuthenticator][Endpoint=loadModel] Loading model: google/gemma-4-26b-a4b-qat
[2026-11-08 23:43:18] [LMSAuthenticator][Endpoint=loadModel] Found 1 model(s) for key: google/gemma-4-26b-a4b-qat
[2026-11-08 23:43:25] [LMSAuthenticator][Endpoint=unloadModel] Unloading model: google/gemma-4-26b-a4b-qat
[2026-11-08 23:55:27] [LMSAuthenticator][Endpoint=loadModel] Loading model: google/gemma-4-26b-a4b-qat
[2026-11-08 23:55:27] [LMSAuthenticator][Endpoint=loadModel] Found 1 model(s) for key: google/gemma-4-26b-a4b-qat
[2026-11-08 23:57:47] [LMSAuthenticator][Endpoint=unloadModel] Unloading model: google/gemma-4-26b-a4b-qat
```

```sh
grep -h -E 'JIT|unloadPrevious|Unloading|unloaded' *.log | cut -c1-250 | head -60
```
```
(about 45 lines, from 11-08 17:15 to 11-09 00:31; all are lms-cli unloadModel of bonsai/qwen/gemma,
...
No "JIT" or "unloadPrevious" line exists in 2026-11.
```

```sh
# command not recorded in evidence file (gemma activity per log file, corrected version)
```
```
...
2026-11-10.15.log  15:02:11  Finished streaming response
2026-11-10.16.log  15:41:21  Finished streaming response
2026-11-10.17.log  16:10:39  Running chat completion (first gemma line of this run)
2026-11-10.17.log  16:10:45  Finished streaming response   <- last gemma line
```

```sh
grep -h -E 'ternary-bonsai-2-(9b|27b)' *.log | grep -i -E 'load|loading|loaded' | cut -c1-250 | head -20
```
```
[2026-11-08 19:06:36] Loading model: ternary-bonsai-2-27b              (lms-cli)
...
[2026-11-08 22:02:37] Loading model: ternary-bonsai-2-9b                (lms-cli)
...
[2026-11-08 23:37:27] Unloading model ternary-bonsai-2-27b due to TTL expiration.
(all 2026-11 bonsai loads are on 11-08; none on 11-09 or 11-10)
```

```sh
ssh aspen "ps -axo pid,etime,pcpu,command | grep -i llama-server | grep -v grep | sed -E 's/(--api-key|--api_key)[ =][^ ]+/\1 <REDACTED>/g' | cut -c1-400"   # redacted form; the original unredacted command printed keys
```
```
 9971  01-18:06:01   0.0  llama-server --model /Users/you/.lmstudio/models/prism-ml/Ternary-Bonsai-2-9B-gguf/Ternary-Bonsai-2-9B-Q2_0.gguf --port 49536
21227  01-16:25:13   0.0  llama-server --model /Users/you/.lmstudio/models/prism-ml/Ternary-Bonsai-2-27B-gguf/Ternary-Bonsai-2-27B-Q2_0.gguf --port 52732
32795  24:11         834.2 llama-server --model /Users/you/.lmstudio/models/ornith-ai/Ornith-1.5-35B-A3B-GGUF/Ornith-1.5-35B-Q4_K_M.gguf --port 52379
```

```sh
top -l 1 -s 0 -o mem -n 10 -stats pid,command,mem,cmprs,cpu,time | tail -12
```
```
32795  llama-server   19G   679M   0.0   04:09:30   (ornith, 15:44 load)
21227  llama-server   13G   13G    0.0   18:44.67   (27B)
9971   llama-server   11G   10G    0.0   74:52:15   (9B)
```

```sh
sysctl vm.swapusage
```
```
vm.swapusage: total = 13312.00M  used = 12821.06M  free = 490.94M  (encrypted)
```

```sh
vm_stat; sleep 15; vm_stat
```
```
              sample 1      sample 2      delta (15 s)
Pageins       20945705      20946091      +386
Swapouts      827204        827204        0
Decompressions 25128806     25129375      +569
```

```sh
# command not recorded in evidence file; grep pipeline fragment as written in the evidence file (script maxtok.py)
grep -v data:image | grep 'Received request|"model"|"max_tokens"'
```
```
 hour  model                                    max_tokens  requests
...
   15  ornith-1.5-35b-a3b                             1024  109
   16  ornith-1.5-35b-a3b                             1024  74
```

```sh
ssh apple 'date'
ssh apple 'tail -c 400000 ~/.local/share/pimlo/runs/9b-facts-v2-2h-bench-20261110-143743/events.jsonl'
```
```
Tue Nov 10 16:10:15 EST 2026
15:35:28, 15:36:00, 15:36:39, 15:39:00, 15:41:17, 15:44:09 (escalate), 15:44:24 (command set_models)
16:10:29  escalate -> google/gemma-4-26b-a4b-qat (second fetch)
16:10:03  turn ornith  7.1 s
16:10:11  turn ornith  7.1 s
16:10:20  turn ornith  9.4 s
16:10:28  stuck (unchanged), turn ornith 8.3 s
16:10:29  escalate -> gemma (turn_start escalated=True)
16:10:45  turn gemma  16.4 s  (escalated=True)   <-- gemma turn
16:10:46  turn_start ornith (new llama-server instance, see step 10)
```

```sh
grep -h -E '^\[2026-11-10 16:(0[7-9]|1[0-3])' 2026-11-10.17.log | grep -i -E 'load|unload|jit|ttl|evict|gemma' | ...
```
```
[16:10:39] [google/gemma-4-26b-a4b-qat] Running chat completion on conversation with 3 messages.
...
[16:10:45] [google/gemma-4-26b-a4b-qat] Finished streaming response
[16:10:46] srv load_model: loading model '.../ornith-ai/Ornith-1.5-35B-A3B-GGUF/Ornith-1.5-35B-Q4_K_M.gguf'
[16:10:59] srv load_model: loaded multimodal model, '.../mmproj-Ornith-1.5-35B-BF16.gguf'
```

### F. llama-server flags (16:13)

```sh
ssh aspen "ps -axo pid,etime,pcpu,command | grep -i llama-server | grep -v grep | sed -E 's/(--api-key|--api_key)[ =][^ ]+/\1 <REDACTED>/g'"
```
```
9971  01-18:10:43    0.0 .../llama-server --model .../Ternary-Bonsai-2-9B-Q2_0.gguf ... --ctx-size 32768 --n-gpu-layers 999999 --n-cpu-moe 0 ... --threads 13 --parallel 4 ... --flash-attn on --kv-offload --kv-unified --load-mode mmap+mlock
21227 01-16:29:55    0.0 .../llama-server --model .../Ternary-Bonsai-2-27B-Q2_0.gguf ... --ctx-size 65536 --n-gpu-layers 999999 --n-cpu-moe 0 ... --threads 13 --parallel 4 ... --flash-attn on --kv-offload --kv-unified --load-mode mmap+mlock
37579 02:34       1131.7 .../llama-server --model .../Ornith-1.5-35B-Q4_K_M.gguf ... --ctx-size 8192 --n-gpu-layers 12 --n-cpu-moe 0 ... --threads 13 --parallel 4 ... --flash-attn on --kv-offload --kv-unified --load-mode mmap+mlock --spec-type draft-mtp --spec-draft-n-max 3
```

and the apple turn sequence around the escalation:

```sh
ssh apple 'tail -c 120000 ~/.local/share/pimlo/runs/9b-facts-v2-2h-bench-20261110-143743/events.jsonl' | python3 -c '...print turn_start/turn/stuck/escalate between 16:09:50 and 16:12:30...'
```
```
16:10:20 turn ornith-1.5-35b-a3b latency 9.36 s
16:10:28 stuck (unchanged); turn ornith 8.32 s
16:10:29 escalate; turn_start google/gemma-4-26b-a4b-qat escalated=True
16:10:45 turn google/gemma-4-26b-a4b-qat 16.41 s (prompt 4570, completion 165)
16:10:46 turn_start ornith-1.5-35b-a3b
16:11:20 turn ornith-1.5-35b-a3b 34.61 s (prompt 4755, completion 135)
16:11:28 turn ornith 7.65 s; 16:11:34 6.26 s; 16:11:42 7.74 s; 16:11:50 7.39 s
```
