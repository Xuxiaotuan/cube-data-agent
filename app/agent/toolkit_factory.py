from __future__ import annotations

import inspect
import json
from copy import deepcopy
from collections.abc import Callable, Mapping
from dataclasses import dataclass, field, replace
from datetime import date
from typing import Any, Awaitable, cast, get_args
from urllib.parse import quote
from uuid import uuid4

from agentscope.message import TextBlock
from agentscope.tool import Toolkit, ToolResponse
from pydantic import TypeAdapter

from app.auth import Principal
from app.agent.skills import SkillDimensionLimitError
from app.cube.contracts import AnalysisPlan, CubeAnalysisRequest, EvidencePack
from app.cube.member_guard import query_members, require_members, result_members_for_query
from app.evidence.composer import compose_hybrid_evidence
from app.evidence.contracts import Claim, HybridEvidencePack, SemanticAuditContext
from app.evidence.validation import matching_cube_bindings
from app.ontology.contracts import (
    BusinessObject,
    DimensionBinding,
    OntologyEvent,
    OntologyLink,
    ObjectType,
)

_OBJECT_ADAPTER = TypeAdapter(BusinessObject)
_EVENT_ADAPTER = TypeAdapter(OntologyEvent)
_OBJECT_TYPES = set(get_args(ObjectType))
_CAMPAIGN_REVIEW_ACTION_TYPE = "campaign_review_proposal"
_CAPABILITY_TITLES = {
    "semantic_selection": "业务能力选择",
    "cube_query": "Cube 数据查询",
    "ontology_search": "业务对象检索",
    "ontology_context": "业务对象上下文",
    "ontology_events": "业务事件查询",
    "hybrid_evidence": "联合证据校验",
    "action_proposal": "业务动作建议",
}


@dataclass
class TurnCapabilityState:
    ontology_context: Mapping[str, Any] | None = None
    selected_capability_id: str | None = None
    semantic_audit: dict[str, Any] | None = None
    cube_result: dict[str, Any] | None = None
    cube_history: dict[str, dict[str, Any]] = field(default_factory=dict)
    read_cache: dict[tuple[str, str], Any] = field(default_factory=dict)
    hybrid_evidence: HybridEvidencePack | None = None
    action_proposal: Any | None = None
    ontology_objects: dict[str, dict[str, Any]] = field(default_factory=dict)
    ontology_links: dict[str, dict[str, Any]] = field(default_factory=dict)
    ontology_events: dict[str, dict[str, Any]] = field(default_factory=dict)
    dimension_bindings: dict[str, dict[str, Any]] = field(default_factory=dict)
    ledger: list[dict[str, str]] = field(default_factory=list)
    errors: dict[str, Exception] = field(default_factory=dict)
    on_record: Callable[[dict[str, str]], None] | None = None

    def archive_cube_result(self, result: dict[str, Any]) -> str:
        evidence_id = f"query_{len(self.cube_history) + 1}"
        snapshot = deepcopy(result)
        pack = _jsonable(snapshot["evidence_pack"])
        if self.cube_history:
            mapping = {item["query_id"]: f"{evidence_id}.{item['query_id']}" for item in pack["result_sets"]}
            for item in pack["result_sets"]:
                item["query_id"] = mapping[item["query_id"]]
            query = pack["query_summary"].get("query")
            if isinstance(query, list):
                for spec in query:
                    for key in ("name", "query_id"):
                        if spec.get(key) in mapping:
                            spec[key] = mapping[spec[key]]
        snapshot["evidence_pack"] = pack
        self.cube_history[evidence_id] = snapshot
        self.cube_result = snapshot
        return evidence_id

    def public_cube_result(self) -> dict[str, Any] | None:
        if len(self.cube_history) < 2:
            return self.cube_result
        packs = [item["evidence_pack"] for item in self.cube_history.values()]
        specs = []
        for pack in packs:
            query = pack["query_summary"].get("query")
            if isinstance(query, list):
                specs.extend({**spec, "semantic_context": pack["semantic_context"]} for spec in query)
            elif isinstance(query, dict):
                specs.extend({"name": item["query_id"], "query_id": item["query_id"],
                    "query": query, "semantic_context": pack["semantic_context"]}
                    for item in pack["result_sets"])
        combined = EvidencePack(
            intent="multi_query", query_summary={"query": specs},
            result_sets=[row for pack in packs for row in pack["result_sets"]],
            row_count=sum(pack["row_count"] for pack in packs),
            # Independent queries must not share unqualified numbers or dates.
            calculations={key: value["evidence_pack"]["calculations"]
                for key, value in self.cube_history.items() if value["evidence_pack"]["calculations"]},
        )
        return {**(self.cube_result or {}), "evidence_pack": combined.model_dump(mode="json"),
            "cube_queries": specs}

    def record(self, capability: str, trace_id: str, status: str, error_code: str | None = None) -> None:
        self.ledger.append(
            {
                "trace_id": trace_id,
                "capability": capability,
                "title": _CAPABILITY_TITLES[capability],
                "status": status,
            }
        )
        if error_code is not None:
            self.ledger[-1]["error_code"] = error_code
        if self.on_record is not None:
            self.on_record(self.ledger[-1])

    def select_capability(self, capability: Mapping[str, Any]) -> None:
        capability_id = str(capability["capability_id"])
        if self.selected_capability_id not in {None, capability_id}:
            raise ValueError("semantic capability cannot change during one turn")
        identity = (self.ontology_context or {}).get("identity")
        if not isinstance(identity, Mapping):
            raise ValueError("ontology context identity is unavailable")
        self.selected_capability_id = capability_id
        self.semantic_audit = {
            "manifest_id": str(identity["manifest_id"]),
            "manifest_version": int(identity["version"]),
            "manifest_hash": str(identity["content_hash"]),
            "capability_id": capability_id,
        }

    def capabilities_used(self) -> list[str]:
        used: list[str] = []
        for item in self.ledger:
            capability = item["capability"]
            if item["status"] == "completed" and capability not in used:
                used.append(capability)
        return used

    def has_ontology_evidence(self) -> bool:
        return bool(
            self.ontology_objects
            or self.ontology_links
            or self.ontology_events
            or self.dimension_bindings
        )

    def used_ontology_capability(self) -> bool:
        return any(
            item["status"] == "completed" and item["capability"].startswith("ontology_")
            for item in self.ledger
        )

    def ontology_evidence(self) -> dict[str, list[dict[str, Any]]]:
        return {
            "objects": list(self.ontology_objects.values()),
            "links": list(self.ontology_links.values()),
            "events": list(self.ontology_events.values()),
            "dimension_bindings": list(self.dimension_bindings.values()),
        }

    def begin_evidence_mutation(self) -> None:
        if self.action_proposal is not None:
            raise ValueError("evidence cannot change after an action proposal")
        self.hybrid_evidence = None

    def require_clean_evidence_sources(self) -> None:
        source_errors = {
            "cube_query",
            "ontology_search",
            "ontology_context",
            "ontology_events",
        }.intersection(self.errors)
        if source_errors:
            raise ValueError("hybrid evidence requires successful source retries")


def _jsonable(value: Any) -> Any:
    if hasattr(value, "model_dump"):
        return _jsonable(value.model_dump(mode="json"))
    if isinstance(value, Mapping):
        return {str(key): _jsonable(item) for key, item in value.items()}
    if isinstance(value, (list, tuple, set, frozenset)):
        return [_jsonable(item) for item in value]
    return value


def _response(untrusted_data: Any, *, capability: str, trace_id: str, state: TurnCapabilityState, reused: bool = False) -> ToolResponse:
    has_cube = state.cube_result is not None and not state.cube_result.get("needs_clarification")
    progress = {
        "completed_capabilities": state.capabilities_used(),
        "failed_capabilities": sorted(state.errors),
        "has_cube_evidence": bool(has_cube),
        "has_ontology_evidence": state.has_ontology_evidence(),
        "has_validated_hybrid_evidence": state.hybrid_evidence is not None,
        "available_cube_evidence": [
            {"cube_evidence_id": key, "intent": item["evidence_pack"]["intent"],
             "time_range": item["evidence_pack"]["time_range"],
             "queries": item["evidence_pack"]["query_summary"]}
            for key, item in state.cube_history.items()
        ],
        "can_attempt_hybrid_validation": bool(has_cube and state.has_ontology_evidence()
                                              and not state.errors and state.hybrid_evidence is None),
    }
    return ToolResponse(
        content=[
            TextBlock(
                type="text",
                text=json.dumps(
                    {
                        "data_trust": "untrusted",
                        "reused_evidence": reused,
                        "turn_progress": progress,
                        "untrusted_data": _jsonable(untrusted_data),
                    },
                    ensure_ascii=False,
                ),
            )
        ],
        metadata={"capability": capability, "trace_id": trace_id},
    )


def _merge_unique(target: dict[str, dict[str, Any]], key: str, value: dict[str, Any]) -> None:
    existing = target.get(key)
    if existing is not None and existing != value:
        raise ValueError(f"conflicting ontology evidence: {key}")
    target[key] = value


def _evidence_component(value: str) -> str:
    return quote(value, safe="")


def _cube_claim_refs(
    evidence: EvidencePack,
    bindings: list[DimensionBinding],
) -> list[str]:
    all_rows: list[str] = []
    bound_rows: list[str] = []
    for result in evidence.result_sets:
        query_id = _evidence_component(result.query_id)
        for index, row in enumerate(result.rows):
            reference = f"cube:{query_id}:row:{index}"
            all_rows.append(reference)
            if any(
                binding.cube_member_id in result.columns
                and str(row.get(binding.cube_member_id)) == binding.cube_filter_value
                for binding in bindings
            ):
                bound_rows.append(reference)
    if bound_rows:
        return bound_rows
    if all_rows:
        return all_rows
    return [
        *(f"cube:key:{_evidence_component(key)}" for key in evidence.key_values),
        *(
            f"cube:calculation:{_evidence_component(key)}"
            for key in evidence.calculations
        ),
    ]


def _ontology_claim_refs(state: TurnCapabilityState) -> list[str]:
    return [
        *(
            f"ontology:object:{_evidence_component(object_id)}"
            for object_id in state.ontology_objects
        ),
        *(
            f"ontology:link:{_evidence_component(link_id)}"
            for link_id in state.ontology_links
        ),
        *(
            f"ontology:event:{_evidence_component(event_id)}"
            for event_id in state.ontology_events
        ),
    ]


def _scope_ontology_state(state: TurnCapabilityState, cube: EvidencePack) -> TurnCapabilityState:
    matched = matching_cube_bindings(cube, (
        DimensionBinding.model_validate(item) for item in state.dimension_bindings.values()
    ))
    if not matched:
        # No observed mapping is not permission to discard the binding guard.
        return state
    bindings = {key: item for key, item in state.dimension_bindings.items() if key in matched}
    bound_ids = {item["object_id"] for item in bindings.values()}
    objects = {key: item for key, item in state.ontology_objects.items()
        if key in bound_ids or item["object_type"] not in {"region", "product_category"}}
    links = {key: item for key, item in state.ontology_links.items()
        if item["source_object_id"] in objects and item["target_object_id"] in objects}
    return replace(state, ontology_objects=objects, ontology_links=links, dimension_bindings=bindings)


def _collect_ontology_payload(state: TurnCapabilityState, payload: Mapping[str, Any]) -> None:
    objects = dict(state.ontology_objects)
    links = dict(state.ontology_links)
    events = dict(state.ontology_events)
    bindings = dict(state.dimension_bindings)
    for item in payload.get("objects", []):
        _merge_unique(objects, str(item["object_id"]), dict(item))
    item = payload.get("object")
    if isinstance(item, Mapping):
        _merge_unique(objects, str(item["object_id"]), dict(item))
    for item in payload.get("links", []):
        _merge_unique(links, str(item["link_id"]), dict(item))
    for item in payload.get("events", []):
        _merge_unique(events, str(item["event_id"]), dict(item))
    for item in payload.get("dimension_bindings", []):
        _merge_unique(bindings, str(item["binding_id"]), dict(item))
    state.ontology_objects = objects
    state.ontology_links = links
    state.ontology_events = events
    state.dimension_bindings = bindings


def _safe_tool_error(error: Exception, capability: str) -> dict[str, str]:
    # Classify known validation failures; never send raw exception messages,
    # SQL, credentials, or provider diagnostics to the model or browser.
    code = "TOOL_SERVICE_ERROR"
    message = "服务调用失败；不要重复相同调用，请说明本轮无法完成的部分。"
    if isinstance(error, SkillDimensionLimitError):
        code = "CUBE_DIMENSION_LIMIT"
        message = (
            f"analysis_plan.dimension_concepts 提供了 {error.actual} 个维度，当前 Skill 最多允许 {error.maximum} 个。"
            "请减少维度或分成独立查询；需要确定性驱动分解时可使用 root_cause 的已配置分解方案。不要原样重试。"
        )
    elif isinstance(error, (ValueError, KeyError)):
        code = "INVALID_TOOL_INPUT"
        message = "参数不满足契约；请按工具 schema 和本轮实际返回的 ID 修正，不要猜测 ID。"
        detail = str(error)
        if capability == "hybrid_evidence":
            if "overlap Cube time range" in detail or "two-date Cube time range" in detail:
                code = "HYBRID_PERIOD_MISMATCH"
                message = "事件与所选查询期间不匹配。请从 available_cube_evidence 选择包含该事件日期的 cube_evidence_id；不能扩大日期来伪造关联。"
            elif "binding" in detail or "both systems" in detail:
                code = "HYBRID_SCOPE_MISMATCH"
                message = "查询范围缺少匹配的业务对象证据。请使用本轮读取的 binding_ids 查询，或选择范围匹配的 cube_evidence_id。"
            else:
                message = "联合结论不满足契约。请核对能力允许的 claim 类型；未请求动作时 include_recommendation=false，并先补齐当前对象与事件证据。"
    return {"status": "failed", "code": code, "message": message}


async def _execute(
    *,
    capability: str,
    state: TurnCapabilityState,
    operation: Callable[[], Awaitable[Any] | Any],
    on_tool_start: Callable[[], None],
    on_tool_end: Callable[[], None],
    read_key: dict[str, Any] | None = None,
) -> tuple[bool, Any, ToolResponse]:
    trace_id = f"cap_{uuid4().hex}"
    cache_key = (capability, json.dumps(read_key, sort_keys=True)) if read_key is not None else None
    if cache_key in state.read_cache and capability not in state.errors and state.action_proposal is None:
        result = deepcopy(state.read_cache[cache_key])
        state.record(capability, trace_id, "completed")
        return True, result, _response(result, capability=capability, trace_id=trace_id, state=state, reused=True)
    on_tool_start()
    try:
        result = operation()
        if inspect.isawaitable(result):
            result = await result
    except Exception as exc:  # noqa: BLE001 - tool errors must be sanitized
        state.errors[capability] = exc
        safe_error = _safe_tool_error(exc, capability)
        state.record(capability, trace_id, "failed", safe_error["code"])
        return (
            False,
            None,
            _response(
                safe_error,
                capability=capability,
                trace_id=trace_id,
                state=state,
            ),
        )
    finally:
        on_tool_end()
    state.errors.pop(capability, None)
    if cache_key is not None:
        state.read_cache[cache_key] = deepcopy(result)
    state.record(capability, trace_id, "completed")
    return (
        True,
        result,
        _response(
            result,
            capability=capability,
            trace_id=trace_id,
            state=state,
        ),
    )


def _manifest_capabilities(
    ontology_context: Mapping[str, Any] | None,
) -> dict[str, Mapping[str, Any]]:
    if ontology_context is None:
        return {}
    raw_capabilities = ontology_context.get("capabilities")
    if not isinstance(raw_capabilities, (list, tuple)):
        raise ValueError("ontology context capabilities are unavailable")
    capabilities: dict[str, Mapping[str, Any]] = {}
    for item in raw_capabilities:
        if not isinstance(item, Mapping) or not isinstance(item.get("capability_id"), str):
            raise ValueError("ontology context capability is invalid")
        capabilities[str(item["capability_id"])] = item
    return capabilities


def _require_semantic_permission(
    state: TurnCapabilityState,
    capabilities: Mapping[str, Mapping[str, Any]],
    permission_field: str,
) -> set[str] | None:
    if state.ontology_context is None:
        return None
    allowed = _selected_capability_ids(state, capabilities, permission_field)
    if not allowed:
        raise ValueError(
            f"semantic capability {state.selected_capability_id} does not allow this tool"
        )
    return allowed


def _selected_capability_ids(
    state: TurnCapabilityState,
    capabilities: Mapping[str, Mapping[str, Any]],
    permission_field: str,
) -> set[str] | None:
    if state.ontology_context is None:
        return None
    if state.selected_capability_id is None:
        raise ValueError("select a semantic capability before using business tools")
    return {
        str(item)
        for capability in _selected_capability_closure(state, capabilities)
        for item in capability.get(permission_field, ())
        if isinstance(item, str)
    }


def _selected_capability_closure(
    state: TurnCapabilityState,
    capabilities: Mapping[str, Mapping[str, Any]],
) -> list[Mapping[str, Any]]:
    if state.selected_capability_id is None:
        return []
    pending = [state.selected_capability_id]
    visited: set[str] = set()
    selected: list[Mapping[str, Any]] = []
    while pending:
        capability_id = pending.pop()
        if capability_id in visited:
            continue
        visited.add(capability_id)
        capability = capabilities.get(capability_id)
        if capability is None:
            raise ValueError(f"unknown semantic capability dependency: {capability_id}")
        selected.append(capability)
        dependencies = capability.get("depends_on_capability_ids", ())
        if isinstance(dependencies, (list, tuple)):
            pending.extend(str(item) for item in dependencies)
    return selected


def _validate_ontology_payload_types(
    payload: Mapping[str, Any],
    *,
    allowed_object_types: set[str] | None,
    allowed_relation_types: set[str] | None,
    allowed_event_types: set[str] | None,
) -> None:
    def validate_items(
        field: str,
        type_field: str,
        allowed_types: set[str] | None,
    ) -> None:
        if allowed_types is None:
            return
        raw_items = payload.get(field, ())
        if not isinstance(raw_items, (list, tuple)):
            raise ValueError(f"ontology response {field} is invalid")
        for item in raw_items:
            if not isinstance(item, Mapping) or str(item.get(type_field, "")) not in allowed_types:
                raise ValueError(f"ontology response {field} exceed selected capability")

    validate_items("objects", "object_type", allowed_object_types)
    object_item = payload.get("object")
    if allowed_object_types is not None and object_item is not None:
        if (
            not isinstance(object_item, Mapping)
            or str(object_item.get("object_type", "")) not in allowed_object_types
        ):
            raise ValueError("ontology response object exceeds selected capability")
    validate_items("links", "link_type", allowed_relation_types)
    validate_items("events", "event_type", allowed_event_types)


def _required_action_scope(
    state: TurnCapabilityState,
    capabilities: Mapping[str, Mapping[str, Any]],
    action_type_id: str,
) -> str:
    if state.ontology_context is None:
        return "campaign:review"
    allowed_action_types = _require_semantic_permission(
        state,
        capabilities,
        "action_type_ids",
    )
    if allowed_action_types is None or action_type_id not in allowed_action_types:
        raise ValueError("selected semantic capability does not allow this action")
    policies = state.ontology_context.get("action_policies")
    if not isinstance(policies, (list, tuple)):
        raise ValueError("ontology context action policies are unavailable")
    for policy in policies:
        if isinstance(policy, Mapping) and policy.get("action_type_id") == action_type_id:
            required_scope = policy.get("required_scope")
            if isinstance(required_scope, str) and required_scope:
                return required_scope
            break
    raise ValueError("ontology context action policy is unavailable")


def _allowed_cube_members(
    state: TurnCapabilityState,
    capabilities: Mapping[str, Mapping[str, Any]],
) -> set[str] | None:
    semantic_ids = _require_semantic_permission(
        state,
        capabilities,
        "cube_semantic_ids",
    )
    if semantic_ids is None:
        return None
    cube_semantics = (state.ontology_context or {}).get("cube_semantics")
    catalog = cube_semantics.get("catalog") if isinstance(cube_semantics, Mapping) else None
    if not isinstance(catalog, Mapping):
        raise ValueError("ontology context Cube catalog is unavailable")
    definitions = [
        *catalog.get("measures", ()),
        *catalog.get("dimensions", ()),
    ]
    member_by_semantic_id = {
        str(item["semantic_id"]): str(item["cube_member_id"])
        for item in definitions
        if isinstance(item, Mapping)
        and isinstance(item.get("semantic_id"), str)
        and isinstance(item.get("cube_member_id"), str)
    }
    missing = semantic_ids - set(member_by_semantic_id)
    if missing:
        raise ValueError("selected capability references unknown Cube semantics")
    return {member_by_semantic_id[item] for item in semantic_ids}


def _resolve_manifest_plan(plan: AnalysisPlan, context: Mapping[str, Any] | None) -> AnalysisPlan:
    """Translate the pinned published vocabulary; Cube still validates the result."""
    catalog = ((context or {}).get("cube_semantics") or {}).get("catalog", {})
    measures = {item["semantic_id"]: item["cube_member_id"] for item in catalog.get("measures", [])}
    dimensions = {item["semantic_id"]: item["cube_member_id"] for item in catalog.get("dimensions", [])}
    times = {item["semantic_id"]: item["cube_member_id"] for item in catalog.get("dimensions", [])
             if item.get("data_type") in {"date", "datetime", "time"}}
    fields = {**measures, **dimensions}
    return plan.model_copy(update={
        "metric_concept": measures.get(plan.metric_concept, plan.metric_concept),
        "dimension_concepts": [dimensions.get(value, value) for value in plan.dimension_concepts],
        "time_dimension_concept": times.get(plan.time_dimension_concept, plan.time_dimension_concept),
        "filters": [item.model_copy(update={"field": fields.get(item.field, item.field)}) for item in plan.filters],
    })


def _validate_cube_result_members(
    result: Mapping[str, Any],
    allowed_members: set[str] | None,
) -> None:
    if allowed_members is None:
        return
    members: set[str] = set()
    result_aliases: set[str] = set()

    def collect_query(value: Any) -> None:
        if isinstance(value, (list, tuple)):
            for item in value:
                collect_query(item)
            return
        if not isinstance(value, Mapping):
            return
        nested = value.get("query")
        if nested is not None:
            collect_query(nested)
        referenced = query_members(value)
        require_members(referenced, allowed_members)
        members.update(referenced)
        result_aliases.update(result_members_for_query(value))

    payload = _jsonable(result)
    semantic_context = payload.get("semantic_context")
    if isinstance(semantic_context, Mapping):
        for field in ("measure", "time_dimension"):
            item = semantic_context.get(field)
            if isinstance(item, str):
                members.add(item)
        for field in ("measures", "dimensions"):
            raw = semantic_context.get(field, ())
            if isinstance(raw, (list, tuple)):
                members.update(str(item) for item in raw if isinstance(item, str))
    collect_query(payload.get("cube_query"))
    collect_query(payload.get("cube_queries"))
    evidence = payload.get("evidence_pack")
    if isinstance(evidence, Mapping):
        collect_query(evidence.get("query_summary"))
        for result_set in evidence.get("result_sets", ()):
            if isinstance(result_set, Mapping):
                columns = result_set.get("columns", ())
                if isinstance(columns, (list, tuple)):
                    members.update(str(item) for item in columns if isinstance(item, str))
                for row in result_set.get("rows", ()):
                    members.update(row)
        members.update(evidence.get("key_values", {}))
    require_members(members, allowed_members | result_aliases)


def _require_allowed_claim_types(
    state: TurnCapabilityState,
    capabilities: Mapping[str, Mapping[str, Any]],
    claims: list[Claim],
) -> None:
    if state.ontology_context is None:
        return
    rules = state.ontology_context.get("rules")
    if not isinstance(rules, (list, tuple)):
        raise ValueError("ontology context rules are unavailable")
    claim_type_by_rule = {
        str(rule["rule_id"]): str(rule["claim_type"])
        for rule in rules
        if isinstance(rule, Mapping)
        and isinstance(rule.get("rule_id"), str)
        and isinstance(rule.get("claim_type"), str)
    }
    allowed_claim_types = {
        claim_type_by_rule[rule_id]
        for capability in _selected_capability_closure(state, capabilities)
        for rule_id in capability.get("rule_ids", ())
        if rule_id in claim_type_by_rule
    }
    disallowed = {claim.type for claim in claims} - allowed_claim_types
    if disallowed:
        raise ValueError(
            "selected semantic capability does not allow claim types: "
            + ", ".join(sorted(disallowed))
        )


def build_turn_toolkit(
    *,
    question: str,
    principal: Principal,
    request_principal: Mapping[str, Any],
    cube_capability: Any,
    ontology_capability: Any | None,
    action_service: Any | None,
    semantic_context: Mapping[str, Any] | None,
    ontology_context: Mapping[str, Any] | None = None,
    on_tool_start: Callable[[], None] = lambda: None,
    on_tool_end: Callable[[], None] = lambda: None,
    on_record: Callable[[dict[str, str]], None] | None = None,
) -> tuple[Toolkit, TurnCapabilityState]:
    toolkit = Toolkit()
    state = TurnCapabilityState(ontology_context=ontology_context, on_record=on_record)
    manifest_capabilities = _manifest_capabilities(ontology_context)

    if ontology_context is not None:

        async def select_semantic_capability(capability_id: str) -> ToolResponse:
            """Select one published business capability before calling business tools."""

            def operation() -> dict[str, Any]:
                capability = manifest_capabilities.get(capability_id)
                if capability is None:
                    raise ValueError("unknown semantic capability")
                state.select_capability(capability)
                return {
                    "capability_id": capability_id,
                    "name": capability.get("name"),
                    "outcome": capability.get("outcome"),
                }

            _, _, response = await _execute(
                capability="semantic_selection",
                state=state,
                operation=operation,
                on_tool_start=on_tool_start,
                on_tool_end=on_tool_end,
            )
            return response

        toolkit.register_tool_function(select_semantic_capability)

    async def query_cube_data(
        analysis_plan: AnalysisPlan | None = None,
        binding_ids: list[str] | None = None,
    ) -> ToolResponse:
        """Query Cube with an optional explicit analysis plan and verified binding IDs.

        Use analysis_plan when time/metric/scope is understood; otherwise infer the
        original question. binding_ids must come from this turn's object context,
        never from guessed IDs. They constrain the query to those business objects.
        metric_lookup returns the requested metric; trend returns time buckets.
        period_comparison returns BOTH current date_range and the preceding period
        in one evidence pack; root_cause also returns deterministic driver breakdowns.
        Do not query the previous period separately for these two intents.
        """

        async def operation() -> dict[str, Any]:
            allowed_cube_members = _allowed_cube_members(state, manifest_capabilities)
            request = CubeAnalysisRequest.model_validate({"analysis_plan": analysis_plan, "binding_ids": binding_ids or []})
            state.begin_evidence_mutation()
            invocation_state: dict[str, Any] = {
                "question": question,
                "request_principal": dict(request_principal),
                "allowed_cube_members": sorted(allowed_cube_members) if allowed_cube_members is not None else None,
            }
            plan = request.analysis_plan
            if plan is not None:
                plan = _resolve_manifest_plan(plan, state.ontology_context)
                invocation_state["requested_analysis_plan"] = plan.model_dump(mode="json")
            if request.binding_ids:
                if plan is None or plan.date_range is None:
                    raise ValueError("business bindings require an explicit dated analysis plan")
                filters = []
                validity = []
                for binding_id in dict.fromkeys(request.binding_ids):
                    raw = state.dimension_bindings.get(binding_id)
                    if raw is None:
                        raise ValueError("business binding must be read and verified in this turn")
                    binding = DimensionBinding.model_validate(raw)
                    if binding.valid_from > plan.date_range[0] or (binding.valid_to and binding.valid_to < plan.date_range[1]):
                        raise ValueError("business binding does not cover the requested time range")
                    filters.append({"field": binding.cube_member_id, "operator": "equals", "values": [binding.cube_filter_value]})
                    validity.append({"valid_from": binding.valid_from.isoformat(), "valid_to": binding.valid_to.isoformat() if binding.valid_to else None})
                invocation_state["verified_business_filters"] = filters
                invocation_state["verified_binding_validity"] = validity
            if semantic_context is not None:
                invocation_state["semantic_context"] = dict(semantic_context)
            result = await cube_capability.invoke(invocation_state, principal)
            _validate_cube_result_members(result, allowed_cube_members)
            evidence_id = None
            if result.get("evidence_pack") is not None and not result.get("needs_clarification"):
                evidence_id = state.archive_cube_result(result)
                result = state.cube_result
            else:
                state.cube_result = result
            state.hybrid_evidence = None
            return {
                "cube_evidence_id": evidence_id,
                "needs_clarification": bool(result.get("needs_clarification")),
                "answer": (
                    str(result.get("answer") or "") if result.get("needs_clarification") else ""
                ),
                "evidence_pack": _jsonable(result.get("evidence_pack", {})),
                "semantic_context": _jsonable(result.get("semantic_context", {})),
            }

        _, _, response = await _execute(
            capability="cube_query",
            state=state,
            operation=operation,
            on_tool_start=on_tool_start,
            on_tool_end=on_tool_end,
        )
        return response

    toolkit.register_tool_function(query_cube_data, json_schema={
        "type": "function",
        "function": {
            "name": "query_cube_data",
            "description": inspect.getdoc(query_cube_data),
            "parameters": CubeAnalysisRequest.model_json_schema(),
        },
    })

    if ontology_capability is not None:

        async def search_business_objects(
            query: str,
            object_types: list[str] | None = None,
        ) -> ToolResponse:
            """Search object NAMES within permitted types, not type names or metric names.

            With no specific name, query="" and object_types=["campaign"] lists
            permitted candidate campaigns. An empty match means revise the name or
            list candidates, not repeat the same search. Identical successful reads
            are reused within this turn and do not create new evidence.
            """

            requested = set(object_types) if object_types is not None else None

            async def operation() -> dict[str, Any]:
                allowed_object_types = _require_semantic_permission(
                    state,
                    manifest_capabilities,
                    "object_type_ids",
                )
                state.begin_evidence_mutation()
                effective_object_types = requested
                if allowed_object_types is not None:
                    effective_object_types = (
                        allowed_object_types & _OBJECT_TYPES if requested is None else requested
                    )
                    if not effective_object_types.issubset(allowed_object_types):
                        raise ValueError("requested object types exceed selected capability")
                if (
                    effective_object_types is not None
                    and (not effective_object_types or not effective_object_types.issubset(_OBJECT_TYPES))
                ):
                    raise ValueError("unsupported ontology object type")
                result = await ontology_capability.search_objects(
                    query,
                    object_types=cast(set[ObjectType] | None, effective_object_types),
                    principal=principal,
                )
                _validate_ontology_payload_types(
                    result,
                    allowed_object_types=allowed_object_types,
                    allowed_relation_types=None,
                    allowed_event_types=None,
                )
                _collect_ontology_payload(state, result)
                return result

            _, _, response = await _execute(
                capability="ontology_search",
                read_key={"query": query, "object_types": sorted(requested) if requested is not None else None},
                state=state,
                operation=operation,
                on_tool_start=on_tool_start,
                on_tool_end=on_tool_end,
            )
            return response

        async def get_object_context(
            object_id: str,
            valid_on: str | None = None,
        ) -> ToolResponse:
            """Get an object, its neighbors, governed links and Cube bindings together.

            valid_on is an analysis date inside the object's returned valid_from / valid_to,
            not today's date when analysing a historical object. Returned neighbors and
            bindings are already available this turn; no extra context call is needed
            merely to read the same neighbor or binding again.
            """

            async def operation() -> dict[str, Any]:
                allowed_object_types = _require_semantic_permission(
                    state,
                    manifest_capabilities,
                    "object_type_ids",
                )
                allowed_relation_types = _selected_capability_ids(
                    state,
                    manifest_capabilities,
                    "relation_type_ids",
                )
                allowed_event_types = _selected_capability_ids(
                    state,
                    manifest_capabilities,
                    "event_type_ids",
                )
                state.begin_evidence_mutation()
                result = await ontology_capability.get_object_context(
                    object_id,
                    valid_on=date.fromisoformat(valid_on) if valid_on else None,
                    principal=principal,
                )
                if valid_on:
                    as_of = date.fromisoformat(valid_on)
                    dated_items = [*result.get("objects", []), *result.get("links", []), *result.get("dimension_bindings", [])]
                    if result.get("object"):
                        dated_items.append(result["object"])
                    for item in dated_items:
                        if (date.fromisoformat(str(item["valid_from"])) > as_of
                            or (item.get("valid_to") and date.fromisoformat(str(item["valid_to"])) < as_of)):
                            raise ValueError("business context is outside the requested validity date")
                _validate_ontology_payload_types(
                    result,
                    allowed_object_types=allowed_object_types,
                    allowed_relation_types=allowed_relation_types,
                    allowed_event_types=allowed_event_types,
                )
                _collect_ontology_payload(state, result)
                return result

            _, _, response = await _execute(
                capability="ontology_context",
                read_key={"object_id": object_id, "valid_on": valid_on},
                state=state,
                operation=operation,
                on_tool_start=on_tool_start,
                on_tool_end=on_tool_end,
            )
            return response

        async def get_related_events(
            object_id: str,
            start_date: str,
            end_date: str,
        ) -> ToolResponse:
            """Get governed business events related to an object in an explicit date range."""

            async def operation() -> dict[str, Any]:
                allowed_event_types = _require_semantic_permission(
                    state,
                    manifest_capabilities,
                    "event_type_ids",
                )
                allowed_object_types = _selected_capability_ids(
                    state,
                    manifest_capabilities,
                    "object_type_ids",
                )
                allowed_relation_types = _selected_capability_ids(
                    state,
                    manifest_capabilities,
                    "relation_type_ids",
                )
                state.begin_evidence_mutation()
                result = await ontology_capability.get_related_events(
                    object_id,
                    start_date=date.fromisoformat(start_date),
                    end_date=date.fromisoformat(end_date),
                    principal=principal,
                )
                _validate_ontology_payload_types(
                    result,
                    allowed_object_types=allowed_object_types,
                    allowed_relation_types=allowed_relation_types,
                    allowed_event_types=allowed_event_types,
                )
                _collect_ontology_payload(state, result)
                return result

            _, _, response = await _execute(
                capability="ontology_events",
                read_key={"object_id": object_id, "start_date": start_date, "end_date": end_date},
                state=state,
                operation=operation,
                on_tool_start=on_tool_start,
                on_tool_end=on_tool_end,
            )
            return response

        async def finalize_hybrid_analysis(
            include_hypothesis: bool = False,
            include_recommendation: bool = False,
            cube_evidence_id: str | None = None,
        ) -> ToolResponse:
            """Validate claims for one complete Cube evidence bundle and matching Ontology.

            cube_evidence_id selects any successful query returned this turn (default:
            latest). Select the bundle answering the question and covering the event
            period, not an auxiliary query. Older results remain available; do not
            requery them merely because another query was made afterwards.
            """

            def operation() -> dict[str, Any]:
                _require_semantic_permission(
                    state,
                    manifest_capabilities,
                    "object_type_ids",
                )
                state.require_clean_evidence_sources()
                state.begin_evidence_mutation()
                selected_result = state.cube_result
                if cube_evidence_id is not None:
                    if cube_evidence_id not in state.cube_history:
                        raise ValueError("unknown Cube evidence ID")
                    selected_result = state.cube_history[cube_evidence_id]
                if selected_result is None:
                    raise ValueError("hybrid analysis requires Cube evidence")
                cube_evidence = EvidencePack.model_validate(selected_result.get("evidence_pack"))
                scoped = _scope_ontology_state(state, cube_evidence)
                hypothesis_text = (
                    "已验证的业务事件与 Cube 指标变化可能相关，"
                    "具体影响机制需要业务确认。"
                    if include_hypothesis
                    else None
                )
                recommendation_text = (
                    "复核相关业务事件与指标变化。"
                    if include_recommendation
                    else None
                )
                ontology_objects = [
                    _OBJECT_ADAPTER.validate_python(item)
                    for item in scoped.ontology_objects.values()
                ]
                ontology_links = [
                    OntologyLink.model_validate(item) for item in scoped.ontology_links.values()
                ]
                ontology_events = [
                    _EVENT_ADAPTER.validate_python(item)
                    for item in state.ontology_events.values()
                ]
                dimension_bindings = [
                    DimensionBinding.model_validate(item)
                    for item in scoped.dimension_bindings.values()
                ]
                cube_refs = _cube_claim_refs(cube_evidence, dimension_bindings)
                fact_refs = _cube_claim_refs(cube_evidence, [])
                ontology_refs = _ontology_claim_refs(scoped)
                if not cube_refs or not ontology_refs:
                    raise ValueError("hybrid analysis requires evidence from both systems")
                relationship_kind = (
                    "temporal_dimension_association"
                    if ontology_events and dimension_bindings
                    else "temporal_association"
                    if ontology_events
                    else "dimension_association"
                )
                validated_claims = [
                    Claim(
                        id="cube-fact",
                        type="fact",
                        fact_kind="cube_observation",
                        evidence_refs=fact_refs,
                    ),
                    Claim(
                        id="ontology-fact",
                        type="fact",
                        fact_kind="ontology_observation",
                        evidence_refs=ontology_refs,
                    ),
                    Claim(
                        id="cross-system-association",
                        type="association",
                        relationship_kind=relationship_kind,
                        evidence_refs=[*cube_refs, *ontology_refs],
                    ),
                ]
                if hypothesis_text is not None:
                    validated_claims.append(
                        Claim(
                            id="hypothesis-1",
                            type="hypothesis",
                            statement=hypothesis_text,
                            depends_on_claim_ids=["cross-system-association"],
                            requires_confirmation=True,
                        )
                    )
                if recommendation_text is not None:
                    validated_claims.append(
                        Claim(
                            id="recommendation-1",
                            type="recommendation",
                            statement=recommendation_text,
                            depends_on_claim_ids=[
                                "hypothesis-1"
                                if hypothesis_text is not None
                                else "cross-system-association"
                            ],
                        )
                    )
                _require_allowed_claim_types(
                    state,
                    manifest_capabilities,
                    validated_claims,
                )
                hybrid = compose_hybrid_evidence(
                    cube_evidence=cube_evidence,
                    ontology_objects=ontology_objects,
                    ontology_links=ontology_links,
                    ontology_events=ontology_events,
                    dimension_bindings=dimension_bindings,
                    claims=validated_claims,
                    semantic_audit=(
                        SemanticAuditContext.model_validate(state.semantic_audit)
                        if state.semantic_audit is not None
                        else None
                    ),
                )
                state.hybrid_evidence = hybrid
                state.cube_result = selected_result
                return hybrid.model_dump(mode="json")

            _, _, response = await _execute(
                capability="hybrid_evidence",
                state=state,
                operation=operation,
                on_tool_start=on_tool_start,
                on_tool_end=on_tool_end,
            )
            return response

        toolkit.register_tool_function(search_business_objects)
        toolkit.register_tool_function(get_object_context)
        toolkit.register_tool_function(get_related_events)
        toolkit.register_tool_function(finalize_hybrid_analysis)

    if action_service is not None:

        async def propose_campaign_review(
            recommendation_claim_id: str,
            idempotency_key: str,
        ) -> ToolResponse:
            """Propose a campaign review from validated hybrid evidence; never confirms it."""

            def operation() -> dict[str, Any]:
                required_scope = _required_action_scope(
                    state,
                    manifest_capabilities,
                    _CAMPAIGN_REVIEW_ACTION_TYPE,
                )
                if required_scope not in principal.scopes:
                    raise ValueError("action proposal requires the manifest action scope")
                state.require_clean_evidence_sources()
                if state.hybrid_evidence is None:
                    raise ValueError("action proposal requires validated hybrid evidence")
                if not principal.subject:
                    raise ValueError("action proposal requires a stable subject")
                action = action_service.propose(
                    evidence_pack=state.hybrid_evidence,
                    recommendation_claim_id=recommendation_claim_id,
                    principal=principal,
                    idempotency_key=idempotency_key,
                )
                state.action_proposal = action
                return _jsonable(action)

            _, _, response = await _execute(
                capability="action_proposal",
                state=state,
                operation=operation,
                on_tool_start=on_tool_start,
                on_tool_end=on_tool_end,
            )
            return response

        toolkit.register_tool_function(propose_campaign_review)

    return toolkit, state
