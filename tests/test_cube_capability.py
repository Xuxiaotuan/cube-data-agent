from types import SimpleNamespace

import pytest

from app.cube.capability import CubeCapability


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
    graph_calls = []

    async def fake_invoke(state, config=None):
        graph_calls.append((state, config))
        return {"answer": "ok"}

    monkeypatch.setattr(
        "app.cube.capability.build_cube_data_graph",
        lambda **kwargs: SimpleNamespace(ainvoke=fake_invoke),
    )
    capability = CubeCapability(
        settings=SimpleNamespace(cube_token_ttl_seconds=300, cube_api_secret="secret"),
        client=client,
        llm=object(),
        checkpointer=object(),
        answerer=object(),
        allowed_views={"sales"},
    )

    assert client.meta_calls == 0
    with capability.principal_context(SimpleNamespace(role="admin", region=None)):
        result = await capability.invoke({"question": "q"}, {})

    assert result == {"answer": "ok"}
    assert client.meta_calls == 1
    assert len(client.tokens) == 1
    assert graph_calls[0][0]["question"] == "q"
