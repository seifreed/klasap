"""HTTP client for explicit ASAP API paths."""

from __future__ import annotations

import re
from typing import Any, Self
from urllib.parse import unquote, urlsplit

import httpx

from .config import Config
from .observability import observe_api_request


def _operation_name(method: str, path: str) -> str:
    route = path.split("?", 1)[0].strip("/")
    known = {
        ("GET", "openapi/v1/groups"): "list_groups",
        ("POST", "openapi/v1/users/info"): "get_user_info",
        ("POST", "openapi/v1/users"): "create_user",
        ("POST", "openapi/v1/report"): "generate_report",
    }
    if (method.upper(), route) in known:
        return known[(method.upper(), route)]
    if re.fullmatch(r"openapi/v1/user/[a-z0-9]{24}", route):
        return "modify_user"
    if re.fullmatch(r"openapi/v1/groups/[a-z0-9]{24}/pass-education", route):
        return "complete_group_education"
    return "custom_api_request"


class AsapClient:
    """Small synchronous client; paths and operations follow the API contract."""

    def __init__(self, config: Config, *, timeout: float = 30.0) -> None:
        self._client = httpx.Client(
            base_url=config.url + "/",
            headers={"Authorization": f"Bearer {config.api_key}"},
            timeout=timeout,
        )

    def request(
        self,
        method: str,
        path: str,
        *,
        params: dict[str, Any] | None = None,
        json_body: Any = None,
    ) -> httpx.Response:
        """Send a request to a relative API path and raise on HTTP errors."""
        parsed_path = urlsplit(path)
        decoded_path = unquote(parsed_path.path)
        if (
            not path
            or parsed_path.scheme
            or parsed_path.netloc
            or parsed_path.query
            or parsed_path.fragment
            or "?" in path
            or "#" in path
            or path.startswith("/")
            or "\\" in path
            or any(ord(character) <= 32 or ord(character) == 127 for character in path)
            or ".." in decoded_path.split("/")
            or not re.fullmatch(r"[!#$%&'*+-.^_`|~0-9A-Za-z]+", method)
        ):
            raise ValueError("API path must be a safe relative path")
        with observe_api_request(
            _operation_name(method, path), method.upper()
        ) as event:
            response = self._client.request(
                method.upper(), path, params=params, json=json_body
            )
            event["status_code"] = response.status_code
            response.raise_for_status()
            return response

    def groups(self) -> httpx.Response:
        """List training groups available to the token."""
        return self.request("GET", "openapi/v1/groups")

    def user_info(self, email: str) -> httpx.Response:
        """Get a user's portal link by email."""
        return self.request("POST", "openapi/v1/users/info", json_body={"email": email})

    def create_user(
        self, *, full_name: str, short_name: str, email: str, group_id: str
    ) -> httpx.Response:
        """Create a user and assign them to a training group."""
        return self.request(
            "POST",
            "openapi/v1/users",
            json_body={
                "user": {
                    "fullName": full_name,
                    "shortName": short_name,
                    "email": email,
                },
                "group": {"id": group_id},
            },
        )

    def report(
        self, *, language: str, emails: list[str] | None = None, page: int | None = None
    ) -> httpx.Response:
        """Generate a user training report (up to 500 records per page)."""
        body: dict[str, object] = {"lng": language}
        if emails is not None:
            body["email"] = emails
        if page is not None:
            body["page"] = page
        return self.request("POST", "openapi/v1/report", json_body=body)

    def update_user(self, user_id: str, body: dict[str, object]) -> httpx.Response:
        """Update user information or move the user to another group."""
        return self.request(
            "PATCH", f"openapi/v1/user/{_validate_id(user_id)}", json_body=body
        )

    def delete_user(self, user_id: str) -> httpx.Response:
        """Delete a company user."""
        return self.request("DELETE", f"openapi/v1/user/{_validate_id(user_id)}")

    def pass_education(self, group_id: str) -> httpx.Response:
        """Complete assigned courses and issue certificates for a group."""
        return self.request(
            "POST", f"openapi/v1/groups/{_validate_id(group_id)}/pass-education"
        )

    def close(self) -> None:
        """Close the underlying HTTP connection pool."""
        self._client.close()

    def __enter__(self) -> Self:
        return self

    def __exit__(self, *_: object) -> None:
        self.close()


def _validate_id(value: str) -> str:
    if not re.fullmatch(r"[a-z0-9]{24}", value):
        raise ValueError("ASAP IDs must contain exactly 24 lowercase letters or digits")
    return value
