from pathlib import Path

from pimlo import config
from pimlo.config import load_settings, secret


def test_defaults_without_env_or_file(tmp_path):
    s = load_settings(env={}, secrets_path=tmp_path / "missing.env")
    assert s.game == "PokemonRed-GameBoy"
    assert s.planner_url == "http://aspen.local.example.com:1234"
    assert s.slow_model == "ternary-bonsai-2-9b"
    assert s.escalation_model == "google/gemma-4-26b-a4b-qat"
    assert s.bonsai_server_api_key is None


def test_lmstudio_label_is_stripped_and_defaults_empty(tmp_path):
    missing = tmp_path / "missing.env"
    assert load_settings(env={"PIMLO_LMSTUDIO_LABEL": " aspen "}, secrets_path=missing).lmstudio_label == "aspen"
    assert load_settings(env={}, secrets_path=missing).lmstudio_label == ""


def test_secrets_file_parsed_skipping_blanks_and_comments(tmp_path):
    p = tmp_path / "secrets.env"
    p.write_text("# c\n\nBONSAI_SERVER_API_KEY=abc\nTWITCH_STREAM_KEY=live_x=y\n")
    s = load_settings(env={}, secrets_path=p)
    assert s.bonsai_server_api_key == "abc"
    assert s.twitch_stream_key == "live_x=y"  # split on first '=' only


def test_env_beats_secrets_file(tmp_path):
    p = tmp_path / "secrets.env"
    p.write_text("BONSAI_SERVER_API_KEY=file\n")
    s = load_settings(env={"BONSAI_SERVER_API_KEY": "env"}, secrets_path=p)
    assert s.bonsai_server_api_key == "env"


def test_env_overrides_paths_and_numbers(tmp_path):
    s = load_settings(
        env={"PIMLO_DATA_DIR": str(tmp_path), "PIMLO_PLANNER_TIMEOUT_S": "5"},
        secrets_path=tmp_path / "x",
    )
    assert s.data_dir == tmp_path and s.rom_path == tmp_path / "roms/pokemon_red.gb"
    assert s.planner_timeout_s == 5.0


def test_empty_secret_value_is_none(tmp_path):
    p = tmp_path / "secrets.env"
    p.write_text("TWITCH_STREAM_KEY=\n")
    assert load_settings(env={}, secrets_path=p).twitch_stream_key is None


def test_model_env_overrides(tmp_path):
    s = load_settings(
        env={"PIMLO_SLOW_MODEL": "x", "PIMLO_ESCALATION_MODEL": "y"}, secrets_path=tmp_path / "x"
    )
    assert (s.slow_model, s.escalation_model) == ("x", "y")


def test_admin_hosts_unset_is_empty(tmp_path):
    assert load_settings(env={}, secrets_path=tmp_path / "x").admin_hosts == ()


def test_admin_hosts_single_name(tmp_path):
    s = load_settings(
        env={"PIMLO_ADMIN_HOSTS": "apple.local.example.com"}, secrets_path=tmp_path / "x"
    )
    assert s.admin_hosts == ("apple.local.example.com",)


def test_admin_hosts_normalised_and_split(tmp_path):
    s = load_settings(
        env={"PIMLO_ADMIN_HOSTS": " Apple.Local.Example.COM , other.lan,, "},
        secrets_path=tmp_path / "x",
    )
    assert s.admin_hosts == ("apple.local.example.com", "other.lan")


def test_history_dir_unset_is_none(tmp_path):
    assert load_settings(env={}, secrets_path=tmp_path / "x").history_dir is None


def test_history_dir_absolute(tmp_path):
    s = load_settings(
        env={"PIMLO_HISTORY_DIR": "/Volumes/Data/pimlo/history"}, secrets_path=tmp_path / "x"
    )
    assert s.history_dir == Path("/Volumes/Data/pimlo/history")


def test_history_dir_tilde_expanded(tmp_path):
    s = load_settings(env={"PIMLO_HISTORY_DIR": "~/hist"}, secrets_path=tmp_path / "x")
    assert s.history_dir == Path("~/hist").expanduser()


def test_history_dir_blank_is_none(tmp_path):
    s = load_settings(env={"PIMLO_HISTORY_DIR": "  "}, secrets_path=tmp_path / "x")
    assert s.history_dir is None


def test_repr_hides_secrets(tmp_path):
    s = load_settings(
        env={"BONSAI_SERVER_API_KEY": "sekret-one", "TWITCH_STREAM_KEY": "sekret-two"},
        secrets_path=tmp_path / "x",
    )
    assert "sekret" not in repr(s)


def test_lmstudio_unload_unknown_is_off_by_default(tmp_path):
    assert load_settings(env={}, secrets_path=tmp_path / "x").lmstudio_unload_unknown is False


def test_lmstudio_unload_unknown_opt_in_values(tmp_path):
    for value, expected in [("1", True), ("TRUE", True), ("0", False)]:
        s = load_settings(env={"PIMLO_LMSTUDIO_UNLOAD_UNKNOWN": value}, secrets_path=tmp_path / "x")
        assert s.lmstudio_unload_unknown is expected, value


def test_secret_env_beats_file(tmp_path):
    p = tmp_path / "secrets.env"
    p.write_text("SOME_KEY=file\n")
    assert secret("SOME_KEY", {"SOME_KEY": "env"}, p) == "env"


def test_secret_uses_file_when_env_missing_or_empty(tmp_path):
    p = tmp_path / "secrets.env"
    p.write_text("SOME_KEY=file\n")
    assert secret("SOME_KEY", {}, p) == "file"
    assert secret("SOME_KEY", {"SOME_KEY": ""}, p) == "file"


def test_secret_is_none_when_neither_has_it(tmp_path):
    assert secret("SOME_KEY", {}, tmp_path / "missing.env") is None
    p = tmp_path / "secrets.env"
    p.write_text("SOME_KEY=\n")
    assert secret("SOME_KEY", {}, p) is None


def test_secret_reads_default_path_at_call_time(tmp_path, monkeypatch):
    p = tmp_path / "secrets.env"
    p.write_text("SOME_KEY=file\n")
    monkeypatch.setattr(config, "DEFAULT_SECRETS_PATH", p)
    assert secret("SOME_KEY", {}) == "file"


def test_secret_defaults_to_the_process_environment(monkeypatch, tmp_path):
    monkeypatch.setattr(config, "DEFAULT_SECRETS_PATH", tmp_path / "missing.env")
    monkeypatch.setenv("PIMLO_TEST_SECRET", "from-env")
    assert secret("PIMLO_TEST_SECRET") == "from-env"


def test_load_settings_reads_default_secrets_path(tmp_path, monkeypatch):
    p = tmp_path / "secrets.env"
    p.write_text("BONSAI_SERVER_API_KEY=file\nTWITCH_STREAM_KEY=stream\n")
    monkeypatch.setattr(config, "DEFAULT_SECRETS_PATH", p)
    s = load_settings(env={"BONSAI_SERVER_API_KEY": "env"})
    assert (s.bonsai_server_api_key, s.twitch_stream_key) == ("env", "stream")


def test_secret_is_stripped(tmp_path):
    p = tmp_path / "secrets.env"
    p.write_text("OPENROUTER_API_KEY=sk-abc   \n")
    assert secret("OPENROUTER_API_KEY", {}, p) == "sk-abc"
    assert secret("OPENROUTER_API_KEY", {"OPENROUTER_API_KEY": " sk-abc\n"}, tmp_path / "missing.env") == "sk-abc"
