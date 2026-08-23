import pytest

from app.config import Settings
from app.cube.client import CubeClient, CubeClientError


class FakeAsyncHttpClient:
    def __init__(self):
        self.closed = False

    async def aclose(self):
        self.closed = True


@pytest.mark.asyncio
async def test_cube_client_closes_injected_shared_http_client():
    http_client = FakeAsyncHttpClient()
    client = CubeClient(Settings(), http_client=http_client)
    await client.aclose()
    assert http_client.closed is True


def test_cube_client_requires_request_token_before_network_access():
    client = CubeClient(Settings())

    with pytest.raises(CubeClientError, match="authorization context"):
        client._headers()
