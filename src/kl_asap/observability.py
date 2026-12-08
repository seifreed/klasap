"""Standard-library logging and request correlation for kl-asap."""

from __future__ import annotations

import contextvars
import json
import logging
import math
import os
import re
import sys
import time
import traceback
import uuid
from collections.abc import Iterator
from contextlib import contextmanager
from datetime import UTC, datetime
from logging.handlers import RotatingFileHandler

TRACE = 5
logging.addLevelName(TRACE, "TRACE")
logger = logging.getLogger("kl_asap")
request_id_context: contextvars.ContextVar[str | None] = contextvars.ContextVar(
    "kl_asap_request_id", default=None
)

_SAFE_FIELDS = (
    "service",
    "environment",
    "component",
    "event_name",
    "request_id",
    "operation",
    "http_method",
    "outcome",
    "status_code",
    "duration_ms",
    "error_type",
    "error_code",
    "stack_trace",
)
_SECRET_PATTERN = re.compile(
    r"(?i)(authorization|api[_-]?key|kl_asap|token|password|secret|cookie|"
    r"session[_-]?id|private[_ -]?key)"
    r"(\s*[:=]\s*)(?:bearer\s+)?[^\s,;]+"
    r"|\b(?i:bearer)\s+[A-Za-z0-9._~+/-]+=*"
)
_EMAIL_PATTERN = re.compile(r"(?i)\b[A-Z0-9._%+-]+@[A-Z0-9.-]+\.[A-Z]{2,}\b")


def _clean(value: object, *, limit: int = 512) -> str:
    text = str(value)
    text = "".join(char if char.isprintable() else "�" for char in text)
    text = _SECRET_PATTERN.sub(
        lambda match: (
            f"{match.group(1)}{match.group(2)}[REDACTED]"
            if match.group(1)
            else "Bearer [REDACTED]"
        ),
        text,
    )
    return _EMAIL_PATTERN.sub("[REDACTED_EMAIL]", text)[:limit]


def _safe_field_value(field: str, value: object) -> object:
    if field == "status_code" and type(value) is int:
        return value
    if field == "duration_ms":
        if type(value) is int and value >= 0:
            return value
        if type(value) is float and math.isfinite(value) and value >= 0:
            return value
    return _clean(value)


def safe_stack_trace(error: BaseException) -> str:
    """Return frame names and line numbers without paths, messages, or locals."""
    frames = traceback.extract_tb(error.__traceback__)
    return " <- ".join(f"{frame.name}:{frame.lineno}" for frame in frames[-12:])


class _SanitizingFilter(logging.Filter):
    def filter(self, record: logging.LogRecord) -> bool:
        record.msg = _clean(record.getMessage())
        record.args = ()
        for field in _SAFE_FIELDS:
            value = getattr(record, field, None)
            if value is not None:
                setattr(record, field, _safe_field_value(field, value))
        return True


logger.addFilter(_SanitizingFilter())


class _ContextFilter(logging.Filter):
    def __init__(self, environment: str) -> None:
        super().__init__()
        self.environment = _clean(environment, limit=64)

    def filter(self, record: logging.LogRecord) -> bool:
        record.service = "kl-asap"
        record.environment = self.environment
        record.component = getattr(
            record, "component", None
        ) or record.name.removeprefix("kl_asap.")
        record.request_id = (
            getattr(record, "request_id", None) or request_id_context.get()
        )
        return True


def _add_managed_handler(
    handler: logging.Handler,
    formatter: logging.Formatter,
    context_filter: _ContextFilter,
) -> None:
    handler.setFormatter(formatter)
    handler.addFilter(context_filter)
    handler._kl_asap_managed = True  # type: ignore[attr-defined]
    logger.addHandler(handler)


def _timestamp(created: float) -> str:
    return datetime.fromtimestamp(created, UTC).isoformat(timespec="milliseconds")


class _JsonFormatter(logging.Formatter):
    def format(self, record: logging.LogRecord) -> str:
        timestamp = _timestamp(record.created)
        payload: dict[str, object] = {
            "timestamp": timestamp.replace("+00:00", "Z"),
            "level": record.levelname,
            "message": _clean(record.getMessage()),
        }
        for field in _SAFE_FIELDS:
            value = getattr(record, field, None)
            if value is not None:
                payload[field] = _safe_field_value(field, value)
        return json.dumps(payload, ensure_ascii=True)


class _TextFormatter(logging.Formatter):
    def format(self, record: logging.LogRecord) -> str:
        timestamp = _timestamp(record.created)
        fields = " ".join(
            f"{field}={_clean(getattr(record, field))}"
            for field in _SAFE_FIELDS
            if getattr(record, field, None) is not None
        )
        return f"{timestamp} {record.levelname} {_clean(record.getMessage())} {fields}".rstrip()


def _level(value: str) -> int:
    normalized = value.strip().upper()
    if normalized == "TRACE":
        return TRACE
    if normalized == "WARN":
        normalized = "WARNING"
    if normalized == "FATAL":
        normalized = "CRITICAL"
    level = logging.getLevelName(normalized)
    if not isinstance(level, int):
        raise ValueError("unsupported log level")  # noqa: TRY004
    return level


def configure_logging(
    *,
    level: str | None = None,
    log_format: str | None = None,
    log_file: str | None = None,
    environment: str | None = None,
) -> None:
    """Configure stderr logging and optional size-limited local file output."""
    selected_level = level or os.getenv("KL_ASAP_LOG_LEVEL") or "INFO"
    selected_format = (log_format or os.getenv("KL_ASAP_LOG_FORMAT") or "json").lower()
    selected_file = log_file if log_file is not None else os.getenv("KL_ASAP_LOG_FILE")
    selected_environment = environment or os.getenv("KL_ASAP_ENV") or "local"

    invalid_level = False
    try:
        numeric_level = _level(selected_level)
    except ValueError:
        numeric_level = logging.INFO
        invalid_level = True

    invalid_format = selected_format not in {"json", "text"}
    formatter: logging.Formatter = (
        _JsonFormatter()
        if invalid_format or selected_format == "json"
        else _TextFormatter()
    )

    for handler in tuple(logger.handlers):
        if getattr(handler, "_kl_asap_managed", False):
            logger.removeHandler(handler)
            handler.close()

    logger.setLevel(numeric_level)
    logger.propagate = False
    context_filter = _ContextFilter(selected_environment)
    stream_handler = logging.StreamHandler(sys.stderr)
    _add_managed_handler(stream_handler, formatter, context_filter)

    file_failed = False
    if selected_file:
        try:
            file_handler = RotatingFileHandler(
                selected_file,
                maxBytes=10 * 1024 * 1024,
                backupCount=5,
                encoding="utf-8",
            )
        except OSError:
            file_failed = True
        else:
            _add_managed_handler(file_handler, formatter, context_filter)

    if invalid_level:
        logger.warning(
            "Invalid log level; using INFO",
            extra={"event_name": "logging_configuration_fallback"},
        )
    if invalid_format:
        logger.warning(
            "Invalid log format; using JSON",
            extra={"event_name": "logging_configuration_fallback"},
        )
    if file_failed:
        logger.warning(
            "Log file unavailable; continuing with stderr",
            extra={"event_name": "logging_destination_unavailable"},
        )


@contextmanager
def bind_request_id(request_id: str) -> Iterator[None]:
    """Bind an existing correlation ID to logs in this execution context."""
    token = request_id_context.set(request_id)
    try:
        yield
    finally:
        request_id_context.reset(token)


@contextmanager
def observe_api_request(
    operation: str, http_method: str
) -> Iterator[dict[str, int | None]]:
    """Record an API operation with a local request ID and elapsed time."""
    request_id = request_id_context.get() or uuid.uuid4().hex
    with bind_request_id(request_id):
        started = time.perf_counter()
        logger.debug(
            "ASAP API request started",
            extra={
                "component": "client",
                "event_name": "api_request_started",
                "operation": operation,
                "http_method": http_method,
            },
        )
        result: dict[str, int | None] = {"status_code": None}
        try:
            yield result
        except Exception as exc:
            fields: dict[str, object] = {
                "event_name": "api_request_failed",
                "component": "client",
                "operation": operation,
                "http_method": http_method,
                "outcome": "error",
                "duration_ms": round((time.perf_counter() - started) * 1000, 3),
                "error_type": type(exc).__name__,
            }
            status_code = getattr(getattr(exc, "response", None), "status_code", None)
            if status_code is not None:
                fields["status_code"] = status_code
                fields["error_code"] = f"HTTP_{status_code}"
            else:
                fields["stack_trace"] = safe_stack_trace(exc)
            logger.error("ASAP API request failed", extra=fields)
            raise
        else:
            logger.info(
                "ASAP API request completed",
                extra={
                    "event_name": "api_request_completed",
                    "component": "client",
                    "operation": operation,
                    "http_method": http_method,
                    "outcome": "success",
                    "status_code": result["status_code"],
                    "duration_ms": round((time.perf_counter() - started) * 1000, 3),
                },
            )


def flush_logging() -> None:
    """Flush configured handlers without letting a destination mask shutdown."""
    for handler in logger.handlers:
        try:
            handler.flush()
        except OSError, ValueError:
            continue
