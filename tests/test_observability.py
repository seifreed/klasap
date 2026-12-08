import json
import logging
import threading
from concurrent.futures import ThreadPoolExecutor
from io import StringIO
from types import SimpleNamespace

import httpx
import pytest

from kl_asap import cli, observability
from kl_asap.client import _operation_name
from kl_asap.config import load_config
from kl_asap.observability import (
    TRACE,
    bind_request_id,
    configure_logging,
    logger,
)


@pytest.fixture
def log_output(monkeypatch):
    output = StringIO()
    monkeypatch.setattr(observability, "sys", SimpleNamespace(stderr=output))
    previous_level = logger.level
    previous_propagate = logger.propagate
    yield output
    for handler in tuple(logger.handlers):
        if getattr(handler, "_kl_asap_managed", False):
            logger.removeHandler(handler)
            handler.close()
    logger.setLevel(previous_level)
    logger.propagate = previous_propagate


def test_json_logging_has_utc_and_normalized_context(log_output) -> None:
    configure_logging(level="INFO", environment="production")
    with bind_request_id("req-123"):
        logger.info(
            "operation completed",
            extra={"event_name": "operation_completed", "duration_ms": 12.5},
        )

    event = json.loads(log_output.getvalue())
    assert event["timestamp"].endswith("Z")
    assert event["level"] == "INFO"
    assert event["service"] == "kl-asap"
    assert event["component"] == "kl_asap"
    assert event["environment"] == "production"
    assert event["event_name"] == "operation_completed"
    assert event["request_id"] == "req-123"
    assert event["duration_ms"] == 12.5


def test_text_format_and_trace_level(log_output) -> None:
    configure_logging(level="TRACE", log_format="text")
    logger.log(TRACE, "trace detail")

    assert logger.level == TRACE
    assert "TRACE trace detail" in log_output.getvalue()


def test_level_aliases(log_output) -> None:
    for name, value in [("WARN", logging.WARNING), ("FATAL", logging.CRITICAL)]:
        configure_logging(level=name)
        assert logger.level == value


def test_info_level_filters_debug_events(log_output) -> None:
    configure_logging(level="INFO")
    logger.debug("not emitted")
    logger.info("emitted")

    assert "not emitted" not in log_output.getvalue()
    assert "emitted" in log_output.getvalue()


def test_redacts_secrets_and_sanitizes_control_characters(log_output) -> None:
    configure_logging()
    logger.info(
        "token=top-secret\nnext Bearer bearer-secret",
        extra={"request_id": "id\nnext"},
    )

    value = log_output.getvalue()
    assert "top-secret" not in value
    assert "bearer-secret" not in value
    assert "token=[REDACTED]" in value
    assert "\nnext" not in value
    assert r"id\ufffdnext" in value


@pytest.mark.parametrize(
    ("name", "secret"),
    [
        ("Authorization", "Bearer bearer-secret"),
        ("api_key", "key-secret"),
        ("KL_ASAP", "environment-secret"),
        ("password", "password-secret"),
        ("session_id", "session-secret"),
        ("cookie", "cookie-secret"),
        ("private key", "private-key-secret"),
    ],
)
def test_redacts_sensitive_values_in_messages(log_output, name, secret) -> None:
    configure_logging()
    logger.warning("%s=%s", name, secret)

    assert secret not in log_output.getvalue()
    assert "[REDACTED]" in log_output.getvalue()
    assert "[REDACTED_EMAIL]" not in log_output.getvalue()


def test_redacts_email_addresses_in_messages(log_output) -> None:
    configure_logging()
    logger.info("Unexpected response for user@example.com")

    assert "user@example.com" not in log_output.getvalue()
    assert "[REDACTED_EMAIL]" in log_output.getvalue()


def test_redacts_non_numeric_status_and_duration_fields(log_output) -> None:
    configure_logging()
    logger.info(
        "invalid metric fields",
        extra={"status_code": "token=private-value", "duration_ms": "user@example.com"},
    )

    event = json.loads(log_output.getvalue())
    assert event["status_code"] == "token=[REDACTED]"
    assert event["duration_ms"] == "[REDACTED_EMAIL]"
    assert "private-value" not in log_output.getvalue()
    assert "user@example.com" not in log_output.getvalue()


@pytest.mark.parametrize("duration", [-1, float("nan"), float("inf"), True])
def test_json_logging_keeps_invalid_duration_values_valid_json(
    duration, log_output
) -> None:
    configure_logging()
    logger.info("duration", extra={"duration_ms": duration})

    event = json.loads(log_output.getvalue())
    assert isinstance(event["duration_ms"], str)


def test_json_logging_preserves_nonnegative_integer_duration(log_output) -> None:
    configure_logging()
    logger.info("duration", extra={"duration_ms": 4})

    event = json.loads(log_output.getvalue())
    assert event["duration_ms"] == 4
    assert type(event["duration_ms"]) is int


def test_invalid_level_and_format_fall_back_to_json(log_output) -> None:
    configure_logging(level="VERBOSE", log_format="yaml")

    events = [json.loads(line) for line in log_output.getvalue().splitlines()]
    assert logger.level == logging.INFO
    assert [event["message"] for event in events] == [
        "Invalid log level; using INFO",
        "Invalid log format; using JSON",
    ]


def test_file_destination_failure_falls_back_to_stderr(tmp_path, log_output) -> None:
    configure_logging(log_file=str(tmp_path / "missing" / "app.log"))

    event = json.loads(log_output.getvalue())
    assert event["event_name"] == "logging_destination_unavailable"


def test_configuration_errors_are_logged_without_secret_values(
    tmp_path, monkeypatch, log_output
):
    configure_logging()
    monkeypatch.delenv("KL_ASAP_URL", raising=False)
    monkeypatch.setenv("KL_ASAP", "private-config-secret")

    with pytest.raises(ValueError):
        load_config(tmp_path / "missing.json")

    event = json.loads(log_output.getvalue())
    assert event["event_name"] == "configuration_rejected"
    assert event["component"] == "config"
    assert event["error_type"] == "ValueError"
    assert "private-config-secret" not in log_output.getvalue()


def test_configuration_is_idempotent_and_rotates_files(
    tmp_path, monkeypatch, log_output
):
    real_handler = logging.handlers.RotatingFileHandler

    def small_handler(*args, **kwargs):
        kwargs["maxBytes"] = 180
        kwargs["backupCount"] = 2
        return real_handler(*args, **kwargs)

    monkeypatch.setattr("kl_asap.observability.RotatingFileHandler", small_handler)
    destination = tmp_path / "application.log"
    configure_logging(log_file=str(destination))
    configured_count = len(logger.handlers)
    configure_logging(log_file=str(destination))
    assert len(logger.handlers) == configured_count

    for _ in range(20):
        logger.info("x" * 80)

    assert destination.exists()
    assert (tmp_path / "application.log.1").exists()
    assert (tmp_path / "application.log.2").exists()
    assert not (tmp_path / "application.log.3").exists()


def test_context_ids_do_not_cross_threads(log_output) -> None:
    configure_logging()
    barrier = threading.Barrier(2)

    def write_event(request_id: str) -> None:
        with bind_request_id(request_id):
            barrier.wait()
            logger.info("thread event")

    with ThreadPoolExecutor(max_workers=2) as pool:
        list(pool.map(write_event, ["request-a", "request-b"]))

    request_ids = {
        json.loads(line)["request_id"] for line in log_output.getvalue().splitlines()
    }
    assert request_ids == {"request-a", "request-b"}


def test_api_success_and_http_failure_logs_are_safe(log_output, client_factory) -> None:
    configure_logging(level="DEBUG")
    responses = [
        httpx.Response(200, json={"secret": "do-not-log"}),
        httpx.Response(401),
    ]
    transport = httpx.MockTransport(lambda _: responses.pop(0))
    with client_factory(transport, api_key="api-secret") as client:
        client.groups()
        with pytest.raises(httpx.HTTPStatusError):
            client.groups()

    events = [json.loads(line) for line in log_output.getvalue().splitlines()]
    assert [event["event_name"] for event in events] == [
        "api_request_started",
        "api_request_completed",
        "api_request_started",
        "api_request_failed",
    ]
    assert events[1]["status_code"] == 200
    assert events[3]["status_code"] == 401
    assert events[3]["error_code"] == "HTTP_401"
    assert events[1]["request_id"] != events[3]["request_id"]
    assert all(event["operation"] == "list_groups" for event in events)
    assert all(event["http_method"] == "GET" for event in events)
    assert all(event["component"] == "client" for event in events)
    assert all(
        "api-secret" not in line and "do-not-log" not in line
        for line in log_output.getvalue().splitlines()
    )


def test_operation_names_hide_ids_and_custom_paths() -> None:
    assert (
        _operation_name("PATCH", "openapi/v1/user/6b1852f2f5f9335a6d131ab8")
        == "modify_user"
    )
    assert (
        _operation_name("DELETE", "openapi/v1/user/6b1852f2f5f9335a6d131ab8")
        == "modify_user"
    )
    assert (
        _operation_name(
            "POST",
            "openapi/v1/groups/6b1852f2f5f9335a6d131ab8/pass-education",
        )
        == "complete_group_education"
    )
    assert _operation_name("GET", "private/email@example.com") == "custom_api_request"
    assert _operation_name("POST", "openapi/v1/groups") == "custom_api_request"


def test_bound_request_id_is_propagated_to_api_events(
    log_output, client_factory
) -> None:
    configure_logging()
    transport = httpx.MockTransport(lambda _: httpx.Response(200))
    with client_factory(transport) as client, bind_request_id("outer-context"):
        client.groups()

    events = [json.loads(line) for line in log_output.getvalue().splitlines()]
    assert {event["request_id"] for event in events} == {"outer-context"}


def test_cli_lifecycle_shares_a_correlation_id(monkeypatch, log_output) -> None:
    monkeypatch.setattr(cli, "app", lambda: None)

    cli.main()

    events = [json.loads(line) for line in log_output.getvalue().splitlines()]
    assert [event["event_name"] for event in events] == ["cli_started", "cli_stopped"]
    assert events[0]["request_id"] == events[1]["request_id"]


@pytest.mark.parametrize(
    ("failure_kind", "event_name", "level"),
    [
        ("exit", "cli_failed", "ERROR"),
        ("interrupt", "cli_interrupted", "WARNING"),
        ("unexpected", "cli_failed", "CRITICAL"),
    ],
)
def test_cli_logs_abnormal_shutdown(
    monkeypatch, log_output, failure_kind, event_name, level
):
    def failure():
        if failure_kind == "exit":
            raise cli.typer.Exit(2)
        if failure_kind == "interrupt":
            raise KeyboardInterrupt()
        raise RuntimeError("secret=hidden")

    monkeypatch.setattr(cli, "app", failure)

    with pytest.raises((cli.typer.Exit, KeyboardInterrupt, RuntimeError)):
        cli.main()

    events = [json.loads(line) for line in log_output.getvalue().splitlines()]
    assert any(
        event["event_name"] == event_name and event["level"] == level
        for event in events
    )
    assert events[-1]["event_name"] == "cli_stopped"
    assert "hidden" not in log_output.getvalue()


def test_transport_errors_include_safe_stack_frames(log_output, client_factory) -> None:
    configure_logging()

    def fail_request(request):
        raise httpx.ConnectError("secret=hidden", request=request)

    transport = httpx.MockTransport(fail_request)
    with client_factory(transport) as client, pytest.raises(httpx.ConnectError):
        client.groups()

    event = json.loads(log_output.getvalue().splitlines()[-1])
    assert event["error_type"] == "ConnectError"
    assert event["stack_trace"]
    assert "hidden" not in log_output.getvalue()


def test_cli_configures_logging_from_environment(monkeypatch, log_output):
    monkeypatch.setenv("KL_ASAP_LOG_LEVEL", "DEBUG")
    monkeypatch.setenv("KL_ASAP_LOG_FORMAT", "text")
    monkeypatch.setenv("KL_ASAP_ENV", "staging")
    monkeypatch.setattr(cli, "app", lambda: None)

    cli.main()

    assert logger.level == logging.DEBUG
    assert "environment=staging" in log_output.getvalue()


@pytest.mark.parametrize("error_type", [OSError, ValueError])
def test_flush_ignores_closed_or_unavailable_destinations(log_output, error_type):
    class BrokenHandler(logging.Handler):
        def flush(self):
            raise error_type("destination unavailable")

    from kl_asap.observability import flush_logging

    handler = BrokenHandler()
    logger.addHandler(handler)
    try:
        flush_logging()
    finally:
        logger.removeHandler(handler)
