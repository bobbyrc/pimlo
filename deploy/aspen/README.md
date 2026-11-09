# Bonsai 2 27B on aspen (LM Studio)

Status: model installed and verified; API token for the LAN endpoint NOT yet created (see below).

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

## Open
- API token: LM Studio keeps tokens (hashed) in `~/.lmstudio/.internal/permissions-store.json`; the CLI has no
  command to create one. Create it in the LM Studio app (Developer > Server Settings > API tokens), then put it
  in `~/.config/pimlo/secrets.env` as `BONSAI_SERVER_API_KEY=sk-lm-...` (mode 600) on hyperion and aspen.
- Reboot survival: depends on LM Studio launching at login on aspen (not verified); JIT loading is enabled so
  the model reloads on first request, but then at the default context, not 65536.
- Image check and latency/tokens-per-second numbers over HTTP: pending the token.
