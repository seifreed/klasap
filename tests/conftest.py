from typing import Protocol

import httpx
import pytest

from kl_asap.client import AsapClient
from kl_asap.config import Config


class ClientFactory(Protocol):
    def __call__(
        self, transport: httpx.BaseTransport, *, api_key: str = "test-token"
    ) -> AsapClient: ...


@pytest.fixture
def client_factory() -> ClientFactory:
    def create(
        transport: httpx.BaseTransport, *, api_key: str = "test-token"
    ) -> AsapClient:
        client = AsapClient(Config("https://example.test", api_key))
        client._client.close()
        client._client = httpx.Client(
            base_url="https://example.test/",
            headers={"Authorization": f"Bearer {api_key}"},
            transport=transport,
        )
        return client

    return create
