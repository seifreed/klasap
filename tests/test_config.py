import json
import os
from pathlib import Path

import pytest

from kl_asap.config import Config, load_config


def write_config(path: Path, content: str) -> None:
    path.write_text(content, encoding="utf-8")
    if os.name == "posix":
        path.chmod(0o600)


def test_environment_overrides_user_config(tmp_path, monkeypatch) -> None:
    config_path = tmp_path / "config.json"
    write_config(
        config_path,
        json.dumps({"url": "https://config.example", "api_key": "config-key"}),
    )
    monkeypatch.setenv("KL_ASAP_URL", "https://env.example/")
    monkeypatch.setenv("KL_ASAP", "env-key")

    config = load_config(config_path)

    assert config.url == "https://env.example"
    assert config.api_key == "env-key"
    assert "env-key" not in repr(config)


def test_loads_user_config_when_environment_is_unset(tmp_path, monkeypatch) -> None:
    config_path = tmp_path / "config.json"
    write_config(
        config_path,
        json.dumps({"url": "https://config.example", "api_key": "config-key"}),
    )
    monkeypatch.delenv("KL_ASAP_URL", raising=False)
    monkeypatch.delenv("KL_ASAP", raising=False)

    config = load_config(config_path)

    assert config.url == "https://config.example"
    assert config.api_key == "config-key"


def test_rejects_insecure_api_url(tmp_path, monkeypatch) -> None:
    monkeypatch.setenv("KL_ASAP_URL", "http://api.example")
    monkeypatch.setenv("KL_ASAP", "test-key")

    with pytest.raises(ValueError, match="HTTPS"):
        load_config(tmp_path / "missing.json")


def test_config_rejects_remote_http_before_client_can_send_credentials() -> None:
    with pytest.raises(ValueError, match="HTTPS"):
        Config("http://api.example", "test-key")


@pytest.mark.parametrize("url", ["http://localhost:9000", "http://127.0.0.1:9000"])
def test_config_allows_loopback_http(url: str) -> None:
    assert Config(url, "test-key").url == url


@pytest.mark.parametrize(
    "url",
    [
        "http://localhost.attacker.example",
        "http://127.0.0.1.attacker.example",
        "http://localhost@attacker.example",
        "https://user:password@example.test",
        "https://example.test?api_key=secret",
        "https://example.test#fragment",
        "https://example.test:99999",
        "https://example.test:0",
    ],
)
def test_rejects_unsafe_api_urls(url, tmp_path, monkeypatch) -> None:
    monkeypatch.setenv("KL_ASAP_URL", url)
    monkeypatch.setenv("KL_ASAP", "test-key")

    with pytest.raises(ValueError):
        load_config(tmp_path / "missing.json")


@pytest.mark.parametrize("url", ["http://localhost:9000", "http://127.0.0.1:9000"])
def test_allows_http_for_loopback(url, monkeypatch) -> None:
    monkeypatch.setenv("KL_ASAP_URL", url)
    monkeypatch.setenv("KL_ASAP", "test-key")

    assert load_config(Path("missing.json")).url == url


@pytest.mark.parametrize(
    "content",
    [
        "not-json",
        "[]",
        '{"unexpected":"value"}',
        '{"url": 42}',
    ],
)
def test_rejects_malformed_or_invalid_config(content, tmp_path, monkeypatch) -> None:
    config_path = tmp_path / "config.json"
    write_config(config_path, content)
    monkeypatch.delenv("KL_ASAP_URL", raising=False)
    monkeypatch.delenv("KL_ASAP", raising=False)

    with pytest.raises(ValueError):
        load_config(config_path)


def test_reports_config_file_read_error(tmp_path, monkeypatch) -> None:
    config_path = tmp_path / "config.json"
    write_config(config_path, "{}")

    def unreadable(*_args, **_kwargs):
        raise OSError("unreadable")

    monkeypatch.setattr("kl_asap.config.os.open", unreadable)

    with pytest.raises(ValueError, match="Cannot read ASAP configuration file"):
        load_config(config_path)


@pytest.mark.parametrize("missing", ["url", "api_key"])
def test_requires_url_and_api_key(missing, tmp_path, monkeypatch) -> None:
    config = {"url": "https://example.test", "api_key": "test-key"}
    config.pop(missing)
    config_path = tmp_path / "config.json"
    write_config(config_path, json.dumps(config))
    monkeypatch.delenv("KL_ASAP_URL", raising=False)
    monkeypatch.delenv("KL_ASAP", raising=False)

    with pytest.raises(ValueError):
        load_config(config_path)


def test_reads_default_home_config(tmp_path, monkeypatch) -> None:
    write_config(
        tmp_path / ".kl-asap.json",
        json.dumps({"url": "https://home.example", "api_key": "home-key"}),
    )
    monkeypatch.setattr(Path, "home", lambda: tmp_path)
    monkeypatch.delenv("KL_ASAP_URL", raising=False)
    monkeypatch.delenv("KL_ASAP", raising=False)

    assert load_config().url == "https://home.example"


@pytest.mark.skipif(os.name != "posix", reason="POSIX permission bits")
def test_rejects_config_readable_by_group_or_others(tmp_path, monkeypatch) -> None:
    config_path = tmp_path / "config.json"
    config_path.write_text(
        json.dumps({"url": "https://example.test", "api_key": "test-key"}),
        encoding="utf-8",
    )
    config_path.chmod(0o644)
    monkeypatch.delenv("KL_ASAP_URL", raising=False)
    monkeypatch.delenv("KL_ASAP", raising=False)

    with pytest.raises(ValueError, match="Cannot read ASAP configuration file"):
        load_config(config_path)


def test_rejects_oversized_config_file(tmp_path, monkeypatch) -> None:
    config_path = tmp_path / "config.json"
    write_config(config_path, " " * (64 * 1024 + 1))
    monkeypatch.delenv("KL_ASAP_URL", raising=False)
    monkeypatch.delenv("KL_ASAP", raising=False)

    with pytest.raises(ValueError, match="Cannot read ASAP configuration file"):
        load_config(config_path)


def test_rejects_config_path_that_is_a_directory(tmp_path, monkeypatch) -> None:
    monkeypatch.delenv("KL_ASAP_URL", raising=False)
    monkeypatch.delenv("KL_ASAP", raising=False)

    with pytest.raises(ValueError, match="Cannot read ASAP configuration file"):
        load_config(tmp_path)


@pytest.mark.skipif(os.name != "posix", reason="POSIX symbolic link behavior")
def test_rejects_config_symlink(tmp_path, monkeypatch) -> None:
    config_path = tmp_path / "config.json"
    target_path = tmp_path / "secrets.json"
    write_config(
        target_path, json.dumps({"url": "https://example.test", "api_key": "test-key"})
    )
    config_path.symlink_to(target_path)
    monkeypatch.delenv("KL_ASAP_URL", raising=False)
    monkeypatch.delenv("KL_ASAP", raising=False)

    with pytest.raises(ValueError, match="Cannot read ASAP configuration file"):
        load_config(config_path)
