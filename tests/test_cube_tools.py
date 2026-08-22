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


def test_catalog_builds_prompt_context_from_view_and_member_ai_context():
    catalog = SemanticCatalog.from_meta({
        "cubes": [{
            "name": "sales", "type": "view", "description": "销售分析",
            "meta": {"ai_context": "只分析已完成订单"},
            "measures": [{"name": "sales.net_revenue", "description": "净销售额", "meta": {"ai_context": "扣除退款"}}],
            "dimensions": [{"name": "sales.region", "description": "区域"}],
        }]
    })
    context = catalog.build_prompt_context({"sales"})
    assert "只分析已完成订单" in context
    assert "扣除退款" in context
