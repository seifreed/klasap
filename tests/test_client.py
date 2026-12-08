import json

import httpx
import pytest

from kl_asap.client import _validate_id


def test_validate_id_accepts_lowercase_hex_id() -> None:
    assert _validate_id("6b1852f2f5f9335a6d131ab8") == "6b1852f2f5f9335a6d131ab8"


@pytest.mark.parametrize("value", ["", "ABCDEF0123456789abcdef01", "short"])
def test_validate_id_rejects_invalid_id(value: str) -> None:
    with pytest.raises(ValueError):
        _validate_id(value)


def test_request_rejects_absolute_or_parent_paths(client_factory) -> None:
    requests = []

    def handler(request):
        requests.append(request)
        return httpx.Response(200)

    with client_factory(httpx.MockTransport(handler)) as client:
        for path in (
            "../private",
            "/openapi/v1/groups",
            "",
            "https://attacker.example/collect",
            "//attacker.example/collect",
            "openapi/%2e%2e/private",
            "openapi\\private",
            "openapi/v1/groups?",
        ):
            with pytest.raises(ValueError):
                client.request("GET", path)
        with pytest.raises(ValueError):
            client.request("GET\r\nHost: attacker", "openapi/v1/groups")
    assert requests == []


@pytest.mark.parametrize(
    ("call", "method", "path", "body"),
    [
        (lambda client: client.groups(), "GET", "/openapi/v1/groups", None),
        (
            lambda client: client.user_info("qa@example.com"),
            "POST",
            "/openapi/v1/users/info",
            {"email": "qa@example.com"},
        ),
        (
            lambda client: client.create_user(
                full_name="QA User",
                short_name="QA",
                email="qa@example.com",
                group_id="6b1852f2f5f9335a6d131ab8",
            ),
            "POST",
            "/openapi/v1/users",
            {
                "user": {
                    "fullName": "QA User",
                    "shortName": "QA",
                    "email": "qa@example.com",
                },
                "group": {"id": "6b1852f2f5f9335a6d131ab8"},
            },
        ),
        (
            lambda client: client.report(
                language="en", emails=["qa@example.com"], page=2
            ),
            "POST",
            "/openapi/v1/report",
            {"lng": "en", "email": ["qa@example.com"], "page": 2},
        ),
        (
            lambda client: client.update_user(
                "6b1852f2f5f9335a6d131ab8", {"shortName": "Updated"}
            ),
            "PATCH",
            "/openapi/v1/user/6b1852f2f5f9335a6d131ab8",
            {"shortName": "Updated"},
        ),
        (
            lambda client: client.delete_user("6b1852f2f5f9335a6d131ab8"),
            "DELETE",
            "/openapi/v1/user/6b1852f2f5f9335a6d131ab8",
            None,
        ),
        (
            lambda client: client.pass_education("6b1852f2f5f9335a6d131ab8"),
            "POST",
            "/openapi/v1/groups/6b1852f2f5f9335a6d131ab8/pass-education",
            None,
        ),
    ],
)
def test_api_methods_send_documented_requests(
    call, method, path, body, client_factory
) -> None:
    requests: list[httpx.Request] = []

    def handler(request: httpx.Request) -> httpx.Response:
        requests.append(request)
        return httpx.Response(200, json={"ok": True})

    with client_factory(httpx.MockTransport(handler)) as client:
        call(client)

    request = requests[0]
    assert request.method == method
    assert request.url.path == path
    assert request.headers["Authorization"] == "Bearer test-token"
    if body is not None:
        assert json.loads(request.content) == body


def test_report_omits_optional_filters(client_factory) -> None:
    requests: list[httpx.Request] = []
    transport = httpx.MockTransport(
        lambda request: requests.append(request) or httpx.Response(200)
    )
    with client_factory(transport) as client:
        client.report(language="en")

    assert json.loads(requests[0].content) == {"lng": "en"}


def test_report_includes_optional_values_independently(client_factory) -> None:
    requests: list[httpx.Request] = []
    transport = httpx.MockTransport(
        lambda request: requests.append(request) or httpx.Response(200)
    )
    with client_factory(transport) as client:
        client.report(language="es", emails=["qa@example.com"])
        client.report(language="es", page=2)

    assert json.loads(requests[0].content) == {
        "lng": "es",
        "email": ["qa@example.com"],
    }
    assert json.loads(requests[1].content) == {"lng": "es", "page": 2}


def test_request_raises_for_http_errors(client_factory) -> None:
    transport = httpx.MockTransport(lambda _: httpx.Response(503))
    with client_factory(transport) as client, pytest.raises(httpx.HTTPStatusError):
        client.request("get", "openapi/v1/groups")
