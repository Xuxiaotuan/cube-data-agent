from app.cube.catalog import SemanticCatalog
from app.cube.tools import CubeTools


def test_search_semantic_members_uses_view_metadata():
    catalog = SemanticCatalog.from_meta({
        "cubes": [{
            "name": "sales", "type": "view",
            "measures": [{"name": "sales.net_revenue", "description": "净销售额"}],
            "dimensions": [{"name": "sales.region", "description": "区域"}],
        }]
    })
    tools = CubeTools(client=None, catalog=catalog, allowed_views={"sales"})
    matches = tools.search_semantic_members("区域")
    assert matches[0]["name"] == "sales.region"
