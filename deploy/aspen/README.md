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
