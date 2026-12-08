"""Configuration loading for the ASAP client."""

from __future__ import annotations

import json
import logging
import os
import stat
from dataclasses import dataclass, field
from pathlib import Path
from typing import NoReturn
from urllib.parse import urlsplit

logger = logging.getLogger(__name__)

_MAX_CONFIG_BYTES = 64 * 1024


def _validate_api_url(url: str) -> None:
    try:
        parsed_url = urlsplit(url)
        parsed_port = parsed_url.port
    except ValueError as exc:
        raise ValueError("API URL is invalid") from exc
    if parsed_port == 0:
        raise ValueError("API URL port must be between 1 and 65535")
    is_loopback_http = parsed_url.scheme.lower() == "http" and parsed_url.hostname in {
        "localhost",
        "127.0.0.1",
    }
    if (
        any(ord(character) <= 32 for character in url)
        or "\\" in url
        or not parsed_url.hostname
        or parsed_url.username is not None
        or parsed_url.password is not None
        or "?" in url
        or "#" in url
        or (parsed_url.scheme.lower() != "https" and not is_loopback_http)
    ):
        raise ValueError("API URL must use HTTPS")


def _read_config_file(path: Path) -> object:
    if path.is_symlink():
        raise ValueError("Config file must not be a symbolic link")
    flags = os.O_RDONLY | getattr(os, "O_NOFOLLOW", 0) | getattr(os, "O_NONBLOCK", 0)
    descriptor = os.open(path, flags)
    try:
        metadata = os.fstat(descriptor)
        if not stat.S_ISREG(metadata.st_mode):
            raise ValueError("Config path must be a regular file")
        if os.name == "posix" and metadata.st_mode & 0o077:
            raise ValueError("Config file permissions must be 0600 or stricter")
        with os.fdopen(descriptor, encoding="utf-8") as config_file:
            descriptor = -1
            content = config_file.read(_MAX_CONFIG_BYTES + 1)
    finally:
        if descriptor >= 0:
            os.close(descriptor)
    if len(content) > _MAX_CONFIG_BYTES:
        raise ValueError("Config file exceeds the 64 KiB size limit")
    return json.loads(content)


def _reject_config(message: str, error_type: str = "ValueError") -> NoReturn:
    logger.error(
        "ASAP configuration rejected",
        extra={
            "component": "config",
            "event_name": "configuration_rejected",
            "error_type": error_type,
        },
    )
    raise ValueError(message)


@dataclass(frozen=True)
class Config:
    """API endpoint and credential."""

    url: str
    api_key: str = field(repr=False)

    def __post_init__(self) -> None:
        _validate_api_url(self.url)


def load_config(path: Path | None = None) -> Config:
    """Load settings from environment, then the user's JSON config file."""
    config_path = path or Path.home() / ".kl-asap.json"
    values: dict[str, str] = {}
    if config_path.exists():
        try:
            loaded = _read_config_file(config_path)
        except (OSError, UnicodeError, ValueError) as exc:
            logger.error(
                "ASAP configuration file could not be read",
                extra={
                    "event_name": "configuration_read_failed",
                    "component": "config",
                    "error_type": type(exc).__name__,
                },
            )
            raise ValueError("Cannot read ASAP configuration file") from exc
        if not isinstance(loaded, dict) or any(
            key not in {"url", "api_key"} or not isinstance(value, str)
            for key, value in loaded.items()
        ):
            _reject_config(
                "Config must be a JSON object with string url/api_key fields"
            )
        values = loaded

    url = os.getenv("KL_ASAP_URL", values.get("url", "")).rstrip("/")
    api_key = os.getenv("KL_ASAP", values.get("api_key", ""))
    if not url:
        _reject_config("Set KL_ASAP_URL or configure url in ~/.kl-asap.json")
    if not api_key:
        _reject_config("Set KL_ASAP or configure api_key in ~/.kl-asap.json")
    try:
        return Config(url=url, api_key=api_key)
    except ValueError as exc:
        _reject_config(str(exc))
