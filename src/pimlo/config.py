import os
from collections.abc import Mapping
from dataclasses import dataclass, field
from pathlib import Path

DEFAULT_DATA_DIR = Path("~/.local/share/pimlo").expanduser()
DEFAULT_SECRETS_PATH = Path("~/.config/pimlo/secrets.env").expanduser()


@dataclass(frozen=True)
class Settings:
    game: str = "PokemonRed-GameBoy"
    data_dir: Path = DEFAULT_DATA_DIR
    rom_path: Path = DEFAULT_DATA_DIR / "roms/pokemon_red.gb"
    planner_url: str = "http://aspen.local.example.com:1234"
    slow_model: str = "ternary-bonsai-2-9b"
    escalation_model: str = "google/gemma-4-26b-a4b-qat"  # set by the owner (AGENTS.md rule 7)
    planner_timeout_s: float = 180.0
    laya_bundle: str = "aac6fef/laya-multilingual-coreml-ane"
    admin_hosts: tuple[str, ...] = ()
    history_dir: Path | None = None
    bonsai_server_api_key: str | None = field(default=None, repr=False)
    twitch_stream_key: str | None = field(default=None, repr=False)
    lmstudio_unload_unknown: bool = False  # owner opt-in: also unload LM Studio models pimlo did not load (default off)
    lmstudio_label: str = ""  # the admin model picker's name for the local LM Studio group; "" = the planner URL's host


def _read_secrets(path: Path) -> dict[str, str]:
    if not path.exists():
        return {}
    values = {}
    for line in path.read_text().splitlines():
        line = line.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        key, _, value = line.partition("=")
        values[key.strip()] = value
    return values


def secret(name: str, env: Mapping[str, str] | None = None, secrets_path: Path | None = None) -> str | None:
    """The environment variable first, then the secrets file; None when both are empty or missing."""
    env = os.environ if env is None else env
    path = DEFAULT_SECRETS_PATH if secrets_path is None else secrets_path  # read at call time
    value = (env.get(name) or _read_secrets(path).get(name) or "").strip()
    return value or None


def load_settings(
    env: Mapping[str, str] = os.environ,
    secrets_path: Path | None = None,
) -> Settings:
    data_dir = Path(env.get("PIMLO_DATA_DIR", DEFAULT_DATA_DIR)).expanduser()
    return Settings(
        game=env.get("PIMLO_GAME", Settings.game),
        data_dir=data_dir,
        rom_path=Path(env.get("PIMLO_ROM_PATH", data_dir / "roms/pokemon_red.gb")).expanduser(),
        planner_url=env.get("PIMLO_PLANNER_URL", Settings.planner_url),
        slow_model=env.get("PIMLO_SLOW_MODEL", Settings.slow_model),
        escalation_model=env.get("PIMLO_ESCALATION_MODEL", Settings.escalation_model),
        planner_timeout_s=float(env.get("PIMLO_PLANNER_TIMEOUT_S", Settings.planner_timeout_s)),
        laya_bundle=env.get("PIMLO_LAYA_BUNDLE", Settings.laya_bundle),
        admin_hosts=tuple(
            h.strip().lower() for h in env.get("PIMLO_ADMIN_HOSTS", "").split(",") if h.strip()
        ),
        history_dir=Path(env["PIMLO_HISTORY_DIR"].strip()).expanduser()
        if env.get("PIMLO_HISTORY_DIR", "").strip() else None,
        bonsai_server_api_key=secret("BONSAI_SERVER_API_KEY", env, secrets_path),
        twitch_stream_key=secret("TWITCH_STREAM_KEY", env, secrets_path),
        lmstudio_unload_unknown=env.get("PIMLO_LMSTUDIO_UNLOAD_UNKNOWN", "").strip().lower() in {"1", "true", "yes", "on"},
        lmstudio_label=env.get("PIMLO_LMSTUDIO_LABEL", "").strip(),
    )
