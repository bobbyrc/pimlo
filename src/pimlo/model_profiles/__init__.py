"""Per-model request settings, kept as data: one JSON file per model id.

Product code never names a model. A model without a profile gets the server's defaults.
The file name is the model id with "/" replaced by "__"; the "model" field holds the exact id.
"""
import json
from pathlib import Path

PROFILE_DIR = Path(__file__).resolve().parent
# Fields the client sets itself; a profile may not replace them.
RESERVED = {"model", "messages", "response_format", "max_tokens", "stream", "stream_options"}
MODES = ("reasoning_off", "reasoning_on")
KEYS = {"model", "notes", *MODES}


def load_profiles(directory: Path | None = None) -> dict[str, dict]:
    """Every profile in directory, by model id. A bad file raises ValueError naming it."""
    directory = PROFILE_DIR if directory is None else directory
    profiles: dict[str, dict] = {}
    files: dict[str, str] = {}
    for path in sorted(directory.glob("*.json")):
        try:
            data = json.loads(path.read_text())
        except ValueError as e:
            raise ValueError(f"{path.name}: not JSON: {e}") from e
        if not isinstance(data, dict) or not isinstance(data.get("model"), str) or not data["model"]:
            raise ValueError(f'{path.name}: needs a "model" string')
        unknown = set(data) - KEYS
        if unknown:
            raise ValueError(f"{path.name}: unknown keys {sorted(unknown)}")
        for mode in MODES:
            fields = data.get(mode, {})
            if not isinstance(fields, dict):
                raise ValueError(f"{path.name}: {mode} must be an object")
            reserved = set(fields) & RESERVED
            if reserved:
                raise ValueError(f"{path.name}: {mode} may not set {sorted(reserved)}")
        model = data["model"]
        if model in files:
            raise ValueError(f"{path.name} and {files[model]} both describe {model!r}")
        files[model] = path.name
        profiles[model] = data
    return profiles


def request_settings(model: str, reasoning: str, directory: Path | None = None) -> dict:
    """Extra request fields for this exact model id and reasoning mode ("on" or "off"); {} without a profile."""
    profile = load_profiles(directory).get(model, {})
    return dict(profile.get(f"reasoning_{reasoning}", {}))
