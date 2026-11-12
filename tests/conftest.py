import urllib.error
import urllib.parse
import urllib.request

import pytest

from pimlo import config, runs
from pimlo.config import load_settings
from pimlo.emulator import RetroEmulator
from pimlo.games.pokemon_red import INTEGRATION_DIR


@pytest.fixture(autouse=True)
def _no_real_secrets(tmp_path, monkeypatch):
    """No test reads the developer's secrets file or the API keys in their environment."""
    monkeypatch.setattr(config, "DEFAULT_SECRETS_PATH", tmp_path / "secrets.env")
    monkeypatch.delenv("OPENROUTER_API_KEY", raising=False)
    monkeypatch.delenv("OPENAI_API_KEY", raising=False)


@pytest.fixture(autouse=True)
def _local_http_only(request, monkeypatch):
    """urllib may reach only this machine in tests (aspen-marked tests excepted): the default planner_url is the real LM Studio."""
    if request.node.get_closest_marker("aspen"):
        return
    real = urllib.request.urlopen

    def guarded(url, *args, **kwargs):
        full = url.full_url if isinstance(url, urllib.request.Request) else url
        host = urllib.parse.urlsplit(full).hostname
        if host not in ("127.0.0.1", "localhost", "::1"):
            raise urllib.error.URLError(f"tests may not reach {host}")
        return real(url, *args, **kwargs)

    monkeypatch.setattr(urllib.request, "urlopen", guarded)


@pytest.fixture(autouse=True)
def _generated_integrations_in_tmp(tmp_path, monkeypatch):
    """list_games may write generated integrations; tests must never write into the real data dir."""
    monkeypatch.setattr(runs, "generated_root", lambda: tmp_path / "pimlo-generated")


@pytest.fixture
def emu(tmp_path):
    s = load_settings()
    if not s.rom_path.exists():
        pytest.skip(f"ROM not found at {s.rom_path}")
    e = RetroEmulator(s.game, INTEGRATION_DIR, s.rom_path, tmp_path / "work")
    yield e
    e.close()
