from types import SimpleNamespace

import pytest

from app.cube.capability import CubeCapability
from app.auth import Principal


class FakeCubeClient:
    def __init__(self):
        self.meta_calls = 0
        self.tokens: list[str] = []

    async def get_meta(self):
        self.meta_calls += 1
        return {
            "cubes": [
                {
                    "name": "sales",
                    "type": "view",
                    "measures": [{"name": "sales.net_revenue", "meta": {}}],
                    "dimensions": [{"name": "sales.order_date", "meta": {}}],
                }
            ]
        }

    def token_context(self, token):
        class Context:
            def __enter__(inner_self):
                self.tokens.append(token)

            def __exit__(inner_self, *_):
                return False

        return Context()


@pytest.mark.asyncio
async def test_cube_capability_loads_metadata_only_when_invoked(monkeypatch):
    client = FakeCubeClient()
    workflow_calls = []

    async def fake_workflow(state):
        workflow_calls.append(state)
        return {"answer": "ok", "evidence_pack": {"row_count": 1}}

    monkeypatch.setattr(
        "app.cube.capability.build_cube_data_workflow",
        lambda **kwargs: fake_workflow,
    )
    capability = CubeCapability(
        settings=SimpleNamespace(
            cube_token_ttl_seconds=300,
            cube_api_secret="development-only-cube-secret-32-bytes",
        ),
        client=client,
        llm=object(),
        answerer=None,
        allowed_views={"sales"},
    )

    assert client.meta_calls == 0
    result = await capability.invoke(
        {"question": "q"},
        Principal(role="admin", region=None),
    )

    assert result == {"answer": "ok", "evidence_pack": {"row_count": 1}}
    assert client.meta_calls == 1
    assert len(client.tokens) == 1
    assert workflow_calls == [{"question": "q"}]
