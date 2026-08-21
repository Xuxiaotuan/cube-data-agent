from datetime import date

import pytest
from langchain_core.language_models.fake_chat_models import FakeChatModel
from app.agent.graph import build_sales_graph
from app.cube.catalog import SemanticCatalog
from app.cube.contracts import AnalysisPlan
from app.state import async_sqlite_checkpointer


class FakePlannerModel(FakeChatModel):
    def _generate(self, messages, stop=None, run_manager=None, **kwargs):
        return self._llm_type  # pragma: no cover


class FakeCubeClient:
    async def load(self, query):
        return {"data": [{"sales.net_revenue": "434548.00"}]}


def sales_catalog():
    return SemanticCatalog.from_meta({
        "cubes": [{
            "name": "sales",
            "type": "view",
            "measures": [
                {"name": "sales.net_revenue", "type": "number"},
                {"name": "sales.order_count", "type": "number"},
            ],
            "dimensions": [
                {"name": "sales.order_date", "type": "time"},
                {"name": "sales.region", "type": "string"},
            ],
        }],
    })


@pytest.mark.asyncio
async def test_graph_runs_single_sales_query_without_llm_or_database():
    plan = AnalysisPlan(
        intent="metric_lookup",
        metric_concept="销售额",
        date_range=(date(2026, 7, 1), date(2026, 7, 31)),
    )
    graph = build_sales_graph(
        llm=FakeChatModel(),
        cube_client=FakeCubeClient(),
        catalog=sales_catalog(),
        planner=lambda question, context: plan,
    )
    result = await graph.ainvoke({"question": "7月销售额是多少？"})
    assert result["selected_skill"] == "sales_analytics"
    assert result["cube_query"]["measures"] == ["sales.net_revenue"]
    assert result["answer"].startswith("查询完成")


@pytest.mark.asyncio
async def test_graph_persists_semantic_context_by_thread():
    plan = AnalysisPlan(
        intent="metric_lookup",
        metric_concept="销售额",
        date_range=(date(2026, 7, 1), date(2026, 7, 31)),
    )
    async with async_sqlite_checkpointer(":memory:") as saver:
        graph = build_sales_graph(
            llm=FakeChatModel(),
            cube_client=FakeCubeClient(),
            catalog=sales_catalog(),
            planner=lambda question, context: plan,
            checkpointer=saver,
        )
        config = {"configurable": {"thread_id": "thread-1"}}
        first = await graph.ainvoke({"question": "7月销售额是多少？"}, config)
        second = await graph.ainvoke({"question": "继续查看"}, config)
        assert first["semantic_context"]["metric_concept"] == "销售额"
        assert second["semantic_context"]["date_range"] == ["2026-07-01", "2026-07-31"]


@pytest.mark.asyncio
async def test_graph_applies_region_replacement_to_follow_up():
    plan = AnalysisPlan(
        intent="metric_lookup",
        metric_concept="销售额",
        date_range=(date(2026, 7, 1), date(2026, 7, 31)),
    )
    graph = build_sales_graph(
        llm=FakeChatModel(),
        cube_client=FakeCubeClient(),
        catalog=sales_catalog(),
        planner=lambda question, context: plan,
    )
    await graph.ainvoke({"question": "7月销售额是多少？"})
    result = await graph.ainvoke({"question": "换成华东看看"})
    assert result["turn_operation"].kind == "replace_filter"
    assert len(result["cube_query"]["filters"]) == 1
    assert result["cube_query"]["filters"][0]["values"] == ["华东"]
    assert result["evidence_pack"].row_count == 1
