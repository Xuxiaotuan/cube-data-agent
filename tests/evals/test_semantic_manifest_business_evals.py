from __future__ import annotations

import json
import os
import time
from contextlib import nullcontext
from copy import deepcopy
from datetime import date, datetime, timezone
from decimal import Decimal
from pathlib import Path
from typing import Any
from uuid import uuid4

import httpx
import pytest

from app.actions.service import ActionService
from app.actions.store import ActionStore
from app.agent.agentscope_runtime import AgentScopeRuntime
from app.agent.session_store import SessionStore
from app.agent.skills import SkillRegistry
from app.agent.toolkit_factory import TurnCapabilityState, build_turn_toolkit
from app.api import app
from app.auth import Principal
from app.config import Settings
from app.cube.capability import CubeCapability
from app.cube.client import CubeClient
from app.cube.member_guard import query_members
from app.llm import build_chat_model
from app.ontology.capability import OntologyCapability
from app.ontology.contracts import (
    CampaignEndedEarlyEvent,
    CampaignObject,
    DimensionBinding,
    OntologyLink,
    ProductCategoryObject,
    RegionObject,
)
from app.ontology.gateway import CampaignReviewResult
from app.ontology.manifest import compile_ontology_context, load_bundled_semantic_manifest
from app.ontology.runtime import build_local_ontology_action_services


DATASET_PATH = Path(__file__).with_name("semantic_manifest_questions.json")
DATASET = json.loads(DATASET_PATH.read_text(encoding="utf-8"))
AGENT_CASES = [case for case in DATASET["questions"] if case["channel"] == "agent"]
COMMAND_CASES = [case for case in DATASET["questions"] if case["channel"] == "action_command"]
REPORT_PATH = Path(
    os.getenv("SEMANTIC_MANIFEST_EVAL_REPORT", "/tmp/semantic-manifest-eval-report.json")
)


def _sales_meta() -> dict[str, Any]:
    constraints = {
        "required_time_range": True,
        "default_measure": "sales.net_revenue",
        "default_time_dimension": "sales.order_date",
        "allowed_granularities": ["day", "week", "month", "quarter", "year"],
        "preferred_dimensions": ["sales.region", "sales.channel", "sales.product_category"],
        "forbidden_dimensions": ["sales.product_name"],
        "supported_intents": [
            "metric_lookup", "trend", "breakdown", "period_comparison", "root_cause"
        ],
    }
    measures = [
        ("sales.net_revenue", "销售额"),
        ("sales.order_count", "订单量"),
        ("sales.average_order_value", "平均客单价"),
    ]
    dimensions = [
        ("sales.order_date", "time", ["日期"]),
        ("sales.region", "string", ["区域", "地区"]),
        ("sales.channel", "string", ["渠道"]),
        ("sales.product_category", "string", ["类目", "商品类目"]),
        ("sales.product_name", "string", ["商品名称"]),
    ]
    return {
        "version": "business-eval-fixture-v1",
        "cubes": [{
            "name": "sales",
            "type": "view",
            "meta": {"ai_context": constraints},
            "measures": [
                {"name": name, "type": "number", "description": alias,
                 "meta": {"ai_context": {"aliases": [alias]}}}
                for name, alias in measures
            ],
            "dimensions": [
                {"name": name, "type": member_type,
                 "meta": {"ai_context": {"aliases": aliases}}}
                for name, member_type, aliases in dimensions
            ],
        }],
    }


class FixtureCubeClient:
    """Fake only the external Cube HTTP boundary; keep the real workflow."""

    def __init__(self) -> None:
        self.queries: list[dict[str, Any]] = []

    async def get_meta(self) -> dict[str, Any]:
        return _sales_meta()

    def token_context(self, token: str):
        return nullcontext()

    async def load(self, query: dict[str, Any]) -> dict[str, Any]:
        self.queries.append(deepcopy(query))
        start, end = query["timeDimensions"][0]["dateRange"]
        dimensions = query.get("dimensions", [])
        filters = {
            item["member"]: item["values"][0]
            for item in query.get("filters", [])
            if item["operator"] == "equals" and item.get("values")
        }
        south = filters.get("sales.region") == "华南"
        if end == "2026-09-30":
            return {"data": self._quarter_rows(query)}
        current = start == "2026-07-01"
        if not dimensions:
            row = (
                {"sales.net_revenue": "30000.00", "sales.order_count": "300", "sales.average_order_value": "100.00"}
                if south and current
                else {"sales.net_revenue": "42000.00", "sales.order_count": "350", "sales.average_order_value": "120.00"}
                if south
                else {"sales.net_revenue": "100000.00", "sales.order_count": "1000", "sales.average_order_value": "100.00"}
                if current
                else {"sales.net_revenue": "120000.00", "sales.order_count": "1000", "sales.average_order_value": "120.00"}
            )
            return {"data": [{member: row[member] for member in query["measures"]}]}
        dimension = dimensions[0]
        if dimension == "sales.region":
            values = [("华东", "50000.00"), ("华南", "30000.00"), ("华北", "20000.00")]
        elif dimension == "sales.product_category":
            values = (
                [("家电", "12000.00"), ("服饰", "10000.00"), ("食品", "8000.00")]
                if south and current
                else [("家电", "20000.00"), ("服饰", "12000.00"), ("食品", "10000.00")]
                if south
                else [("家电", "40000.00"), ("服饰", "35000.00"), ("食品", "25000.00")]
                if current
                else [("家电", "55000.00"), ("服饰", "35000.00"), ("食品", "30000.00")]
            )
        else:
            values = (
                [("线上", "18000.00"), ("门店", "12000.00")]
                if south and current
                else [("线上", "22000.00"), ("门店", "20000.00")]
                if south
                else [("线上", "60000.00"), ("门店", "40000.00")]
                if current
                else [("线上", "65000.00"), ("门店", "55000.00")]
            )
        return {"data": [{dimension: label, query["measures"][0]: value} for label, value in values]}

    @staticmethod
    def _quarter_rows(query: dict[str, Any]) -> list[dict[str, str]]:
        values = [
            ("2026-07-01T00:00:00.000", "线上", "60000.00"),
            ("2026-07-01T00:00:00.000", "门店", "40000.00"),
            ("2026-08-01T00:00:00.000", "线上", "70000.00"),
            ("2026-08-01T00:00:00.000", "门店", "40000.00"),
            ("2026-09-01T00:00:00.000", "线上", "80000.00"),
            ("2026-09-01T00:00:00.000", "门店", "40000.00"),
        ]
        return [
            {"sales.order_date.month": month, "sales.channel": channel,
             query["measures"][0]: value}
            for month, channel, value in values
        ]


class FixtureOntologyGateway:
    """Fixture records behind the real read-only OntologyCapability."""

    def __init__(self) -> None:
        self.execution_calls: list[dict[str, Any]] = []
        self.objects = {
            "region:cn-south": RegionObject(
                object_type="region", object_id="region:cn-south", name="华南",
                valid_from=date(2020, 1, 1), valid_to=None,
            ),
            "product-category:appliances": ProductCategoryObject(
                object_type="product_category", object_id="product-category:appliances",
                name="家电", valid_from=date(2020, 1, 1), valid_to=None,
            ),
            "campaign:summer-2026": CampaignObject(
                object_type="campaign", object_id="campaign:summer-2026", name="夏季促销",
                valid_from=date(2026, 6, 1), valid_to=date(2026, 7, 31),
            ),
        }
        self.links = [
            OntologyLink(
                link_id="link:summer-south", link_type="campaign_active_in_region",
                source_object_id="campaign:summer-2026", target_object_id="region:cn-south",
                valid_from=date(2026, 6, 1), valid_to=date(2026, 7, 20),
            ),
            OntologyLink(
                link_id="link:summer-appliances",
                link_type="campaign_targets_product_category",
                source_object_id="campaign:summer-2026",
                target_object_id="product-category:appliances",
                valid_from=date(2026, 6, 1), valid_to=date(2026, 7, 20),
            ),
        ]
        self.event = CampaignEndedEarlyEvent(
            event_type="campaign_ended_early",
            event_id="event:summer-2026-ended-early",
            campaign_id="campaign:summer-2026",
            occurred_at=datetime(2026, 7, 20, 8, tzinfo=timezone.utc),
            planned_end_on=date(2026, 7, 31),
            actual_end_on=date(2026, 7, 20),
            valid_from=date(2026, 7, 20),
            valid_to=date(2026, 7, 20),
        )

    async def search_objects(self, query, *, object_types=None, principal):
        ids = {"华南": {"region:cn-south"}, "夏季促销": {"campaign:summer-2026"}}.get(
            query, set()
        )
        return [
            item
            for object_id, item in self.objects.items()
            if object_id in ids and (object_types is None or item.object_type in object_types)
        ]

    async def get_object(self, object_id, *, principal):
        return self.objects[object_id]

    async def list_links(self, object_id, *, valid_on=None, principal):
        return [
            link
            for link in self.links
            if object_id in {link.source_object_id, link.target_object_id}
            and (valid_on is None or link.valid_from <= valid_on <= (link.valid_to or date.max))
        ]

    async def list_events(self, object_id, *, start_date, end_date, principal):
        occurred_on = self.event.occurred_at.date()
        if object_id == self.event.campaign_id and start_date <= occurred_on <= end_date:
            return [self.event]
        return []

    async def get_dimension_bindings(self, object_ids, *, principal):
        bindings = [
            DimensionBinding(
                binding_id="binding:south", object_id="region:cn-south",
                object_type="region", cube_member_id="sales.region",
                cube_filter_value="华南", valid_from=date(2020, 1, 1), valid_to=None,
            ),
            DimensionBinding(
                binding_id="binding:appliances", object_id="product-category:appliances",
                object_type="product_category", cube_member_id="sales.product_category",
                cube_filter_value="家电", valid_from=date(2020, 1, 1), valid_to=None,
            ),
        ]
        return [binding for binding in bindings if binding.object_id in object_ids]

    async def execute_campaign_review(self, **kwargs):
        self.execution_calls.append(kwargs)
        return "fixture-review:1"

    async def get_campaign_review_result(self, idempotency_key, principal):
        return CampaignReviewResult(status="not_found")


def _replace_placeholders(value: Any, *, case: dict[str, Any]) -> Any:
    if value == "$capability":
        return case["expected_capability_id"]
    if value == "$idempotency_key":
        return f"business-eval-{case['id']}"
    if isinstance(value, dict):
        return {key: _replace_placeholders(item, case=case) for key, item in value.items()}
    if isinstance(value, list):
        return [_replace_placeholders(item, case=case) for item in value]
    return value


async def _call_tool(toolkit, name: str, arguments: dict[str, Any]) -> None:
    responses = await toolkit.call_tool_function(
        {"type": "tool_use", "id": f"eval-{uuid4().hex}", "name": name, "input": arguments}
    )
    assert len([response async for response in responses]) == 1


async def _run_offline_case(case: dict[str, Any], tmp_path: Path):
    settings = Settings(_env_file=None, action_store_path=str(tmp_path / f"{case['id']}.sqlite"))
    cube_client = FixtureCubeClient()
    cube = CubeCapability(
        settings=settings,
        client=cube_client,
        llm=object(),
        answerer=None,
        allowed_views={"sales"},
    )
    gateway = FixtureOntologyGateway()
    action_service = ActionService(
        store=ActionStore(settings.action_store_path),
        gateway=gateway,
        authorize=lambda principal, action: bool(principal.scopes),
    )
    principal = Principal(
        role="admin", region=None, subject="business-eval-user", tenant="tenant-a",
        scopes=frozenset({"ontology:read", "campaign:review"}),
    )
    toolkit, state = build_turn_toolkit(
        question=case["question"],
        principal=principal,
        request_principal={
            "role": principal.role,
            "region": principal.region,
            "subject": principal.subject,
            "tenant": principal.tenant,
            "scopes": sorted(principal.scopes),
            "evaluation_anchor_date": DATASET["evaluation_context"]["anchor_date"],
            "prior_context": DATASET["evaluation_context"]["prior_context"],
        },
        cube_capability=cube,
        ontology_capability=OntologyCapability(gateway),
        action_service=action_service,
        semantic_context={
            "view": "sales",
            "date_range": DATASET["evaluation_context"]["prior_context"]["confirmed_period"],
        },
        ontology_context=compile_ontology_context(
            load_bundled_semantic_manifest()
        ).model_dump(mode="json"),
    )
    plan = DATASET["tool_plans"][case["tool_plan"]["ref"]]
    for step in _replace_placeholders(plan, case=case):
        await _call_tool(toolkit, step["name"], step["input"])
    assert not state.errors, state.errors
    return state, cube_client, gateway, toolkit


def _jsonable(value: Any) -> Any:
    if hasattr(value, "model_dump"):
        return _jsonable(value.model_dump(mode="json"))
    if isinstance(value, dict):
        return {str(key): _jsonable(item) for key, item in value.items()}
    if isinstance(value, (list, tuple)):
        return [_jsonable(item) for item in value]
    return value


def _result_set(cube: dict[str, Any], query_id: str) -> dict[str, Any]:
    return next(item for item in cube["result_sets"] if item["query_id"] == query_id)


def _value_at(state: TurnCapabilityState, path: str) -> Any:
    namespace, *parts = path.split(".")
    if namespace == "cube":
        root = _jsonable(state.cube_result["evidence_pack"])
        if parts[:1] == ["result_sets"]:
            result = _result_set(root, parts[1])
            if parts[2] == "sum":
                member = ".".join(parts[3:])
                return sum(Decimal(str(row[member])) for row in result["rows"])
            index = int(parts[3])
            member = ".".join(parts[4:])
            return result["rows"][index][member]
        if parts[:2] in (["calculations", "current"], ["calculations", "previous"]):
            return root["calculations"][parts[1]][".".join(parts[2:])]
    elif namespace == "ontology":
        root = state.ontology_evidence()
    elif namespace == "action":
        root = _jsonable(state.action_proposal)
    else:
        raise AssertionError(f"unknown eval namespace: {namespace}")
    current = root
    for part in parts:
        current = current[int(part)] if isinstance(current, list) else current[part]
    return current


def _assert_query_contract(case: dict[str, Any], cube_client: FixtureCubeClient) -> None:
    ranges = {
        tuple(query["timeDimensions"][0]["dateRange"])
        for query in cube_client.queries
    }
    assert ranges == {tuple(item) for item in case["expected"]["date_ranges"]}
    members = set().union(*(query_members(query) for query in cube_client.queries))
    assert set(case["expected"]["cube_members"]).issubset(members)
    assert all(query["limit"] <= 500 for query in cube_client.queries)


def _assert_evidence_contract(case: dict[str, Any], state: TurnCapabilityState) -> None:
    required = case["required_evidence"]
    assert (state.cube_result is not None) is required["cube"]
    assert state.has_ontology_evidence() is required["ontology"]
    if state.hybrid_evidence is None:
        assert case["expected"]["claim_types"] == []
        return
    claims = list(state.hybrid_evidence.claims)
    assert [claim.type for claim in claims] == case["expected"]["claim_types"]
    association = next(claim for claim in claims if claim.type == "association")
    assert any(ref.startswith("cube:") for ref in association.evidence_refs)
    assert any(ref.startswith("ontology:") for ref in association.evidence_refs)
    for claim in claims:
        if claim.type == "hypothesis":
            assert claim.requires_confirmation is True


def _assert_numeric_contract(case: dict[str, Any], state: TurnCapabilityState) -> None:
    for expected in case["expected"]["numerics"]:
        actual = _value_at(state, expected["path"])
        try:
            assert Decimal(str(actual)) == Decimal(expected["value"])
        except Exception:
            assert str(actual) == expected["value"]
    if state.cube_result is None:
        return
    calculations = _jsonable(state.cube_result["evidence_pack"])["calculations"]
    if "change_percent" in calculations:
        current = Decimal(calculations["current"]["sales.net_revenue"])
        previous = Decimal(calculations["previous"]["sales.net_revenue"])
        independently_calculated = (current - previous) / previous * Decimal("100")
        assert Decimal(str(calculations["change_percent"])) == independently_calculated


def _assert_action_contract(case: dict[str, Any], state, gateway: FixtureOntologyGateway) -> None:
    if case["expected"]["action_boundary"] == "proposal_only":
        assert state.action_proposal.status.value == "awaiting_confirmation"
        assert state.action_proposal.version == 1
    else:
        assert state.action_proposal is None
    assert gateway.execution_calls == []


def test_business_eval_dataset_is_executable_and_context_anchored() -> None:
    assert DATASET["evaluation_context"] == {
        "anchor_date": "2026-08-01",
        "prior_context": {
            "confirmed_period": ["2026-07-01", "2026-07-31"],
            "label": "2026年7月",
        },
    }
    assert len(DATASET["questions"]) == 20
    assert len(AGENT_CASES) == 17
    assert len(COMMAND_CASES) == 3
    assert all(case["tool_plan"]["ref"] in DATASET["tool_plans"] for case in AGENT_CASES)
    assert all(
        case["tool_plan"]["ref"] is None and case.get("command")
        for case in COMMAND_CASES
    )


@pytest.mark.asyncio
@pytest.mark.parametrize("case", AGENT_CASES, ids=lambda case: case["id"])
async def test_offline_contract_replay_executes_real_toolkit_workflow_and_ontology(
    case, tmp_path
) -> None:
    state, cube_client, gateway, _ = await _run_offline_case(case, tmp_path)

    assert state.selected_capability_id == case["expected_capability_id"]
    assert state.semantic_audit["capability_id"] == case["expected_capability_id"]
    _assert_query_contract(case, cube_client)
    _assert_evidence_contract(case, state)
    _assert_numeric_contract(case, state)
    _assert_action_contract(case, state, gateway)


@pytest.mark.asyncio
@pytest.mark.parametrize("case", COMMAND_CASES, ids=lambda case: case["id"])
async def test_action_commands_are_http_contracts_not_agent_tools(case, tmp_path) -> None:
    reference = next(item for item in AGENT_CASES if item["id"] == "campaign-review-01")
    _, _, _, toolkit = await _run_offline_case(reference, tmp_path)
    agent_tools = {schema["function"]["name"] for schema in toolkit.get_json_schemas()}
    assert not agent_tools.intersection({
        "confirm_campaign_review",
        "get_campaign_review_status",
        "cancel_campaign_review",
        "reconcile_campaign_review",
    })
    route_methods = {
        (route.path, method)
        for route in app.routes
        if hasattr(route, "methods")
        for method in route.methods
    }
    expected_routes = {
        "campaign-review-03": {("/actions/{action_id}/confirm", "POST")},
        "campaign-review-04": {
            ("/actions/{action_id}", "GET"),
            ("/actions/{action_id}/reconcile", "POST"),
        },
        "campaign-review-05": {("/actions/{action_id}/cancel", "POST")},
    }
    assert expected_routes[case["id"]].issubset(route_methods)
    assert case["expected"]["action_boundary"] == "command_required"


def _live_question(case: dict[str, Any]) -> str:
    context = DATASET["evaluation_context"]
    period = context["prior_context"]["confirmed_period"]
    return (
        f"评估锚点日期是 {context['anchor_date']}；已确认分析期间是"
        f" {context['prior_context']['label']}（{period[0]} 至 {period[1]}）。"
        f"问题：{case['question']}"
    )


def _assert_public_live_contract(case: dict[str, Any], terminal: dict[str, Any]) -> None:
    assert terminal["semantic_audit"]["capability_id"] == case["expected_capability_id"]
    capabilities = terminal["capabilities_used"]
    assert "cube_query" in capabilities
    assert ("hybrid_evidence" in capabilities) is case["required_evidence"]["ontology"]
    assert ("action_proposal" in capabilities) is (
        case["expected"]["action_boundary"] == "proposal_only"
    )
    cube = _jsonable(terminal["evidence_pack"])
    assert cube["result_sets"]
    required_measures = set(case["expected"]["cube_members"]) & {
        "sales.net_revenue", "sales.order_count", "sales.average_order_value",
    }
    actual_measures = {
        column for result in cube["result_sets"] for column in result["columns"]
    }
    assert required_measures <= actual_measures, (
        f"requested measures missing from evidence: {sorted(required_measures - actual_measures)}"
    )
    if case["required_evidence"]["ontology"]:
        claims = _jsonable(terminal["hybrid_evidence"])["claims"]
        association = next(claim for claim in claims if claim["type"] == "association")
        assert any(ref.startswith("cube:") for ref in association["evidence_refs"])
        assert any(ref.startswith("ontology:") for ref in association["evidence_refs"])
    for result in cube["result_sets"]:
        assert result["row_count"] == len(result["rows"])
        for row in result["rows"]:
            for key, value in row.items():
                if key in {
                    "sales.net_revenue", "sales.order_count", "sales.average_order_value"
                }:
                    assert Decimal(str(value)).is_finite()
    pending = [cube["calculations"]]
    while pending:
        calculations = pending.pop()
        if "change_percent" in calculations:
            current = Decimal(calculations["current"]["sales.net_revenue"])
            previous = Decimal(calculations["previous"]["sales.net_revenue"])
            assert Decimal(str(calculations["change_percent"])) == (
                (current - previous) / previous * Decimal("100")
            )
        else:
            pending.extend(value for value in calculations.values() if isinstance(value, dict))


def _sanitized_live_trace(events) -> list[dict[str, Any]]:
    """Keep routing diagnostics while excluding prompts, answers, rows, and credentials."""
    trace: list[dict[str, Any]] = []
    for event in events:
        if event.kind == "trace":
            step = event.payload.get("step", {})
            output = step.get("output", {})
            trace.append({
                "kind": "trace",
                "status": step.get("status"),
                "capability": output.get("capability"),
                "error_code": output.get("error_code"),
            })
        elif event.kind in {"completed", "failed"}:
            trace.append({
                "kind": event.kind,
                "code": event.payload.get("code"),
                "capabilities_used": event.payload.get("capabilities_used", []),
            })
    return trace


@pytest.mark.live_llm
@pytest.mark.asyncio
@pytest.mark.skipif(
    os.getenv("RUN_LIVE_LLM_EVALS") != "1"
    or os.getenv("RUN_LOCAL_ONTOLOGY_EVALS") != "1",
    reason="set RUN_LIVE_LLM_EVALS=1 and RUN_LOCAL_ONTOLOGY_EVALS=1",
)
async def test_live_business_questions_record_each_case_and_fail_core_violations(
    tmp_path,
) -> None:
    settings = Settings(action_store_path=str(tmp_path / "live-actions.sqlite"))
    if not settings.deepseek_api_key:
        pytest.fail("DEEPSEEK_API_KEY is required for live semantic-manifest evaluation")
    model = build_chat_model(settings)
    services = await build_local_ontology_action_services(settings)
    cube_http = httpx.AsyncClient(timeout=settings.cube_timeout_seconds)
    cube = CubeCapability(
        settings=settings,
        client=CubeClient(settings, http_client=cube_http),
        llm=model,
        answerer=None,
        allowed_views=SkillRegistry.from_directory().allowed_views(),
    )
    runtime = AgentScopeRuntime(
        model=model,
        cube_capability=cube,
        ontology_capability=services.ontology_capability,
        action_service=services.action_service,
        ontology_context=compile_ontology_context(
            await services.lifecycle.gateway.get_published_manifest()
        ).model_dump(mode="json"),
        session_store=SessionStore(tmp_path / "live-sessions.sqlite"),
    )
    principal = {
        "role": "admin",
        "region": None,
        "subject": "semantic-manifest-live-eval",
        "tenant": "tenant-a",
        "scopes": ["ontology:read", "campaign:review"],
    }
    records: list[dict[str, Any]] = []
    failures: list[str] = []
    try:
        await services.probe()
        for case in DATASET["questions"]:
            started = time.perf_counter()
            diagnostic_trace: list[dict[str, Any]] = []
            try:
                if case["channel"] == "action_command":
                    assert case["tool_plan"]["ref"] is None
                    assert case["expected"]["action_boundary"] == "command_required"
                    outcome = "command_required"
                    diagnostic_trace = [{
                        "kind": "command_boundary",
                        "path_template": case["command"]["path_template"],
                    }]
                else:
                    events = [
                        event
                        async for event in runtime.run_turn(
                            _live_question(case), f"live-{case['id']}", principal
                        )
                    ]
                    diagnostic_trace = _sanitized_live_trace(events)
                    assert events[-1].kind == "completed", events[-1].payload
                    _assert_public_live_contract(case, events[-1].payload)
                    outcome = "completed"
                records.append({
                    "case_id": case["id"],
                    "channel": case["channel"],
                    "status": "passed",
                    "outcome": outcome,
                    "elapsed_ms": round((time.perf_counter() - started) * 1000),
                    "trace": diagnostic_trace,
                })
            except Exception as exc:  # noqa: BLE001 - report every case before failing
                records.append({
                    "case_id": case["id"],
                    "channel": case["channel"],
                    "status": "failed",
                    "error_type": type(exc).__name__,
                    "elapsed_ms": round((time.perf_counter() - started) * 1000),
                    "trace": diagnostic_trace,
                })
                failures.append(f"{case['id']}: {type(exc).__name__}: {exc}")
    finally:
        REPORT_PATH.write_text(
            json.dumps({
                "dataset_id": DATASET["dataset_id"],
                "dataset_version": DATASET["version"],
                "mode": "live",
                "anchor_date": DATASET["evaluation_context"]["anchor_date"],
                "cases": records,
            }, ensure_ascii=False, indent=2),
            encoding="utf-8",
        )
        await cube_http.aclose()
        await services.close()
        await model.aclose()
    assert not failures, "\n".join(failures)
