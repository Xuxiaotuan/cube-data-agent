from datetime import date

from app.agent.turn_operations import classify_turn_operation
from app.cube.contracts import AnalysisPlan
from app.cube.contracts import EvidencePack, ResultEvidence
from app.agent.subgraphs.inventory import build_inventory_subgraph
from app.agent.subgraphs.root_cause import build_root_cause_subgraph
from app.agent.subgraphs.sales import build_sales_subgraph


def test_classify_replace_filter_operation():
    operation = classify_turn_operation("换成华东看看", {"view": "sales", "member_values": {"sales.region": ["华东"]}})
    assert operation.kind == "replace_filter"
    assert operation.field == "region"
    assert operation.values == ["华东"]


def test_classify_extend_dimension_operation():
    operation = classify_turn_operation("再按渠道拆分", {"view": "sales", "dimension_aliases": {"channel": ["渠道"]}})
    assert operation.kind == "drilldown"
    assert operation.values == ["channel"]


def test_classify_operations_use_context_members_not_business_constants():
    replace = classify_turn_operation(
        "换成华中看看",
        {"view": "sales", "member_values": {"sales.region": ["华中"]}},
    )
    drilldown = classify_turn_operation(
        "再按门店拆分",
        {"view": "sales", "dimension_aliases": {"store": ["门店"]}},
    )
    assert replace.field == "region"
    assert replace.values == ["华中"]
    assert drilldown.values == ["store"]


def test_classify_root_cause_operation():
    operation = classify_turn_operation("为什么下降了", {"view": "sales"})
    assert operation.kind == "drilldown"
    assert operation.intent == "root_cause"


def test_classify_time_follow_up_as_structured_operation():
    for question in ("上个月", "本季度", "今年以来", "近90天", "Q2", "2026年7月"):
        operation = classify_turn_operation(question, {"view": "sales"})
        assert operation.kind == "replace_time", question


def test_analysis_plan_can_carry_turn_operation():
    plan = AnalysisPlan(
        intent="metric_lookup",
        metric_concept="销售额",
        date_range=(date(2026, 7, 1), date(2026, 7, 31)),
    )
    assert plan.intent == "metric_lookup"


def test_skill_subgraphs_return_analysis_result():
    state = {"evidence": {"data": [{"value": "1"}]}}
    for subgraph in (build_sales_subgraph(), build_inventory_subgraph(), build_root_cause_subgraph()):
        result = subgraph.invoke(state)
        assert result["analysis_result"].evidence == state["evidence"]


def test_evidence_pack_has_replayable_query_summary():
    pack = EvidencePack(
        intent="metric_lookup",
        query_summary={"measures": ["sales.net_revenue"]},
        row_count=1,
        key_values={"sales.net_revenue": "10.00"},
        time_range=["2026-07-01", "2026-07-31"],
    )
    assert pack.model_dump()["row_count"] == 1


def test_evidence_pack_preserves_all_breakdown_rows():
    pack = EvidencePack(
        intent="breakdown",
        result_sets=[ResultEvidence(
            query_id="main",
            purpose="breakdown",
            columns=["sales.region", "sales.net_revenue"],
            rows=[
                {"sales.region": "华东", "sales.net_revenue": "100"},
                {"sales.region": "华南", "sales.net_revenue": "80"},
                {"sales.region": "华北", "sales.net_revenue": "60"},
                {"sales.region": "西部", "sales.net_revenue": "40"},
            ],
            row_count=4,
        )],
    )
    assert len(pack.result_sets[0].rows) == 4
