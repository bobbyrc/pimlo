# A bigger model for aspen (2026-11-10)

The owner asked for "a bigger, smarter model that will run on aspen but not take too long", about 15 s a
turn instead of the single digits of Ornith and gemma. Phase 1 (sections 1-4) shortlisted models from public
data and speeds already measured on aspen. Phase 2 (section 0, below) measured two of them on aspen with
real archived turns while the owner's run was paused (22:27-23:05), and then restored aspen.

## Answer in short

Roles: the **slow model** plays every turn; the **escalation model** takes over when the bot is stuck twice
in a row and on operator-message turns.

- **Recommendation: Qwen3.8-27B as the escalation model, in place of gemma, with Ornith staying as the slow
  model.** Measured next to Ornith on 16 archived turns replayed spaced apart, the way escalations come: **14.0 s
  median, 18.0 s p90**, every reply well-formed (section 0.2), no thinking. On back-to-back turns it was 12.4 s median, and alone
  11.5 s. It was already on aspen (a 4-bit GGUF, llama.cpp's file format, 18.5 GB with its vision file), so
  it needs no download.
- **Why it beats the estimate:** LM Studio runs it with multi-token prediction (the model drafts 2-3 tokens
  per pass and checks them in one go; 52-66% of drafts accepted), so it generates at **23 tok/s**, about twice
  the 12 tok/s that phase 1 estimated from memory bandwidth without drafting. Reading the prompt (prefill) runs at about
  300 tok/s, so time to first token is 5.6-7.6 s (median).
- **Smarter, by its own card:** far above the previous Qwen generation on screen-driving agent tests:
  OSWorld-Verified 84.3 vs 63.9 for Qwen3.6-27B, AndroidWorld 81.9 vs 70.3, BabyVision 65.7 vs 28.9
  (vendor-reported). Play quality in pimlo was **not** measured: these runs check speed and reply validity,
  not whether its moves are better.
- **Runner-up: Gemma 4 31B (MLX, 18.4 GB, downloaded):** 15.1 s median / 17.7 s p90 on spaced turns next to
  Ornith, 12.0 s back-to-back. It reads the prompt faster than Qwen on back-to-back turns (ttft 3.8 vs 5.6 s; spaced they are
  even, 7.9 vs 7.6 s) but generates at 15 tok/s with no drafting,
  and the pairing pushed macOS's memory compressor to 5.4 GB and swap up by 0.5 GB; Qwen's pairing left both
  flat.
- **Memory:** a big model fits with **one** partner, not two. Ornith + Qwen3.8-27B left 0.8-4 GB of RAM unused
  with 43 GB wired and no swap growth; Ornith + gemma + a big model (about 57 GB of weights, summed, not loaded) does not fit the 55.6 GB
  GPU cap (the most macOS lets the GPU hold).
- **As the slow model** either big model would mean about 12 s turns, about 5 a minute instead of about 19
  with Ornith; not recommended unless the owner wants fewer, better turns.
- Two findings from the pause are in section 0.4: pimlo no longer owns the reloaded Ornith and gemma
  instances, and `/status` reports `turn_in_flight: true` for the whole of a pause.

## 0. Measurements (phase 2, 2026-11-10 22:27-23:05)

### 0.1 Method

Raw per-turn rows: `docs/measurements/2026-11-model-scout-runs.jsonl` (`run` names the run). `docs/measurements/model_scout_bench.py` replays archived turns from the live run's history
(`pure-ornith-2h-bench-20261110-201030`, segment `turns-20261111-02.jsonl`, copied from apple's archive) and
sends each through pimlo's own `PlannerClient.complete_json`, with the same system brief, user text, 3x
gridded screenshot (`screen.grid_png`), reply schema (`slow_brain.schema`), 1,024-token cap and
`reasoning_effort: "none"` as a live turn. Differences from live: the user text goes as one message (live
splits it into sections), the new models have no sampling profile (LM Studio defaults; Ornith and gemma 26B used their profiles), and the prompts are
ordinary turn prompts rather than stuck-escalation prompts (same size). "Back-to-back" replays 21 consecutive
turns; "spaced" replays every 50th turn (17 turns), so the server cannot reuse the previous prompt, as for
real escalations, which come minutes apart. The first turn of each run is a warm-up and is left out. Memory
was read with `sysctl vm.swapusage`, `top` and `kern.memorystatus_vm_pressure_level` before and after each run
(every 5 s during the first Qwen run). Calls were sequential; nothing else used aspen.

Calibration: Ornith on the same replay took 3.39 s median against 2.59 s live (`2026-11-aspen-memory.md`),
so the replay is about 0.8 s slower than live, probably from the single user message (less prompt reuse).

### 0.2 Results

All runs: 0 errors, every reply parsed as a JSON object with exactly the schema's top-level keys (the
  script checks only that; LM Studio enforces the full schema as a grammar), 0 thinking characters, 0 replies
  cut off at the token cap. The `run` field in the raw rows is the name of the `--out` file of that run.
Latency is the whole model call as pimlo sees it; ttft is the time to the first streamed token.

| Model | Partner loaded | Turns | Latency median / p90 | ttft median / p90 | Reply tokens (median) | Generation tok/s (median) |
|---|---|---|---|---|---|---|
| Ornith 35B-A3B (baseline) | none | back-to-back, 20 | 3.39 / 4.23 s | 1.55 / 2.11 s | 140 | 79.5 |
| **Qwen3.8-27B GGUF** | Ornith | back-to-back, 20 | **12.42 / 16.25 s** | 5.63 / 8.68 s | 129 | 23.4 |
| **Qwen3.8-27B GGUF** | Ornith | **spaced, 16** | **14.02 / 17.97 s** | 7.55 / 10.71 s | 143 | 23.8 |
| Qwen3.8-27B GGUF | none | back-to-back, 20 | 11.52 / 15.74 s | 5.65 / 8.68 s | 134 | 23.3 |
| Gemma 4 31B MLX | Ornith | back-to-back, 20 | 11.97 / 16.31 s | 3.77 / 9.12 s | 110 | 15.0 |
| Gemma 4 31B MLX | Ornith | spaced, 16 | 15.12 / 17.72 s | 7.92 / 11.06 s | 111 | 14.9 |
| Gemma 4 31B MLX | none | back-to-back, 20 | 11.58 / 15.82 s | 3.73 / 8.87 s | 108 | 15.0 |
| gemma 4 26B-A4B (today's escalation) | Ornith | spaced, 16 | 3.11 / 3.88 s | 1.60 / 2.10 s | 114 | 76.0 |

From LM Studio's log (Qwen3.8-27B): prefill 288-324 tok/s; spaced turns processed 1,644-3,424 fresh prompt
tokens (median about 2,200), back-to-back turns about 1,530-1,600; draft acceptance 0.52-0.66, 2.6-3.0 tokens
per drafting step. At a 300-token reply Qwen would take about 13 s to generate plus 6-8 s ttft, about
19-21 s; Gemma 4 31B about 20 s plus 4-8 s.

The Qwen3.8-27B MLX build was **not** downloaded: under the agreed rule it was needed only if the GGUF missed
a 15 s median, and the GGUF met it (14.0 s spaced).

### 0.3 Memory

| Loaded | RAM used / wired / unused | Swap used | Compressor | Pressure level |
|---|---|---|---|---|
| Ornith alone (start) | 56 / 22 / 7.5 GB | 608 MB | 0.3 GB | 1 (normal) |
| Ornith + Qwen3.8-27B | 59-63 / 43 / 0.8-4.0 GB | 584-592 MB, flat (54 samples in the first run) | 0.3 GB | 1 throughout |
| Qwen3.8-27B alone | 51 / 18-23 / 12 GB | 584 MB | 0.2 GB | 1 |
| Ornith + Gemma 4 31B | 60-63 / 39-43 / 0.6-3.9 GB | 584 → 1,069 MB | 1.3 → 5.4 GB | 1 |
| Gemma 4 31B alone | 52 / 22 / 11 GB | 666 MB | 0.8 GB | 1 |
| Restored: Ornith + gemma 26B | 59 / 38 / 4.4 GB | 514 MB | 0.5 GB | 1 |

Loads with `lms load <model> --context-length 16384 --gpu max -y` took 5 s (Qwen GGUF) and 9 s (Gemma 4 31B).
llama-server ran both GGUF models with all layers on the GPU (`--n-gpu-layers 999999`) and MTP drafting
(`--spec-type draft-mtp`).

### 0.4 State after the measurements, and two findings

- **Restored** at 23:02-23:05: `ornith-1.5-35b-a3b` (context 8192, all layers on the GPU, MTP drafting:
  "creating MTP draft context" in the log at 23:02:45; 79.3 tok/s in a 6-turn check, as before) and
  `google/gemma-4-26b-a4b-qat` (context 16384); nothing else loaded; swap 514 MB. Gemma 4 31B MLX stays on
  disk (18.4 GB).
- **pimlo no longer owns the two loaded instances.** They were reloaded with `lms load`, so they are not in
  apple's `~/.local/share/pimlo/lmstudio_loaded.json`. pimlo never loads a model that is already loaded, so
  play is unaffected, but on a later model switch it will **not** unload them (it only unloads instances it
  loaded itself) unless `PIMLO_LMSTUDIO_UNLOAD_UNKNOWN=1` is set. A pimlo restart does not change this. If a
  switch should free their memory, unload them by hand first, or let pimlo load them again from scratch.
- **`/status` shows `turn_in_flight: true` for the whole of a pause.** The pause came during a turn
  (apple's `runs/pure-ornith-2h-bench-20261110-201030/events.jsonl`: `turn_start` at 22:26:47.29, `paused`
  0.15 s later). While paused, `Bot.step` returns before it collects a
  finished turn (`src/pimlo/bot.py`, the `if self._paused: return` before `_finish_turn`), so `_turn_future`
  stays set and the flag stays true although aspen was idle (`lms ps`: both models IDLE). The flag cannot be
  used to tell "the last turn has finished" during a pause; LM Studio's status can.


## Terms

- **Dense vs mixture-of-experts (MoE):** a dense model uses all its weights for every token. An MoE model has
  many "expert" blocks and uses only a few per token; Ornith has 35B weights but **3B active** per token, which
  is why it generates at 76 tok/s. Generation speed follows the bytes of *active* weights read per token.
- **Prefill / prompt processing:** reading the prompt before the first reply token. It is compute-bound, so it
  scales with active parameters and with the GPU's matrix hardware. **Decode / generation:** producing reply
  tokens one at a time; memory-bandwidth-bound.
- **Prefix cache:** the server keeps the processed prompt and reuses the shared start of the next one. For the
  Qwen3.5-and-later "hybrid" models (Bonsai, Ornith, Qwen3.8) llama.cpp appears to reuse only up to the end
  of the system prompt (inferred from probes in `2026-11-turn-speed.md`, "Why only the system prompt is
  reused"), about 1,600 tokens, so most of the user message is processed fresh every turn.
- **LM Studio** is the model server on aspen. It runs GGUF files on **llama.cpp** and MLX models on Apple's
  **MLX** runtime.
- **Ternary:** weights limited to -1, 0 and +1 (PrismML's Bonsai models), stored at about 2 bits.
- **GPU cap:** macOS lets the GPU hold at most `recommendedMaxWorkingSetSize` of memory; on aspen that is
  51.8 GiB (55.6 GB), measured in `2026-11-aspen-memory.md`. Raising it (`sysctl iogpu.wired_limit_mb`) is a
  sudo change and needs the owner.
- **MTP (multi-token prediction):** extra prediction heads trained with the model; the server drafts a few
  tokens ahead and checks them in one pass. Ornith already runs this way (`--spec-type draft-mtp`).

## 1. Models already on aspen (phase 1)

`ssh aspen '~/.lmstudio/bin/lms ls --json'` (sizes are on-disk bytes; all list `vision: true`):

| Model key | Params | Type | Format, quant | Size | Notes |
|---|---|---|---|---|---|
| `ornith-1.5-35b-a3b` | 35B, 3B active | MoE (qwen35moe) | GGUF Q4_K_M | 22.6 GB | slow model in the live run; loaded |
| `google/gemma-4-26b-a4b-qat` | 25.2B, 3.8B active | MoE | MLX 4-bit | 15.6 GB | escalation model; loaded |
| `qwen/qwen3.6-35b-a3b` | 35B, 3B active | MoE | MLX 4-bit | 20.4 GB | same class as Ornith; not bigger |
| `qwen3.8-27b` | 27B | dense hybrid (qwen35) | GGUF UD-Q4_K_XL (unsloth) | 18.5 GB (17.6 GB weights + 0.9 GB vision) | **candidate** |
| `qwen3.8-27b-turbo-fable-cold-fusion-…-mtp` | 27B | dense | GGUF Q4_K_M (DavidAU merge) | 20.3 GB | community merge ("uncensored"), no benchmarks; excluded |
| `ternary-bonsai-2-27b` | 27B | dense, ternary Qwen3.8 27B | GGUF Q2_0 | 8.3 GB | measured as escalation, 17.8 s median turn |
| `ternary-bonsai-2-9b` | 9B | dense | GGUF Q2_0 | 3.2 GB | the old slow model |

Runtimes selected in LM Studio (`~/.lmstudio/.internal/backend-preferences-v1.json`): llama.cpp 2.68.0 for
GGUF and `mlx-llm-mac-arm64-apple-metal-nax-advsimd` 1.13.1 for MLX. The `nax` build is the one that uses the
M5 GPU's neural accelerators.

## 2. Speed inputs

Measured on aspen (M5 Pro, 20-core GPU, 307 GB/s, 64 GB):

| Model | Active weights read per token | Prefill | Decode | Source |
|---|---|---|---|---|
| Ornith 35B-A3B Q4_K_M, all layers on GPU | ~3B at 4.8 bits | 1,080-1,330 tok/s (1,000-3,400 fresh tokens a turn) | 75.6 tok/s median | LM Studio log 2026-11-10 22:06; `2026-11-aspen-memory.md` |
| Bonsai 2 27B (dense Qwen3.8 27B, ternary, 8.3 GB) | 27B at ~2 bits | 336 tok/s | 25.5 tok/s | `2026-11-turn-speed.md` |
| Bonsai 2 9B | 9B at ~2 bits | ~1,100 tok/s (3,885 tokens in 3.53 s) | 68 tok/s | `2026-11-turn-speed.md` |

Public figures (not aspen):

- M5 Pro: 307 GB/s; M5 Max: 460 or 614 GB/s; each M5 GPU core has a neural accelerator, which speeds up
  prefill, not decode ([Apple specs](https://support.apple.com/en-us/126319),
  [Apple ML research](https://machinelearning.apple.com/research/exploring-llms-mlx-m5)).
- Apple, MLX on the base M5 vs M4 at a 4,096-token prompt: prefill 3.3-4.1x faster (Qwen3-14B 4-bit 4.06x,
  Qwen3-30B-A3B 3.52x); decode 1.19-1.27x faster (same source).
- M5 Max, llama.cpp, Qwen3.5-27B Q4_K_M: prefill 439 tok/s (512 tokens), decode 24.3 tok/s (Reddit
  llama-bench post, search snippet only; GPU core count not stated).

How the estimates are made:

- **Decode** = 0.69 x 307 GB/s / bytes of active weights. 0.69 is Bonsai 27B's measured efficiency on aspen
  (25.5 tok/s against a 37 tok/s ceiling for 8.3 GB). For a 17.6 GB dense 27B that gives about 12 tok/s, for
  a 16 GB MLX build about 13 tok/s. Cross-check: the M5 Max's 24.3 tok/s scaled to 307 GB/s is 12-16 tok/s.
- **Prefill, llama.cpp:** 336 tok/s, Bonsai 27B's measured rate (same 27B architecture; prefill is compute,
  not weight bytes). **Prefill, MLX `nax`:** 500-800 tok/s, an unmeasured guess from Apple's 3.3-4.1x M5
  speed-up; the biggest uncertainty on this page.
- **Fresh prompt per turn:** 3,300 tokens: Ornith's median prompt of 4,780 tokens (including about 260 image
  tokens for the 480 x 432 screenshot at 28 px per token) less the roughly 1,600-token system prompt that is
  reused. Ornith's log shows 1,000-3,400 fresh tokens a turn, so 3,300 is near the high end. Plus about 0.5 s
  for the vision encoder (guess).
- **Reply:** the task's 300 tokens, and today's median of about 120 for Ornith and gemma
  (`2026-11-aspen-memory.md`: 116-122).
- **MTP:** if the 4-bit build carries the MTP heads and LM Studio uses them, assume 1.6x decode (guess;
  Ornith's gain from MTP was never measured).

## 3. Shortlist (phase 1 estimates)

Turn time = prefill + vision encode + decode, model call only (pimlo adds about 0.6 s for the presses and
the wait for the screen to settle). All estimates except the measured Bonsai figure.

| # | Model | Format, download | Prefill (3,300 tok) | Decode | Turn, 120-token reply | Turn, 300-token reply | Quality signals (vendor cards) |
|---|---|---|---|---|---|---|---|
| 1 | **Qwen3.8-27B**, GGUF on aspen | UD-Q4_K_XL, **no download** | 9.8 s at 336 tok/s | ~12 tok/s; ~19 with MTP | **~20 s**; ~17 s with MTP | ~35 s; ~26 s with MTP | OSWorld-Verified 84.3, AndroidWorld 81.9, BabyVision 65.7, MathVision 90.0, RealWorldQA 85.9 ([card](https://huggingface.co/Qwen/Qwen3.8-27B)) |
| 1b | **Qwen3.8-27B**, MLX | `lmstudio-community/Qwen3.8-27B-MLX-4bit`, ~16 GB | 4.1-6.6 s | ~13 tok/s (MTP in MLX: not known) | **~14-16 s** | ~28-30 s | as above |
| 2 | **Gemma 4 31B** (Google, dense 30.7B) | MLX 4-bit, ~17.5-20 GB | 4.1-6.6 s if fully fresh; less if gemma's MLX prefix cache works for it as for the 26B (gemma's time to first token is 0.05-2.4 s today) | ~11-12 tok/s | ~12-18 s | ~27-33 s | MMMU-Pro 76.9 vs 73.8 for our 26B-A4B; tau2 76.9 vs 68.2 ([card](https://huggingface.co/google/gemma-4-31B-it)) |
| 3 | **Bonsai 2 27B** (control) | GGUF Q2_0 on aspen, no download | 336 tok/s (measured) | 25.5 tok/s (measured) | **17.8 s median, measured** over 80 escalations (their reply lengths were not recorded) | ~22 s | ternary Qwen3.8 27B; quality vs 4-bit not measured |
| 4 | Qwen3.5-122B-A10B (stretch, not recommended) | GGUF at about 2.5-3 bits, ~40-47 GB (size not verified) | ~6-7.5 s at a guessed 450-550 tok/s | ~30-40 tok/s (10B active) | ~10-12 s | ~15-18 s | OSWorld-Verified 58.0, MMMU 83.9, BFCL-V4 72.2 at full precision ([card](https://huggingface.co/Qwen/Qwen3.5-122B-A10B)); a 2-3 bit quant loses some of that |

Thinking switch: the Qwen3.5-and-later templates turn thinking off with `enable_thinking: false`; LM Studio
already honours pimlo's `reasoning_effort: "none"` for Bonsai (same template family). For Ornith it was sent
in all 33,546 logged requests and completion tokens fit the reply JSON, so there is no sign of hidden
thinking, but LM Studio never logged an Ornith response, so it was not verified. Gemma 4 31B uses the same switch as the 26B already in use (when
off it still emits an empty thought block, as the 26B does). Structured JSON output works today in both
runtimes (llama.cpp for Ornith, MLX for gemma). All three must be confirmed per model in phase 2.

Why each is on or off the list:

- **Qwen3.8-27B** is the newest generation available and the clear step up on agent and screen benchmarks.
  It is the model the Bonsai 27B was made from, so the Bonsai turns already show the 27B's prompt and schema
  behaviour, at lower precision.
- **Gemma 4 31B** is the same family as the escalation model (same prompts, same thinking switch, same MLX
  path) and a modest step up; a good second if Qwen3.8 misbehaves.
- **Bonsai 2 27B** is the cheap control: the only "bigger" model with a measured turn time, in 8.3 GB.
- **Qwen3.5-122B-A10B** is the only fit that is both bigger and fast enough at 300 tokens, but only alone with
  the 3.2 GB Bonsai 9B as escalation: 43-50 GB of weights on a 64 GB machine leaves macOS 14-21 GB before
  context caches, and only 6-13 GB of the 55.6 GB GPU cap. It
  is the February 2026 generation and scores below Qwen3.8-27B on OSWorld (58.0 vs 84.3) before quantisation.
- **Excluded:** Qwen3.6-27B (superseded by Qwen3.8-27B, same speed); Qwen3.6-35B-A3B (same class as Ornith);
  the DavidAU Qwen3.8 merge (no benchmarks, "uncensored" merge); GLM-4.6V 106B and Llama 4 Scout 109B (fit
  only at 2-3 bits, alone; Scout is April 2025); InternVL3.5-38B (older and slower, 38B dense); Magistral
  Small 2509 (thinking on by default); Mistral Small 3.2, Gemma 3 27B (older generation); small models
  (GLM-4.6V-Flash, MiniCPM-V 4.5, Nemotron Nano 12B VL, Kimi-VL-A3B) are not bigger than what runs today.

## 4. Memory per pairing

GPU cap 55.6 GB. Weights include the vision file. The context cache is small at pimlo's sizes (Ornith 8,192,
gemma 16,384; the hybrid models keep most layers as a fixed-size state), about 1-3 GB per model (estimate).

| Slow model | Escalation model | Weights | Fits on the GPU | Notes |
|---|---|---|---|---|
| Ornith | **Qwen3.8-27B GGUF** | 22.6 + 18.5 = 41.1 GB | yes, ~9-12 GB spare after caches | recommended; gemma unloaded |
| Ornith | Qwen3.8-27B MLX | 22.6 + ~16 = ~38.6 GB | yes | |
| gemma | Qwen3.8-27B (either) | 15.6 + 16-18.5 = ~32-34 GB | yes | if Ornith is retired |
| Qwen3.8-27B | gemma | ~32-34 GB | yes | big model as the slow model |
| Qwen3.8-27B | none | 16-18.5 GB | yes | |
| Ornith | Gemma 4 31B MLX | 22.6 + ~18-20 = ~41-43 GB | yes | |
| Ornith | Bonsai 2 27B | 22.6 + 8.3 = 30.9 GB | yes | could stay loaded beside gemma (46.5 GB) |
| Qwen3.5-122B-A10B 2-3 bit | Bonsai 2 9B | ~43-50 GB | barely; nothing else loaded | stretch |
| Ornith | gemma **and** Qwen3.8-27B | ~57 GB | **no** | three models do not fit |

Turn rate: escalations are rare (stuck twice in a row, and operator turns), so a 15-25 s escalation costs
little. As the slow model, a 20 s turn would mean about 3 turns a minute instead of about 19 with Ornith
(`2026-11-aspen-memory.md`: about 190 per 10 minutes).

## 5. Phase 1 estimate vs phase 2 measurement

| Model, partner Ornith | Estimated (120-token reply) | Measured, spaced turns (median reply 111-143) | What the estimate got wrong |
|---|---|---|---|
| Qwen3.8-27B GGUF | ~20 s (~17 s with MTP) | 14.0 s | MTP doubled generation (23 tok/s, not 12); fewer fresh prompt tokens (about 2,200, not 3,300); prefill 300 tok/s, not 336 |
| Gemma 4 31B MLX | ~12-18 s | 15.1 s | generation 15 tok/s, slightly above the 11-12 estimate |

## Next steps (not done in this stream)

1. Add a profile `src/pimlo/model_profiles/qwen3.8-27b.json`: `load.context_length` 16384, and the
   non-thinking sampling Qwen recommends for this family (the Bonsai 2 profiles already use temperature 0.7,
   top_p 0.8, top_k 20, presence_penalty 1.5). These runs used LM Studio's default sampling.
2. Switch the escalation model to `qwen3.8-27b` on the admin page; pimlo then loads it and unloads gemma, but
   only if pimlo owns gemma's instance (section 0.4).
3. Judge play quality on a live run (escalated turns that get the bot unstuck), which these replays do not
   measure.

## Not checked / caveats

- Play quality was not measured; only speed, top-level reply keys and thinking.
- Memory readings were taken by hand with the commands in 0.1 and copied into 0.3; they are not in the raw rows.
- The replays used ordinary turn prompts, not stuck-escalation or operator prompts (same size), the user text
  as one message, and default sampling for the new models; the Ornith calibration says the replay is about
  0.8 s slower than live.
- Spaced runs had 16 turns after the warm-up (the coordinator asked for at least 15); p90 from 16 values is the
  second-largest value.
- Phase 1 estimates (sections 2-4) are kept as written for comparison; section 0 supersedes them.
- MLX `nax` prefill for a dense 27B was not measured (the Qwen MLX build was not downloaded). Gemma 4 31B's
  MLX ttft (3.7 s back-to-back) suggests it is faster than llama.cpp's 300 tok/s.
- Most public speed figures came from search snippets and community pages, not fetched primary sources.
  The Qwen3.8-27B and Gemma 4 31B benchmark numbers were read from their Hugging Face cards; they are
  vendor-reported and none is a game benchmark.
- Download size for Qwen3.5-122B-A10B low-bit GGUFs was not verified.

## Commands

```sh
ssh aspen '~/.lmstudio/bin/lms ls --json'                     # downloaded models, format, quant, vision
ssh aspen '~/.lmstudio/bin/lms ps'                            # loaded models
ssh aspen 'cat ~/.lmstudio/.internal/backend-preferences-v1.json'   # selected runtimes
ssh aspen 'f=$(ls -t ~/.lmstudio/server-logs/2026-11/*.log | head -1); grep -h -E "prompt eval time|draft acceptance" "$f" | tail'

# phase 2 (only while the run is paused): load a candidate, then replay archived turns
ssh aspen '~/.lmstudio/bin/lms load qwen3.8-27b --context-length 16384 --gpu max -y'
scp apple:/Volumes/Data/pimlo/history/pure-ornith-2h-bench-20261110-201030/turns-20261111-02.jsonl.gz HIST/
uv run python docs/measurements/model_scout_bench.py HIST --segment turns-20261111-02.jsonl \
    --model qwen3.8-27b --n 21 --skip 100 --out r1.jsonl                 # back-to-back
uv run python docs/measurements/model_scout_bench.py HIST --segment turns-20261111-02.jsonl \
    --model qwen3.8-27b --n 17 --skip 5 --stride 50 --out r1b.jsonl      # spaced, like escalations
uv run python docs/measurements/model_scout_bench.py --summary r1.jsonl
```
