import pytest

from app.cube.tools import CubeTools
from app.cube.catalog import SemanticCatalog


class FakeClient:
    async def load(self, query):
        return {"data": [{"sales.region": "华东"}]}


def test_cube_tools_exposes_only_validated_query_path():
    tools = CubeTools(client=FakeClient(), catalog=object(), allowed_views={"sales"})
    assert hasattr(tools, "validate_cube_query")
    assert hasattr(tools, "execute_cube_query")
    assert not hasattr(tools, "execute_sql")


@pytest.mark.asyncio
async def test_execute_query_returns_tool_metadata():
    from app.cube.contracts import CubeQuery

    catalog = SemanticCatalog.from_meta({"cubes": [{"name": "sales", "type": "view", "measures": [{"name": "sales.net_revenue"}]}]})
    tools = CubeTools(client=FakeClient(), catalog=catalog, allowed_views={"sales"})
    result = await tools.execute_cube_query_with_metadata(CubeQuery(measures=["sales.net_revenue"]))
    assert result["tool"] == "execute_cube_query"
    assert result["data"][0]["sales.region"] == "华东"
    assert "tool_call_id" in result
