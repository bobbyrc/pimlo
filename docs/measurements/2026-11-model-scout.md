# A bigger model for aspen: shortlist (2026-11-10, phase 1: research only)

The owner asked for "a bigger, smarter model that will run on aspen but not take too long", about 15 s a
turn instead of the single digits of Ornith and gemma. Nothing was downloaded or loaded for this page; aspen
was only read (`lms ls`, `lms ps`, `sysctl`, LM Studio's log). Turn times below are **estimates** built from
speeds already measured on aspen plus public benchmarks; phase 2 measures them.

## Answer in short

Roles: the **slow model** plays every turn; the **escalation model** takes over when the bot is stuck twice
in a row and on operator-message turns.

- **Recommendation: Qwen3.8-27B** (Qwen, dense 27B: every weight is used for every token; native vision;
  August 2026), **as the escalation model with Ornith as the slow model**. It is already on aspen as a 4-bit
  GGUF (llama.cpp's file format; 17.6 GB + 0.9 GB vision file), so the first measurement costs no download.
  Its own card puts it far above the previous Qwen generation for screen-driving agent work:
  OSWorld-Verified 84.3 vs 63.9 for Qwen3.6-27B, AndroidWorld 81.9 vs 70.3, BabyVision 65.7 vs 28.9
  (vendor-reported).
- **Speed (estimated): about 14-20 s at today's median reply (about 120 tokens), 26-35 s at a 300-token
  reply.** A dense 27B reads all its 4-bit weights (16-18 GB) for every generated token, so aspen's 307 GB/s
  limits it to about 12-13 tok/s; that, not reading the prompt, is what breaks the 15 s budget on long
  replies. Two things can pull it toward 15 s and both need measuring: the MLX build (Apple's own model
  format and runtime; on aspen it uses the M5 GPU's matrix units to read the prompt faster) and the model's
  built-in multi-token prediction (it drafts several tokens per pass).
- **Memory fits for every pairing of one big model with one partner, not for three models.** Ornith +
  Qwen3.8-27B is about 41 GB of weights against a 55.6 GB GPU cap (the most macOS lets the GPU hold);
  Ornith + gemma + Qwen3.8-27B (about 57 GB) does not fit. So the big model **replaces** gemma as the
  escalation model (or replaces Ornith as the slow model); it is not added as a third.
- No clearly smarter model meets the budget in a usable form. The bigger mixture-of-experts models
  (Qwen3.5-122B-A10B, GLM-4.6V 106B) would be fast enough, but only fit at about 2-3 bits per weight, alone
  on the machine, and are an older generation that scores lower than Qwen3.8-27B on the agent benchmarks.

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

## 1. Models already on aspen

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

## 3. Shortlist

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

## 5. Phase 2 plan (needs approval; measure only while the owner's run is paused or finished)

1. Qwen3.8-27B GGUF (already on aspen): load with full GPU offload and context 16,384 next to Ornith, replay
   about 20 real turns from `last_prompt.json` and history-archive prompts with pimlo's schema and
   `reasoning_effort: "none"`; record prefill and decode from the LM Studio log, whole-call latency, thinking
   tokens, schema validity, and whether llama.cpp starts with MTP drafting.
2. If the GGUF misses 15 s at the median reply: download `lmstudio-community/Qwen3.8-27B-MLX-4bit` (~16 GB)
   and repeat, to measure the `nax` prefill.
3. Optionally Gemma 4 31B MLX the same way.
4. Each kept model needs a profile in `src/pimlo/model_profiles/` (context length, sampling); not part of
   this docs-only stream.

## Not checked / caveats

- Every turn time above is an estimate; none of the shortlisted models except Bonsai 27B has run a pimlo turn.
- MLX `nax` prefill for a dense 27B on the M5 Pro was not found in any public source; 500-800 tok/s is a guess.
- Whether unsloth's UD-Q4_K_XL GGUF carries Qwen3.8's MTP heads, and whether LM Studio's MLX runtime uses
  them, is not known (an MLX draft model `mlx-community/Qwen3.8-27B-MTP-4bit` exists).
- Most public speed figures came from search snippets and community pages, not fetched primary sources.
  The Qwen3.8-27B and Gemma 4 31B benchmark numbers were read from their Hugging Face cards; they are
  vendor-reported and none is a game benchmark.
- Download sizes for Gemma 4 31B MLX (17.5-20 GB) and Qwen3.5-122B-A10B low-bit GGUFs were not verified.

## Commands

```sh
ssh aspen '~/.lmstudio/bin/lms ls --json'                     # downloaded models, format, quant, vision
ssh aspen '~/.lmstudio/bin/lms ps'                            # loaded models
ssh aspen 'ls -la ~/.lmstudio/models/unsloth/*/'              # qwen3.8-27b file sizes
ssh aspen 'cat ~/.lmstudio/.internal/backend-preferences-v1.json'   # selected runtimes
ssh aspen 'f=$(ls -t ~/.lmstudio/server-logs/2026-11/*.log | head -1); grep -h "prompt eval time" "$f" | tail'
```
