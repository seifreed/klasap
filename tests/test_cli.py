import io
import json
import runpy
import sys

import pytest
from typer.testing import CliRunner

from kl_asap import cli


def _client_stub(calls=None, error=None):
    calls = [] if calls is None else calls

    class ClientStub:
        def __init__(self, _config):
            pass

        def __enter__(self):
            return self

        def __exit__(self, *_args):
            pass

        def __getattr__(self, name):
            if error is not None:
                raise error

            def invoke(*values, **kwargs):
                calls.append((name, *values, *kwargs.values()))
                return type("Response", (), {"text": json.dumps({"ok": True})})()

            return invoke

    return ClientStub


def test_response_output_escapes_terminal_controls(monkeypatch) -> None:
    class TTYBuffer(io.StringIO):
        def isatty(self) -> bool:
            return True

    output = TTYBuffer()
    monkeypatch.setattr(cli.sys, "stdout", output)

    cli._echo_response("a\x1b[2J\x9b31mred\r\nnext\t\u202eélif")

    assert output.getvalue() == ("a\\x1b[2J\\x9b31mred\\x0d\nnext\t\\u202eélif\n")


def test_response_output_preserves_redirected_content(monkeypatch) -> None:
    output = io.StringIO()
    monkeypatch.setattr(cli.sys, "stdout", output)
    response = '{"value":"\\u001b[2J"}\n'

    cli._echo_response(response)

    assert output.getvalue() == response + "\n"


@pytest.mark.parametrize(
    ("args", "expected"),
    [
        (["groups"], ("groups",)),
        (["user-info", "qa@example.com"], ("user_info", "qa@example.com")),
        (
            ["report", "--language", "es", "--email", "a@example.com", "--page", "2"],
            ("report", "es", ["a@example.com"], 2),
        ),
        (
            [
                "create-user",
                "--full-name",
                "QA User",
                "--short-name",
                "QA",
                "--email",
                "qa@example.com",
                "--group-id",
                "6b1852f2f5f9335a6d131ab8",
            ],
            (
                "create_user",
                "QA User",
                "QA",
                "qa@example.com",
                "6b1852f2f5f9335a6d131ab8",
            ),
        ),
        (
            ["update-user", "6b1852f2f5f9335a6d131ab8", "--body", '{"shortName":"QA"}'],
            ("update_user", "6b1852f2f5f9335a6d131ab8", {"shortName": "QA"}),
        ),
        (
            ["delete-user", "6b1852f2f5f9335a6d131ab8"],
            ("delete_user", "6b1852f2f5f9335a6d131ab8"),
        ),
        (
            ["pass-education", "6b1852f2f5f9335a6d131ab8"],
            ("pass_education", "6b1852f2f5f9335a6d131ab8"),
        ),
        (
            ["request", "GET", "openapi/v1/groups", "--params", '{"page":1}'],
            ("request", "GET", "openapi/v1/groups", {"page": 1}, None),
        ),
        (
            ["request", "POST", "openapi/v1/report", "--body", '{"lng":"en"}'],
            ("request", "POST", "openapi/v1/report", None, {"lng": "en"}),
        ),
    ],
)
def test_cli_commands_dispatch(args, expected, monkeypatch) -> None:
    calls = []
    monkeypatch.setattr(cli, "AsapClient", _client_stub(calls))
    monkeypatch.setattr(cli, "load_config", lambda: object())
    result = CliRunner().invoke(cli.app, args)

    assert result.exit_code == 0, result.output
    assert calls == [expected]
    assert json.loads(result.output) == {"ok": True}


@pytest.mark.parametrize(
    "args",
    [
        ["request", "GET", "x", "--params", "[]"],
        ["update-user", "6b1852f2f5f9335a6d131ab8", "--body", "[]"],
    ],
)
def test_cli_rejects_non_object_json_options(args) -> None:
    result = CliRunner().invoke(cli.app, args)

    assert result.exit_code != 0
    assert "JSON object" in result.output


def test_cli_rejects_invalid_request_json() -> None:
    result = CliRunner().invoke(
        cli.app, ["request", "GET", "x", "--params", "not-json"]
    )

    assert result.exit_code != 0
    assert "Invalid value" in result.output


@pytest.mark.parametrize("args", [["groups"], ["request", "GET", "x"]])
def test_cli_reports_request_failures(args, monkeypatch) -> None:
    monkeypatch.setattr(
        cli, "AsapClient", _client_stub(error=RuntimeError("request failed"))
    )
    monkeypatch.setattr(cli, "load_config", lambda: object())
    result = CliRunner().invoke(cli.app, args)

    assert result.exit_code == 1
    assert "Request failed (RuntimeError)" in result.output


def test_module_entry_point_invokes_cli(monkeypatch, capsys) -> None:
    monkeypatch.setattr(sys, "argv", ["kl-asap", "--help"])
    monkeypatch.delitem(sys.modules, "kl_asap.cli")

    with pytest.raises(SystemExit) as exc_info:
        runpy.run_module("kl_asap.cli", run_name="__main__")

    assert exc_info.value.code == 0
    assert "Call the Kaspersky ASAP API" in capsys.readouterr().out
