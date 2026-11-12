"""Per-model request settings, kept as data: one JSON file per model id.

Product code never names a model. A model without a profile gets the server's defaults.
The file name is the model id with "/" replaced by "__"; the "model" field holds the exact id.
A profile's optional "load" object holds the fields pimlo sends when it loads the model on LM Studio.
A model is remote when it has a provider: a file in providers/<id>.json holding base_url, secret_env, auth and an
optional price (the fallback when the endpoint reports no cost). A profile names its provider with "provider": "<id>".
A provider with "list_models": true also serves any id "<id>/<upstream id>" that has no profile.
A profile's optional "system_cache_control" object is sent as the cache_control of the system prompt (prompt caching for providers that need an explicit marker).
"strict_schema": true sends the strict form of the reply schema (for endpoints that enforce only that form).
"compact_schema": true sends the compact reply schema (one notebook-op object, no anyOf of ops) for grammar engines with an anyOf limit. A provider may set strict_schema or compact_schema as the default for its models; a profile's own value wins.
"not_working": true marks a model known not to work yet (its notes say why); requests are not changed by it.
"""
import copy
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
KEYS = {"model", "notes", "load", "provider", "price", "system_cache_control", "strict_schema", "compact_schema",
        "not_working", *MODES}
PROVIDER_FIELDS = frozenset({"label", "base_url", "secret_env", "auth", "price", "list_models", "exclude", "notes",
                             "strict_schema", "compact_schema"})
PROVIDER_REQUIRED = frozenset({"label", "base_url", "secret_env"})
AUTH_METHODS = ("bearer", "basic")
PROVIDER_ID = re.compile(r"[a-z0-9][a-z0-9-]*")
PRICE_REQUIRED = frozenset({"input_per_m", "output_per_m"})
PRICE_KEYS = PRICE_REQUIRED | {"cached_input_per_m"}
API_KEY_ENV = re.compile(r"[A-Z][A-Z0-9_]*")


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


def _check_exclude(name: str, exclude) -> None:
    if not isinstance(exclude, list):
        raise ValueError(f"{name}: exclude must be a list")
    for i, rule in enumerate(exclude):
        if not isinstance(rule, dict) or set(rule) - {"field", "equals", "contains"}:
            raise ValueError(f"{name}: exclude rule {i} may only set field and one of equals or contains")
        if not isinstance(rule.get("field"), str) or not rule["field"]:
            raise ValueError(f"{name}: exclude rule {i} needs a non-empty field")
        if "equals" in rule and "contains" in rule:
            raise ValueError(f"{name}: exclude rule {i} sets both equals and contains")
        if "equals" not in rule and "contains" not in rule:
            raise ValueError(f"{name}: exclude rule {i} needs equals or contains")
        if "contains" in rule:
            if not isinstance(rule["contains"], str):
                raise ValueError(f"{name}: exclude rule {i} contains must be a string")
        elif rule["equals"] is not None and not isinstance(rule["equals"], (str, bool, int, float)):
            raise ValueError(f"{name}: exclude rule {i} equals must be a string, number, boolean or null")


def load_providers(directory: Path | None = None) -> dict[str, dict]:
    """Every provider in directory/providers, by id (the file name). A bad file raises ValueError naming it."""
    directory = PROFILE_DIR if directory is None else directory
    folder = directory / "providers"
    if not folder.is_dir():
        return {}
    providers: dict[str, dict] = {}
    for path in sorted(folder.glob("*.json")):
        pid = path.stem
        if not PROVIDER_ID.fullmatch(pid):
            raise ValueError(f"{path.name}: provider id must match {PROVIDER_ID.pattern}")
        try:
            data = json.loads(path.read_text())
        except ValueError as e:
            raise ValueError(f"{path.name}: not JSON: {e}") from e
        if not isinstance(data, dict):
            raise ValueError(f"{path.name}: a provider must be a JSON object")
        unknown = set(data) - PROVIDER_FIELDS
        if unknown:
            raise ValueError(f"{path.name}: unknown keys {sorted(unknown)}")
        missing = PROVIDER_REQUIRED - set(data)
        if missing:
            raise ValueError(f"{path.name}: needs {sorted(missing)}")
        if not isinstance(data["label"], str) or not data["label"]:
            raise ValueError(f"{path.name}: label must be a non-empty string")
        base_url = data["base_url"]
        if not isinstance(base_url, str) or not base_url.startswith(("http://", "https://")):
            raise ValueError(f'{path.name}: base_url must start with "http://" or "https://"')
        secret_env = data["secret_env"]
        if not isinstance(secret_env, str) or not API_KEY_ENV.fullmatch(secret_env):
            raise ValueError(f"{path.name}: secret_env must match {API_KEY_ENV.pattern}")
        auth = data.get("auth", "bearer")
        if auth not in AUTH_METHODS:
            raise ValueError(f'{path.name}: auth must be "bearer" or "basic"')
        if "price" in data:
            _check_price(path.name, data["price"])
        if "list_models" in data:
            if not isinstance(data["list_models"], bool):
                raise ValueError(f"{path.name}: list_models must be true or false")
            if data["list_models"] and "price" not in data:
                raise ValueError(f"{path.name}: a provider that lists its models needs a price, so spend can be counted")
        if "exclude" in data:
            _check_exclude(path.name, data["exclude"])
        if "notes" in data and not isinstance(data["notes"], str):
            raise ValueError(f"{path.name}: notes must be a string")
        for key in ("strict_schema", "compact_schema"):
            if key in data and not isinstance(data[key], bool):
                raise ValueError(f"{path.name}: {key} must be true or false")
        providers[pid] = {**data, "id": pid, "auth": auth}
    return providers


def _split(model: str, providers: dict) -> tuple[str, str] | None:
    """(provider id, upstream model id) when the id's prefix names a provider that lists its models, else None."""
    head, sep, tail = model.partition("/")
    if sep and tail and providers.get(head, {}).get("list_models") is True:
        return head, tail
    return None


def load_profiles(directory: Path | None = None) -> dict[str, dict]:
    """Every profile in directory, by model id. A bad file raises ValueError naming it."""
    directory = PROFILE_DIR if directory is None else directory
    providers = load_providers(directory)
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
        model = data["model"]
        listed = _split(model, providers) is not None
        if "provider" in data:
            value = data["provider"]
            if not isinstance(value, str) or value not in providers:
                raise ValueError(f"{path.name}: unknown provider {value!r}")
            if listed:
                raise ValueError(f"{path.name}: the provider comes from the id prefix")
            if "price" not in data and "price" not in providers[value]:
                raise ValueError(f"{path.name}: a provider needs a price, so spend can be counted")
            if "load" in data:
                raise ValueError(f"{path.name}: a remote model is never loaded; remove load")
        if listed and "load" in data:
            raise ValueError(f"{path.name}: a remote model is never loaded; remove load")
        if "price" in data:
            _check_price(path.name, data["price"])
        if "system_cache_control" in data and (not isinstance(data["system_cache_control"], dict)
                                               or not data["system_cache_control"]):
            raise ValueError(f"{path.name}: system_cache_control must be a non-empty object")
        if "strict_schema" in data and not isinstance(data["strict_schema"], bool):
            raise ValueError(f"{path.name}: strict_schema must be true or false")
        if "compact_schema" in data and not isinstance(data["compact_schema"], bool):
            raise ValueError(f"{path.name}: compact_schema must be true or false")
        if "not_working" in data and not isinstance(data["not_working"], bool):
            raise ValueError(f"{path.name}: not_working must be true or false")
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
    """The provider for this exact model id plus "model" (the id to send upstream), or None for a local model.
    A profile's "provider" names it; otherwise an id "<provider>/<upstream id>" of a listed provider does."""
    providers = load_providers(directory)
    named = load_profiles(directory).get(model, {}).get("provider")
    if named is not None:
        return copy.deepcopy({**providers[named], "model": model})
    split = _split(model, providers)
    if split is None:
        return None
    head, tail = split
    return copy.deepcopy({**providers[head], "model": tail})


def price(model: str, directory: Path | None = None) -> dict:
    """Dollars per million tokens for this exact model id: its profile's "price", else its provider's; {} otherwise."""
    own = load_profiles(directory).get(model, {}).get("price")
    if own is None:
        prov = provider(model, directory)
        own = None if prov is None else prov.get("price")
    return dict(own or {})


def not_working(model: str, directory: Path | None = None) -> bool:
    """True when this model's profile sets "not_working". False without a profile, or when the profiles cannot be read."""
    try:
        return load_profiles(directory).get(model, {}).get("not_working") is True
    except (OSError, ValueError):
        return False


def system_cache_control(model: str, directory: Path | None = None) -> dict | None:
    """The cache_control object to put on the system prompt for this exact model id (a provider's prompt
    caching marker, sent verbatim), or None without a profile or without "system_cache_control"."""
    cc = load_profiles(directory).get(model, {}).get("system_cache_control")
    return None if cc is None else dict(cc)


def _schema_flag(model: str, key: str, directory: Path | None) -> bool:
    """A reply-schema switch: the profile's value when it sets the key, else its provider's (a provider default
    for all its models), else False. False when the profiles cannot be read."""
    try:
        own = load_profiles(directory).get(model, {}).get(key)
        if own is not None:
            return own is True
        prov = provider(model, directory)
        return prov is not None and prov.get(key) is True
    except (OSError, ValueError):
        return False


def strict_schema(model: str, directory: Path | None = None) -> bool:
    """True when this model's profile, or else its provider, sets "strict_schema": the reply schema is sent in its
    strict form (every key listed, optional ones nullable) with json_schema.strict, which some endpoints need before
    they enforce a schema. False without a profile or provider setting, or when the profiles cannot be read."""
    return _schema_flag(model, "strict_schema", directory)


def compact_schema(model: str, directory: Path | None = None) -> bool:
    """True when the profile, or else its provider, sets "compact_schema": the notebook operations are sent as one
    object instead of an anyOf of ten, for grammar engines that limit anyOf alternatives
    (docs/measurements/2026-11-schema-modes.md). False otherwise, or when the profiles cannot be read."""
    return _schema_flag(model, "compact_schema", directory)


def is_remote(model: str, directory: Path | None = None) -> bool:
    """True when the model has a provider. False when the profiles cannot be read."""
    try:
        return provider(model, directory) is not None
    except (OSError, ValueError):
        return False


def remote_models(directory: Path | None = None) -> list[str]:
    """Sorted ids of the profiles that have a provider; [] when the profiles cannot be read."""
    try:
        return sorted(m for m in load_profiles(directory) if provider(m, directory) is not None)
    except (OSError, ValueError):
        return []
