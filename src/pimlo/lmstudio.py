"""Keeps exactly the models pimlo's roles use loaded on LM Studio through its REST API.

It unloads only models pimlo itself loaded (ids kept in a state file) unless unload_unknown is on.
Remote models (a profile with a provider) are never loaded or unloaded, and when every wanted model is
remote, ensure and prune make no call at all.
Every public method returns error strings instead of raising, so the bot never stops for the server.
"""
import json
import os
import threading
import time
import urllib.error
import urllib.request
from collections.abc import Callable, Iterable
from pathlib import Path

from pimlo.model_profiles import is_remote, load_config


def _describe(e: Exception) -> str:
    if isinstance(e, urllib.error.HTTPError):
        try:
            return f"HTTP {e.code}: {json.loads(e.read().decode())['error']['message']}"
        except (OSError, ValueError, KeyError, TypeError):
            return f"HTTP {e.code}"
    return f"{type(e).__name__}: {e}"


def _parse(data: dict) -> tuple[set[str], list[dict]]:
    downloaded: set[str] = set()
    instances: list[dict] = []
    for entry in data.get("models") or []:
        key = entry["key"]
        downloaded.add(key)
        for inst in entry.get("loaded_instances") or []:
            config = inst.get("config") or {}
            instances.append({"model": key, "instance_id": inst["id"],
                              "context_length": config.get("context_length")})
    return downloaded, instances


def _read_state(path: Path) -> set[str]:
    try:
        ids = json.loads(path.read_text()).get("instances")
    except (OSError, ValueError, AttributeError):
        return set()
    return {i for i in ids if isinstance(i, str)} if isinstance(ids, list) else set()


class ModelManager:
    def __init__(self, base_url: str, api_key: str | None, state_path: Path, *,
                 unload_unknown: bool = False,
                 on_event: Callable[..., None] | None = None,
                 profiles_dir: Path | None = None,
                 load_timeout_s: float = 300.0, timeout_s: float = 10.0):
        self.base_url = base_url.rstrip("/")
        self.api_key = api_key
        self.state_path = Path(state_path)
        self.unload_unknown = unload_unknown
        self.profiles_dir = profiles_dir
        self.load_timeout_s = load_timeout_s
        self.timeout_s = timeout_s
        self._on_event = on_event or (lambda kind, **fields: None)
        self._op_lock = threading.Lock()
        self._owned: set[str] = _read_state(self.state_path)
        self._seen: frozenset[str] | None = None  # instance ids at the last models_loaded (None: no baseline yet)
        self._instances: list[dict] = []
        self._checked_t: float | None = None
        self._error: str | None = None
        self._last: dict | None = None
        self._loading: str | None = None

    # Public operations: each returns a list of error strings (empty when all went well).

    def ensure(self, wanted: Iterable[str]) -> list[str]:
        models = list(dict.fromkeys(m for m in wanted if m))
        if models and all(is_remote(m, self.profiles_dir) for m in models):
            return []
        models = [m for m in models if not is_remote(m, self.profiles_dir)]
        with self._op_lock:
            try:
                downloaded, instances = self._fetch()
            except Exception as e:
                return [self._fail(None, self._error or _describe(e))]
            errors: list[str] = []
            loaded: list[str] = []
            for model in models:
                if any(i["model"] == model for i in instances):
                    continue
                if model not in downloaded:
                    errors.append(self._fail(model, f"{model}: not downloaded on the server"))
                    continue
                try:
                    config = load_config(model, self.profiles_dir)
                except (OSError, ValueError) as e:
                    errors.append(self._fail(model, _describe(e)))
                    continue
                self._loading = model
                try:
                    resp = self._call("POST", "/api/v1/models/load", {"model": model, **config},
                                      timeout=self.load_timeout_s)
                    if not isinstance(resp, dict):
                        raise ValueError("load response is not a JSON object")
                    iid = resp.get("instance_id") or model
                    seconds = resp.get("load_time_seconds")
                except Exception as e:
                    error = _describe(e)  # once: an HTTPError body can only be read once
                    self._last = {"t": time.time(), "action": "load", "model": model, "instance_id": None,
                                  "ok": False, "seconds": None, "error": error}
                    errors.append(self._fail(model, error))
                    continue
                finally:
                    self._loading = None
                self._owned.add(iid)
                saved = self._save_state()
                if saved:
                    errors.append(saved)
                self._last = {"t": time.time(), "action": "load", "model": model, "instance_id": iid,
                              "ok": True, "seconds": seconds, "error": None}
                loaded.append(model)
            return errors + self._close(loaded=loaded, unloaded=[])

    def prune(self, wanted: Iterable[str]) -> list[str]:
        wanted = list(wanted)
        if wanted and all(is_remote(m, self.profiles_dir) for m in wanted):
            return []
        keep = set(wanted)
        with self._op_lock:
            try:
                _, instances = self._fetch()
            except Exception as e:
                return [self._fail(None, self._error or _describe(e))]
            errors: list[str] = []
            unloaded: list[str] = []
            for inst in instances:
                iid = inst["instance_id"]
                if inst["model"] in keep or (iid not in self._owned and not self.unload_unknown):
                    continue
                try:
                    self._call("POST", "/api/v1/models/unload", {"instance_id": iid}, timeout=self.timeout_s)
                except Exception as e:
                    error = _describe(e)
                    self._last = {"t": time.time(), "action": "unload", "model": inst["model"],
                                  "instance_id": iid, "ok": False, "seconds": None, "error": error}
                    errors.append(self._fail(inst["model"], error))
                    continue
                self._owned.discard(iid)
                saved = self._save_state()
                if saved:
                    errors.append(saved)
                self._last = {"t": time.time(), "action": "unload", "model": inst["model"],
                              "instance_id": iid, "ok": True, "seconds": None, "error": None}
                unloaded.append(iid)
            return errors + self._close(loaded=[], unloaded=unloaded)

    def reconcile(self, wanted: Iterable[str]) -> list[str]:
        models = list(wanted)
        return self.ensure(models) + self.prune(models)

    def refresh(self) -> None:
        if not self._op_lock.acquire(blocking=False):
            return  # an operation in progress publishes the state itself
        try:
            try:
                self._fetch()
            except Exception:
                return  # _fetch recorded the error for the snapshot
            self._announce(loaded=[], unloaded=[])
        finally:
            self._op_lock.release()

    def snapshot(self) -> dict:
        owned = set(self._owned)
        loaded = [{"model": i["model"], "instance_id": i["instance_id"], "context_length": i["context_length"],
                   "by_pimlo": i["instance_id"] in owned, "status": "loaded"} for i in self._instances]
        loading = self._loading
        if loading:
            try:
                context = load_config(loading, self.profiles_dir).get("context_length")
            except (OSError, ValueError):
                context = None
            loaded.append({"model": loading, "instance_id": None, "context_length": context,
                           "by_pimlo": True, "status": "loading"})
        return {"loaded": loaded, "last": self._last, "error": self._error, "checked_t": self._checked_t,
                "unload_unknown": self.unload_unknown}

    # Helpers (called with _op_lock held, except snapshot).

    def _call(self, method: str, path: str, body: dict | None = None, *, timeout: float) -> dict:
        headers = {}
        data = None
        if body is not None:
            data = json.dumps(body).encode()
            headers["Content-Type"] = "application/json"
        if self.api_key:
            headers["Authorization"] = f"Bearer {self.api_key}"
        request = urllib.request.Request(self.base_url + path, data=data, headers=headers, method=method)
        with urllib.request.urlopen(request, timeout=timeout) as response:
            return json.loads(response.read().decode())

    def _fetch(self) -> tuple[set[str], list[dict]]:
        """GET the model list and store it; raises (after recording the error) when it cannot be read."""
        try:
            downloaded, instances = _parse(self._call("GET", "/api/v1/models", timeout=self.timeout_s))
        except Exception as e:
            self._error = _describe(e)
            raise
        stale = self._owned - {i["instance_id"] for i in instances}
        if stale:  # an id pimlo loaded that is gone (server restart) must not make a later instance with the same id look like pimlo's
            self._owned -= stale
            self._save_state()  # its error is dropped: the state file is retried at the next change
        self._instances = instances
        self._checked_t = time.time()
        self._error = None
        return downloaded, instances

    def _close(self, loaded: list[str], unloaded: list[str]) -> list[str]:
        try:
            self._fetch()
        except Exception as e:
            return [self._fail(None, self._error or _describe(e))]
        self._announce(loaded=loaded, unloaded=unloaded)
        return []

    def _announce(self, loaded: list[str], unloaded: list[str]) -> None:
        """models_loaded, but only when the loaded instance set differs from the last one seen."""
        ids = frozenset(i["instance_id"] for i in self._instances)
        if ids == self._seen and self._seen is not None:
            return
        self._seen = ids
        models = [{"model": i["model"], "instance_id": i["instance_id"], "context_length": i["context_length"],
                   "by_pimlo": i["instance_id"] in self._owned} for i in self._instances]
        self._on_event("models_loaded", models=models, loaded=loaded, unloaded=unloaded)

    def _fail(self, model: str | None, error: str) -> str:
        self._on_event("models_load_failed", model=model, error=error)
        return error

    def _save_state(self) -> str | None:
        """Write the owned ids atomically; returns an error string instead of raising."""
        tmp = Path(str(self.state_path) + ".tmp")
        try:
            self.state_path.parent.mkdir(parents=True, exist_ok=True)
            tmp.write_text(json.dumps({"instances": sorted(self._owned)}))
            os.replace(tmp, self.state_path)
        except OSError as e:
            return _describe(e)
        return None
