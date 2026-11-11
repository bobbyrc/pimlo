# Bonsai 2 27B on aspen (LM Studio)

Status: working end to end (verified from hyperion with `uv run pytest -m aspen -v`: 2 passed).

## Steps done (on aspen, `L=~/.lmstudio/bin/lms`)
1. Engine: `$L runtime ls` selects `llama.cpp-mac-arm64-apple-metal-advsimd@2.68.0` = llama.cpp b12059
   (needs >= b11556 for the Q2_0 format).
2. Download both files into one folder so LM Studio pairs the vision file:
   `~/.lmstudio/models/prism-ml/Ternary-Bonsai-2-27B-gguf/` from
   `https://huggingface.co/prism-ml/Ternary-Bonsai-2-27B-gguf/resolve/main/` :
   `Ternary-Bonsai-2-27B-Q2_0.gguf` (7.6 GB), `Ternary-Bonsai-2-27B-mmproj-Q8_0.gguf` (0.6 GB).
3. Model id reported by LM Studio (vision: true): `ternary-bonsai-2-27b` (= `Settings.planner_model`).
4. Load: `$L load ternary-bonsai-2-27b -c 65536 --identifier ternary-bonsai-2-27b -y`
   (loads in ~4 s, parallel 4). Text check: 17 x 23 -> 391, 27 tok/s, TTFT 1.1 s.
5. Server: already on port 1234, bound to 0.0.0.0, `autoStartOnLaunch: true`
   (`~/.lmstudio/.internal/http-server-config.json`). It already answers 401 without a token.

## API token (auth)
The server returns 401 without a token. The owner creates it in the LM Studio app on aspen
(Developer > Server Settings > API tokens). It goes in `~/.config/pimlo/secrets.env` (mode 600) as
`BONSAI_SERVER_API_KEY=sk-lm-...` on each client machine (hyperion, and any other machine that runs pimlo).
The `lms` CLI cannot create tokens.

## Coming back after an aspen restart
- Per-model default load config (same file the LM Studio GUI writes), so a JIT/auto load uses 65536:
  `~/.lmstudio/.internal/user-concrete-model-default-config/prism-ml/Ternary-Bonsai-2-27B-gguf/Ternary-Bonsai-2-27B-Q2_0.gguf.json`
  containing `{"preset":"","operation":{"fields":[]},"load":{"fields":[{"key":"llm.load.contextLength","value":65536}]}}`.
- Verified without rebooting: unloaded the model, then the first live request JIT-loaded it and `lms ps` showed
  context 65536 (TTL 1 h, from `jitModelTTL`; it reloads the same way after idling out).
- Server: `http-server-config.json` has `autoStartOnLaunch: true`, port 1234, interface 0.0.0.0, JIT loading on.
- NOT verified: that LM Studio itself launches at login (no LaunchAgent/Daemon exists for it; the login-items
  query timed out). Check in LM Studio settings that "Launch on login" is on. The owner will test a reboot.
- pimlo reloads the models its roles use itself when it next starts or switches models; until then the first
  request JIT-loads them.

## Measured (from hyperion over the LAN, image + JSON schema, 313 prompt tokens, 140-262 completion tokens)
- Image round trips: 6.7 s, 5.9 s, 10.0 s.
- Text only (`lms chat` on aspen): 36 tokens, 27 tok/s, first token 1.1 s.
- LM Studio returns no `timings`, so `PlanResult.tokens_per_s` is None (completion tokens / latency gives ~25-30 tok/s).

# Bonsai 2 9B on aspen (LM Studio, GGUF with vision)

The existing `ternary-bonsai-2-9b-mlx` is not used (MLX builds may lack vision); this is the GGUF release.
- Files, in `~/.lmstudio/models/prism-ml/Ternary-Bonsai-2-9B-gguf/` (from `https://huggingface.co/prism-ml/Ternary-Bonsai-2-9B-gguf/resolve/main/`):
  `Ternary-Bonsai-2-9B-Q2_0.gguf` (2.6 GB), `Ternary-Bonsai-2-9B-mmproj-Q8_0.gguf` (0.6 GB).
- Model id: `ternary-bonsai-2-9b` (`lms ls --json` reports vision: true).
- Default load context 32768 via
  `~/.lmstudio/.internal/user-concrete-model-default-config/prism-ml/Ternary-Bonsai-2-9B-gguf/Ternary-Bonsai-2-9B-Q2_0.gguf.json`
  (same format as the 27B file, value 32768). `lms load ternary-bonsai-2-9b --identifier ternary-bonsai-2-9b -y`
  loads in ~4.5 s; `lms ps` shows it (3.18 GB, ctx 32768) alongside the 27B (ctx 65536).
- Vision confirmed: an image request on `tests/fixtures/screen.png` with a JSON-schema answer returned `{"text": "PRESS START"}`
  (239 prompt tokens, so the image was encoded).
- Reasoning off: this server rejects `reasoning_effort: "off"`; it accepts `"none"` (valid: none, minimal, low, medium, high, xhigh).
- Measurements: `docs/measurements/2026-11-bonsai-9b.md`.

# Bonsai 2 4B and 2B on aspen (Experiment 4, fast vision)

Added exactly like the 9B, context 8192 (short prompts, one small image per call).
- Files, each in `~/.lmstudio/models/prism-ml/Ternary-Bonsai-2-<S>-gguf/` from
  `https://huggingface.co/prism-ml/Ternary-Bonsai-2-<S>-gguf/resolve/main/` (`curl -L`), for S = 4B and 2B:
  `Ternary-Bonsai-2-<S>-Q2_0.gguf` (4B 1.2 GB, 2B 0.55 GB) and `Ternary-Bonsai-2-<S>-mmproj-Q8_0.gguf` (0.37 GB each).
- Model ids: `ternary-bonsai-2-4b`, `ternary-bonsai-2-2b` (`lms ls --json`: vision true).
- Default load context 8192 via
  `~/.lmstudio/.internal/user-concrete-model-default-config/prism-ml/Ternary-Bonsai-2-<S>-gguf/Ternary-Bonsai-2-<S>-Q2_0.gguf.json`
  (same format as the 27B file, value 8192).
- Load: `lms load ternary-bonsai-2-<s> -c 8192 --identifier ternary-bonsai-2-<s> -y`; `lms ps` shows both at ctx 8192.
- Measurements: `docs/measurements/2026-11-fast-vision.md`.

# LM Studio log cleanup

LM Studio logs every request to `~/.lmstudio/server-logs/` with the screenshot inline as base64
(~100 MB/day while pimlo runs) and never prunes it. A user LaunchAgent deletes logs older than
7 days, daily at 04:00:

    cp deploy/aspen/com.bcraig.lmstudio-log-cleanup.plist ~/Library/LaunchAgents/
    launchctl bootstrap gui/$(id -u) ~/Library/LaunchAgents/com.bcraig.lmstudio-log-cleanup.plist

Run it now: `launchctl kickstart gui/$(id -u)/com.bcraig.lmstudio-log-cleanup`.
Remove: `launchctl bootout gui/$(id -u)/com.bcraig.lmstudio-log-cleanup` and delete the plist.

# Slow and escalation models: keep both loaded (2026-11-10)

pimlo now loads and unloads these models itself, through LM Studio's REST endpoints `GET /api/v1/models`,
`POST /api/v1/models/load` and `POST /api/v1/models/unload`, at startup and on every model switch, with the
context length from `src/pimlo/model_profiles/`. The `lms` commands below are the fallback, for when pimlo
cannot reach the API or a model must be loaded by hand. pimlo leaves models it did not load alone unless
`PIMLO_LMSTUDIO_UNLOAD_UNKNOWN=1` is set in pimlo's environment on apple. The REST load cannot set GPU offload,
so keep the per-model default configs below; after the first pimlo load of Ornith, check `--n-gpu-layers`
with the command given further down.

Until 2026-11-10 pimlo never loaded or unloaded models. A request that names a model that is not loaded makes LM Studio load it
"just in time" (JIT), and the setting `developer.unloadPreviousJITModelOnLoad` (on) then unloads the previously
JIT-loaded model. With the slow and the escalation model both JIT-loaded, each of the two escalations measured unloaded one and reloaded the other (the next Ornith turn took 34.6 s and 31.9 s instead of 7.7 s), and a JIT load chose its own GPU offload: Ornith got 12 GPU layers while both Bonsai models were resident and 32 after they were unloaded (how LM Studio chooses is not known). Measurements:
`docs/measurements/2026-11-aspen-memory.md`.

Keep the two models the run uses loaded explicitly (an explicit load has no TTL, and the JIT rule only names JIT-loaded models; not tested in isolation), unload everything else, and give both a per-model default config so a JIT reload (after an LM Studio
restart, before the loads below are re-run) gets the same settings. With `L=~/.lmstudio/bin/lms`:

    $L unload ternary-bonsai-2-27b; $L unload ternary-bonsai-2-9b        # models no role uses
    $L load ornith-1.5-35b-a3b --gpu max --context-length 16384 --identifier ornith-1.5-35b-a3b -y
    $L load google/gemma-4-26b-a4b-qat --context-length 16384 --identifier google/gemma-4-26b-a4b-qat -y
    $L ps          # both listed, neither with a TTL

Reloading a model the bot is using fails the one in-flight turn ("Model unloaded by user or API request"); the
reload itself took 5 s. Fit: `lms load <model> ... --estimate-only` estimated 21.97 GiB for Ornith fully offloaded at 8192 (22.24 GiB at 16384, 2026-11-11)
and 20.4 GiB for gemma at 16k; macOS's GPU working-set limit on aspen is 51.8 GiB
(`MTLDevice.recommendedMaxWorkingSetSize`). Check offload with
`ps -axo command | grep llama-server | grep -o -E -- '--model [^ ]+|--n-gpu-layers [0-9]+|--ctx-size [0-9]+'`
(`999999` = all layers; never print the full command line, it contains `--api-key`).

Per-model default configs (the files the LM Studio GUI writes), under
`~/.lmstudio/.internal/user-concrete-model-default-config/`:
- `ornith-ai/Ornith-1.5-35B-A3B-GGUF/Ornith-1.5-35B-Q4_K_M.gguf.json`:
  `{"preset":"","operation":{"fields":[]},"load":{"fields":[{"key":"llm.load.contextLength","value":16384},{"key":"llm.load.llama.acceleration.offloadRatio","value":1}]}}`
  (was 8192 until 2026-11-11. Ornith runs 4 parallel slots that share one KV cache, so the context is the total over all running requests; a live turn is about 5.8k tokens and a second request at 8192 overflowed with "Context size has been exceeded". On aspen this file still says 8192 until it is edited during the next confirmed pause.)
- `google/gemma-4-26b-a4b-qat.json`:
  `{"preset":"","operation":{"fields":[]},"load":{"fields":[{"key":"llm.load.contextLength","value":16384}]}}`
  (was 65536; the largest escalated prompt plus reply across all apple runs was 6,098 tokens.)

NOT verified: that a JIT load honours the `offloadRatio` key (the explicit loads above pass `--gpu max`, which
overrides it). After the next LM Studio restart, check the `--n-gpu-layers` flag before relying on it.

When the owner switches the slow model, pimlo loads the new one and unloads the old one itself; load it by hand
with the same pattern only as a fallback.

# Memory pressure and swap alerts

LM Studio's memory use is wired by design, so Beszel's memory-percent alert (90%) says little on aspen, and
Beszel records no swap or memory-pressure level for it (beszel-agent 0.21.1, the latest release). A user
LaunchAgent runs `aspen-memwatch.sh` every 60 s and posts to ntfy.sh/your-topic when macOS memory pressure reaches
warn or critical, when swap use reaches 8192 MB (clears under 6144 MB), and again when each recovers. Install
(from a checkout on aspen, or scp the two files):

    mkdir -p ~/.local/bin && cp deploy/aspen/aspen-memwatch.sh ~/.local/bin/ && chmod 755 ~/.local/bin/aspen-memwatch.sh
    cp deploy/aspen/com.bcraig.aspen-memwatch.plist ~/Library/LaunchAgents/
    launchctl bootstrap gui/$(id -u) ~/Library/LaunchAgents/com.bcraig.aspen-memwatch.plist

The orchard topic refuses unauthenticated posts (HTTP 403). Put the ntfy access token on aspen as
`NTFY_ACCESS_TOKEN=...` in `~/.config/pimlo/secrets.env` (mode 600), then send one test message:
`~/.local/bin/aspen-memwatch.sh --test` (prints `(ok)` on success). Dry run without posting:
`MEMWATCH_DRY=1 MEMWATCH_PRESSURE=2 MEMWATCH_STATE=$(mktemp -d) ~/.local/bin/aspen-memwatch.sh`. Log:
`~/Library/Logs/aspen-memwatch.log` (one line per alert); state: `~/.local/state/aspen-memwatch/state`.
Remove: `launchctl bootout gui/$(id -u)/com.bcraig.aspen-memwatch` and delete the plist.
