# pimlo
## Setup

`stable-retro` is built from a pinned source commit (the PyPI wheel has no Game Boy core). `uv sync`
needs the Xcode command line tools (`xcode-select --install`); CMake is pulled in automatically. The
first build takes about 3 to 6 minutes (FBNeo, N64 and tests are disabled via
`[tool.uv.extra-build-variables]` in `pyproject.toml`).
