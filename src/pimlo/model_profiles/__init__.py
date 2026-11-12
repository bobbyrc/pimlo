"""Per-model request settings, kept as data: one JSON file per model id.

Product code never names a model. A model without a profile gets the server's defaults.
The file name is the model id with "/" replaced by "__"; the "model" field holds the exact id.
A profile's optional "load" object holds the fields pimlo sends when it loads the model on LM Studio.
A profile with "provider" (base_url, api_key_env) is a remote model: its calls go to that endpoint,
and its "price" (dollars per million tokens) is the fallback when the endpoint reports no cost.
A profile's optional "system_cache_control" object is sent as the cache_control of the system prompt (prompt caching for providers that need an explicit marker).
"strict_schema": true sends the strict form of the reply schema (for endpoints that enforce only that form).
"""
import json
import math
import re
from pathlib import Path

PROFILE_DIR = Path(__file__).resolve().parent
# Fields the client sets itself; a profile may not replace them.
RESERVED = {"model", "messages", "response_format", "max_tokens", "stream", "stream_options"}
MODES = ("reasoning_off", "reasoning_on")
# The fields LM Studio's POST /api/v1/models/load accepts besides "model" (it refuses any other key with HTTP 400).
LOAD_KEYS = frozenset({"context_length", "eval_batch_size", "flash_attention", "num_experts",
                           "offload_kv_cache_to_gpu"})
KEYS = {"model", "notes", "load", "provider", "price", "system_cache_control", "strict_schema", *MODES}
PROVIDER_KEYS = frozenset({"base_url", "api_key_env"})
PRICE_REQUIRED = frozenset({"input_per_m", "output_per_m"})
PRICE_KEYS = PRICE_REQUIRED | {"cached_input_per_m"}
API_KEY_ENV = re.compile(r"[A-Z][A-Z0-9_]*")


def _check_provider(name: str, provider) -> None:
    if not isinstance(provider, dict) or set(provider) != PROVIDER_KEYS:
        raise ValueError(f"{name}: provider must be an object with exactly base_url and api_key_env")
    base_url, api_key_env = provider["base_url"], provider["api_key_env"]
    if not isinstance(base_url, str) or not base_url.startswith(("http://", "https://")):
        raise ValueError(f'{name}: provider base_url must start with "http://" or "https://"')
    if not isinstance(api_key_env, str) or not API_KEY_ENV.fullmatch(api_key_env):
        raise ValueError(f"{name}: provider api_key_env must match {API_KEY_ENV.pattern}")


def _check_price(name: str, price) -> None:
    if not isinstance(price, dict):
        raise ValueError(f"{name}: price must be an object")
    unknown = set(price) - PRICE_KEYS
    if unknown:
        raise ValueError(f"{name}: price may not set {sorted(unknown)}")
    missing = PRICE_REQUIRED - set(price)
    if missing:
        raise ValueError(f"{name}: price needs {sorted(missing)}")
    for key, value in price.items():
        # bool is an int in Python; NaN and infinity pass JSON parsing, so check finiteness too
        if isinstance(value, bool) or not isinstance(value, (int, float)) or not math.isfinite(value) or value < 0:
            raise ValueError(f"{name}: price {key} must be a number >= 0")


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
        if "load" in data:
            if not isinstance(data["load"], dict):
                raise ValueError(f"{path.name}: load must be an object")
            unknown_load = set(data["load"]) - LOAD_KEYS
            if unknown_load:
                raise ValueError(f"{path.name}: load may not set {sorted(unknown_load)}")
        if "provider" in data:
            _check_provider(path.name, data["provider"])
            if "price" not in data:
                raise ValueError(f"{path.name}: a provider needs a price, so spend can be counted")
            if "load" in data:
                raise ValueError(f"{path.name}: a remote model is never loaded; remove load")
        if "price" in data:
            _check_price(path.name, data["price"])
        if "system_cache_control" in data and (not isinstance(data["system_cache_control"], dict)
                                               or not data["system_cache_control"]):
            raise ValueError(f"{path.name}: system_cache_control must be a non-empty object")
        if "strict_schema" in data and not isinstance(data["strict_schema"], bool):
            raise ValueError(f"{path.name}: strict_schema must be true or false")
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


def load_config(model: str, directory: Path | None = None) -> dict:
    """LM Studio load fields for this exact model id; {} without a profile or without "load"."""
    profile = load_profiles(directory).get(model, {})
    return dict(profile.get("load", {}))


def provider(model: str, directory: Path | None = None) -> dict | None:
    """{"base_url", "api_key_env"} for this exact model id, or None for a local model or no profile."""
    prov = load_profiles(directory).get(model, {}).get("provider")
    return None if prov is None else dict(prov)


def price(model: str, directory: Path | None = None) -> dict:
    """Dollars per million tokens for this exact model id; {} without a profile or without "price"."""
    return dict(load_profiles(directory).get(model, {}).get("price", {}))


def system_cache_control(model: str, directory: Path | None = None) -> dict | None:
    """The cache_control object to put on the system prompt for this exact model id (a provider's prompt
    caching marker, sent verbatim), or None without a profile or without "system_cache_control"."""
    cc = load_profiles(directory).get(model, {}).get("system_cache_control")
    return None if cc is None else dict(cc)


def strict_schema(model: str, directory: Path | None = None) -> bool:
    """True when this model's profile sets "strict_schema": the reply schema is sent in its strict form (every key
    listed, optional ones nullable) with json_schema.strict, which some endpoints need before they enforce a
    schema. False without a profile, or when the profiles cannot be read."""
    try:
        return load_profiles(directory).get(model, {}).get("strict_schema") is True
    except (OSError, ValueError):
        return False


def is_remote(model: str, directory: Path | None = None) -> bool:
    """True when the model has a provider. False when the profiles cannot be read."""
    try:
        return provider(model, directory) is not None
    except (OSError, ValueError):
        return False


def remote_models(directory: Path | None = None) -> list[str]:
    """Sorted ids of the profiles with a provider; [] when the profiles cannot be read."""
    try:
        return sorted(model for model, data in load_profiles(directory).items() if "provider" in data)
    except (OSError, ValueError):
        return []
