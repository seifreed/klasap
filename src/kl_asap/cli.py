"""Command-line interface for the ASAP API."""

from __future__ import annotations

import json
import sys
import uuid
from collections.abc import Callable
from typing import NoReturn

import httpx
import typer

from .client import AsapClient
from .config import load_config
from .observability import (
    bind_request_id,
    configure_logging,
    flush_logging,
    logger,
    safe_stack_trace,
)

app = typer.Typer(help="Call the Kaspersky ASAP API.")
_BIDI_CONTROLS = frozenset(
    "\u061c\u200e\u200f\u202a\u202b\u202c\u202d\u202e\u2066\u2067\u2068\u2069"
)


def _echo_response(text: str) -> None:
    if sys.stdout.isatty():
        text = "".join(
            (
                character
                if character in "\n\t"
                or not (
                    ord(character) < 32
                    or 127 <= ord(character) <= 159
                    or character in _BIDI_CONTROLS
                )
                else (
                    f"\\x{ord(character):02x}"
                    if ord(character) <= 255
                    else f"\\u{ord(character):04x}"
                )
            )
            for character in text
        )
    typer.echo(text)


def _parse_json(value: str) -> object:
    try:
        return json.loads(value)
    except ValueError as exc:
        raise typer.BadParameter(str(exc)) from exc


def _parse_json_object(value: str, option: str) -> dict[str, object]:
    payload = _parse_json(value)
    if not isinstance(payload, dict):
        raise typer.BadParameter(f"{option} must be a JSON object")
    return payload


@app.command()
def request(
    method: str = typer.Argument(..., help="HTTP method"),
    path: str = typer.Argument(..., help="Relative API path"),
    params: str | None = typer.Option(
        None, "--params", help="Query parameters as JSON"
    ),
    body: str | None = typer.Option(None, "--body", help="Request body as JSON"),
) -> None:
    """Send an authenticated API request."""
    query = _parse_json_object(params, "--params") if params else None
    payload = _parse_json(body) if body else None
    try:
        _echo_response(
            _execute(
                lambda client: client.request(
                    method, path, params=query, json_body=payload
                )
            )
        )
    except Exception as exc:  # noqa: BLE001 - CLI boundary presents safe failures.
        _request_failed(exc)


def _execute(call: Callable[[AsapClient], httpx.Response]) -> str:
    with AsapClient(load_config()) as client:
        return call(client).text


def _show(call: Callable[[AsapClient], httpx.Response]) -> None:
    try:
        _echo_response(_execute(call))
    except Exception as exc:  # noqa: BLE001 - CLI boundary presents safe failures.
        _request_failed(exc)


def _request_failed(error: Exception) -> NoReturn:
    typer.echo(f"Request failed ({type(error).__name__})", err=True)
    raise typer.Exit(1) from error


@app.command()
def groups() -> None:
    """List training groups."""
    _show(lambda client: client.groups())


@app.command("user-info")
def user_info(email: str = typer.Argument(...)) -> None:
    """Get a user's portal link."""
    _show(lambda client: client.user_info(email))


@app.command()
def report(
    language: str = typer.Option("en", "--language", "-l"),
    email: list[str] | None = typer.Option(None, "--email"),
    page: int | None = typer.Option(None, min=1),
) -> None:
    """Generate a user training report."""
    _show(lambda client: client.report(language=language, emails=email, page=page))


@app.command("create-user")
def create_user(
    full_name: str = typer.Option(..., "--full-name"),
    short_name: str = typer.Option(..., "--short-name"),
    email: str = typer.Option(..., "--email"),
    group_id: str = typer.Option(..., "--group-id"),
) -> None:
    """Create a user and assign a training group."""
    _show(
        lambda client: client.create_user(
            full_name=full_name, short_name=short_name, email=email, group_id=group_id
        )
    )


@app.command("update-user")
def update_user(
    user_id: str = typer.Argument(...),
    body: str = typer.Option(..., "--body", help="Update fields as a JSON object"),
) -> None:
    """Update a user or move them to another group."""
    payload = _parse_json_object(body, "--body")
    _show(lambda client: client.update_user(user_id, payload))


@app.command("delete-user")
def delete_user(user_id: str = typer.Argument(...)) -> None:
    """Delete a user from the company."""
    _show(lambda client: client.delete_user(user_id))


@app.command("pass-education")
def pass_education(group_id: str = typer.Argument(...)) -> None:
    """Complete group courses and issue certificates without notifications."""
    _show(lambda client: client.pass_education(group_id))


def main() -> None:
    """Configure process logging and ensure handlers flush during CLI shutdown."""
    configure_logging()
    with bind_request_id(uuid.uuid4().hex):
        logger.info(
            "CLI process started",
            extra={"component": "cli", "event_name": "cli_started"},
        )
        try:
            app()
        except (typer.Exit, SystemExit) as exc:
            if getattr(exc, "exit_code", getattr(exc, "code", 0)):
                logger.error(
                    "CLI process exited with an error",
                    extra={
                        "component": "cli",
                        "event_name": "cli_failed",
                        "error_type": type(exc).__name__,
                    },
                )
            raise
        except KeyboardInterrupt:
            logger.warning(
                "CLI process interrupted",
                extra={"component": "cli", "event_name": "cli_interrupted"},
            )
            raise
        except Exception as exc:
            logger.critical(
                "CLI process failed unexpectedly",
                extra={
                    "component": "cli",
                    "event_name": "cli_failed",
                    "error_type": type(exc).__name__,
                    "stack_trace": safe_stack_trace(exc),
                },
            )
            raise
        finally:
            logger.info(
                "CLI process stopped",
                extra={"component": "cli", "event_name": "cli_stopped"},
            )
            flush_logging()


if __name__ == "__main__":
    main()
