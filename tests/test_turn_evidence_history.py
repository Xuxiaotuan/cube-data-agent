from copy import deepcopy

import pytest

from app.agent.toolkit_factory import build_turn_toolkit
from app.presentation import AnswerCard
from app.agent.skills import SkillRegistry
from app.cube.contracts import AnalysisPlan
from test_react_runtime_hybrid import (
    PRINCIPAL, RecordingCubeCapability, RecordingOntologyCapability,
    call_tool_payload, principal_payload,
)


def make_toolkit(cube=None, ontology=None):
    return build_turn_toolkit(
        question="对比销售与活动", principal=PRINCIPAL,
        request_principal=principal_payload(), cube_capability=cube or RecordingCubeCapability(),
        ontology_capability=ontology or RecordingOntologyCapability(),
        action_service=None, semantic_context=None,
    )


class PeriodCube(RecordingCubeCapability):
    async def invoke(self, *args, **kwargs):
        result = await super().invoke(*args, **kwargs)
        if len(self.calls) == 2:
            pack = result["evidence_pack"]
            pack.time_range = ["2026-06-01", "2026-06-30"]
            pack.result_sets[0].rows[0]["sales.net_revenue"] = "132480.00"
        return result


@pytest.mark.asyncio
async def test_later_queries_preserve_prior_rows_unique_ids_and_periods():
    toolkit, state = make_toolkit(PeriodCube())
    first = await call_tool_payload(toolkit, "query_cube_data")
    first_snapshot = deepcopy(first["untrusted_data"]["evidence_pack"])
    second = await call_tool_payload(toolkit, "query_cube_data")
    assert first["untrusted_data"]["cube_evidence_id"] != second["untrusted_data"]["cube_evidence_id"]
    combined = state.public_cube_result()["evidence_pack"]
    assert [r["rows"][0]["sales.net_revenue"] for r in combined["result_sets"]] == ["151528.00", "132480.00"]
    assert len({r["query_id"] for r in combined["result_sets"]}) == 2
    assert combined["time_range"] == []  # Never manufacture a union-date envelope.
    assert combined["key_values"] == {}
    assert first["untrusted_data"]["evidence_pack"] == first_snapshot


@pytest.mark.asyncio
async def test_finalize_can_select_prior_july_evidence_after_a_june_query():
    toolkit, state = make_toolkit(PeriodCube())
    first = await call_tool_payload(toolkit, "query_cube_data")
    await call_tool_payload(toolkit, "query_cube_data")
    await call_tool_payload(toolkit, "search_business_objects", {"query": "夏季促销"})
    await call_tool_payload(toolkit, "get_object_context", {"object_id": "cn-south", "valid_on": "2026-07-20"})
    await call_tool_payload(toolkit, "get_object_context", {"object_id": "summer-sale", "valid_on": "2026-07-20"})
    await call_tool_payload(toolkit, "get_related_events", {"object_id": "summer-sale", "start_date": "2026-07-01", "end_date": "2026-07-31"})
    await call_tool_payload(toolkit, "finalize_hybrid_analysis", {
        "cube_evidence_id": first["untrusted_data"]["cube_evidence_id"],
    })
    assert not state.errors
    assert state.hybrid_evidence is not None
    assert list(state.hybrid_evidence.cube_evidence.time_range) == ["2026-07-01", "2026-07-31"]
    assert len(state.public_cube_result()["evidence_pack"]["result_sets"]) == 2


@pytest.mark.asyncio
async def test_failure_reports_safe_actionable_code_not_exception_details():
    class FailingCube:
        async def invoke(self, *args, **kwargs):
            raise RuntimeError("secret-token-private-db-url")

    toolkit, _ = make_toolkit(FailingCube())
    response = await call_tool_payload(toolkit, "query_cube_data")
    assert response["untrusted_data"]["code"] == "TOOL_SERVICE_ERROR"
    assert "secret-token" not in str(response)


@pytest.mark.asyncio
async def test_hybrid_period_failure_explains_selecting_a_matching_query():
    toolkit, _ = make_toolkit(PeriodCube())
    await call_tool_payload(toolkit, "query_cube_data")
    await call_tool_payload(toolkit, "query_cube_data")
    await call_tool_payload(toolkit, "search_business_objects", {"query": "夏季促销"})
    await call_tool_payload(toolkit, "get_object_context", {"object_id": "summer-sale", "valid_on": "2026-07-20"})
    response = await call_tool_payload(toolkit, "finalize_hybrid_analysis")
    assert response["untrusted_data"]["code"] == "HYBRID_PERIOD_MISMATCH"
    assert response["turn_progress"]["available_cube_evidence"]


@pytest.mark.asyncio
async def test_hybrid_claim_excludes_unmatched_neighbor_but_keeps_raw_evidence():
    toolkit, state = make_toolkit()
    await call_tool_payload(toolkit, "query_cube_data")
    await call_tool_payload(toolkit, "search_business_objects", {"query": "夏季促销"})
    await call_tool_payload(toolkit, "get_object_context", {"object_id": "cn-south", "valid_on": "2026-07-20"})
    await call_tool_payload(toolkit, "get_object_context", {"object_id": "summer-sale", "valid_on": "2026-07-20"})
    # A retrieved category is context, not proof that the regional query filtered it.
    state.ontology_objects["apparel"] = {"object_id": "apparel", "object_type": "product_category", "name": "服饰", "valid_from": "2020-01-01", "valid_to": None}
    state.dimension_bindings["apparel"] = {"binding_id": "apparel", "object_id": "apparel", "object_type": "product_category", "cube_member_id": "sales.product_category", "cube_filter_value": "服饰", "valid_from": "2020-01-01", "valid_to": None}
    await call_tool_payload(toolkit, "finalize_hybrid_analysis")
    assert not state.errors
    assert "apparel" in state.ontology_objects
    assert {obj.object_id for obj in state.hybrid_evidence.ontology_objects} == {"cn-south", "summer-sale"}


@pytest.mark.asyncio
async def test_repeated_successful_search_reuses_same_turn_snapshot_only():
    ontology = RecordingOntologyCapability()
    toolkit, _ = make_toolkit(ontology=ontology)
    first = await call_tool_payload(toolkit, "search_business_objects", {"query": "夏季促销"})
    second = await call_tool_payload(toolkit, "search_business_objects", {"query": "夏季促销"})
    assert len(ontology.principals) == 1
    assert second["reused_evidence"] is True
    assert first["untrusted_data"] == second["untrusted_data"]
    fresh, _ = make_toolkit(ontology=ontology)
    await call_tool_payload(fresh, "search_business_objects", {"query": "夏季促销"})
    assert len(ontology.principals) == 2


@pytest.mark.asyncio
async def test_selected_empty_query_calculation_keeps_its_source_in_public_answer():
    class EmptyCube(RecordingCubeCapability):
        async def invoke(self, *args, **kwargs):
            result = await super().invoke(*args, **kwargs)
            pack = result["evidence_pack"]
            pack.result_sets[0].rows = []
            pack.result_sets[0].row_count = 0
            pack.row_count = 0
            pack.key_values = {}
            pack.calculations = {"change_percent": None}
            return result

    toolkit, state = make_toolkit(EmptyCube())
    first = await call_tool_payload(toolkit, "query_cube_data")
    await call_tool_payload(toolkit, "query_cube_data")
    await call_tool_payload(toolkit, "get_object_context", {"object_id": "cn-south", "valid_on": "2026-07-20"})
    await call_tool_payload(toolkit, "get_object_context", {"object_id": "summer-sale", "valid_on": "2026-07-20"})
    await call_tool_payload(toolkit, "finalize_hybrid_analysis", {"cube_evidence_id": first["untrusted_data"]["cube_evidence_id"]})
    assert not state.errors
    public = state.public_cube_result()
    card = AnswerCard.from_state({**public, "hybrid_evidence": state.hybrid_evidence}, source_namespace="turn-a")
    ref = next(item for item in card.evidence if item.canonical_id == "cube:calculation:change_percent")
    assert ref.id == "turn-a:cube:calculation:change_percent"
    assert ref.rows == [{"name": "change_percent", "value": None}]
    assert ref.query == state.hybrid_evidence.cube_evidence.model_dump(mode="json")["query_summary"]
    assert public["evidence_pack"]["time_range"] == []
    assert public["evidence_pack"]["key_values"] == {}


@pytest.mark.asyncio
async def test_skill_dimension_limit_returns_actionable_safe_tool_error():
    class LimitedCube:
        async def invoke(self, invocation, principal):
            plan = AnalysisPlan.model_validate(invocation["requested_analysis_plan"])
            registry = SkillRegistry.from_directory()
            registry.validate_plan("sales_analytics", plan)
            raise AssertionError("over-limit query must never execute")

    toolkit, state = make_toolkit(LimitedCube())
    response = await call_tool_payload(toolkit, "query_cube_data", {"analysis_plan": {
        "intent": "period_comparison", "metric_concept": "sales.net_revenue",
        "date_range": ["2026-07-01", "2026-07-31"],
        "dimension_concepts": ["sales.region", "sales.channel", "sales.product_category"],
    }})
    error = response["untrusted_data"]
    assert error["code"] == "CUBE_DIMENSION_LIMIT"
    assert "dimension_concepts" in error["message"]
    assert "2" in error["message"] and "3" in error["message"]
    assert not state.cube_history
