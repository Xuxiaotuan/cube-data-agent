from __future__ import annotations

import inspect
import json
from collections.abc import Callable, Mapping
from dataclasses import dataclass, field
from datetime import date
from typing import Any, Awaitable, cast
from urllib.parse import quote
from uuid import uuid4

from agentscope.message import TextBlock
from agentscope.tool import Toolkit, ToolResponse
from pydantic import TypeAdapter

from app.auth import Principal
from app.cube.contracts import EvidencePack
from app.evidence.composer import compose_hybrid_evidence
from app.evidence.contracts import Claim, HybridEvidencePack
from app.ontology.contracts import (
    BusinessObject,
    DimensionBinding,
    OntologyEvent,
    OntologyLink,
    ObjectType,
)

_OBJECT_ADAPTER = TypeAdapter(BusinessObject)
_EVENT_ADAPTER = TypeAdapter(OntologyEvent)
_OBJECT_TYPES = {"region", "product_category", "campaign"}
_CAPABILITY_TITLES = {
    "cube_query": "Cube 数据查询",
    "ontology_search": "业务对象检索",
    "ontology_context": "业务对象上下文",
    "ontology_events": "业务事件查询",
    "hybrid_evidence": "联合证据校验",
    "action_proposal": "业务动作建议",
}


class ToolContractInputError(ValueError):
    """The model supplied arguments that do not satisfy a public tool contract."""


@dataclass
class TurnCapabilityState:
    cube_result: dict[str, Any] | None = None
    hybrid_evidence: HybridEvidencePack | None = None
    action_proposal: Any | None = None
    ontology_objects: dict[str, dict[str, Any]] = field(default_factory=dict)
    ontology_links: dict[str, dict[str, Any]] = field(default_factory=dict)
    ontology_events: dict[str, dict[str, Any]] = field(default_factory=dict)
    dimension_bindings: dict[str, dict[str, Any]] = field(default_factory=dict)
    ledger: list[dict[str, str]] = field(default_factory=list)
    errors: dict[str, Exception] = field(default_factory=dict)

    def record(self, capability: str, trace_id: str, status: str) -> None:
        self.ledger.append(
            {
                "trace_id": trace_id,
                "capability": capability,
                "title": _CAPABILITY_TITLES[capability],
                "status": status,
            }
        )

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


def _response(untrusted_data: Any, *, capability: str, trace_id: str) -> ToolResponse:
    return ToolResponse(
        content=[
            TextBlock(
                type="text",
                text=json.dumps(
                    {
                        "data_trust": "untrusted",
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


def _optional_claim_statement(value: str | None, field: str) -> str | None:
    if value is None:
        return None
    normalized = " ".join(value.split())
    if not normalized:
        raise ToolContractInputError(f"{field} must not be blank")
    return normalized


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


async def _execute(
    *,
    capability: str,
    state: TurnCapabilityState,
    operation: Callable[[], Awaitable[Any] | Any],
    on_tool_start: Callable[[], None],
    on_tool_end: Callable[[], None],
) -> tuple[bool, Any, ToolResponse]:
    trace_id = f"cap_{uuid4().hex}"
    on_tool_start()
    try:
        result = operation()
        if inspect.isawaitable(result):
            result = await result
    except Exception as exc:  # noqa: BLE001 - tool errors must be sanitized
        state.errors[capability] = exc
        state.record(capability, trace_id, "failed")
        return (
            False,
            None,
            _response(
                {"status": "failed", "message": "能力执行失败，等待系统返回安全错误。"},
                capability=capability,
                trace_id=trace_id,
            ),
        )
    finally:
        on_tool_end()
    state.errors.pop(capability, None)
    state.record(capability, trace_id, "completed")
    return (
        True,
        result,
        _response(
            result,
            capability=capability,
            trace_id=trace_id,
        ),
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
    on_tool_start: Callable[[], None] = lambda: None,
    on_tool_end: Callable[[], None] = lambda: None,
) -> tuple[Toolkit, TurnCapabilityState]:
    toolkit = Toolkit()
    state = TurnCapabilityState()

    async def query_cube_data() -> ToolResponse:
        """Query governed enterprise metrics and analytical numbers through Cube."""

        async def operation() -> dict[str, Any]:
            state.begin_evidence_mutation()
            invocation_state: dict[str, Any] = {
                "question": question,
                "request_principal": dict(request_principal),
            }
            if semantic_context is not None:
                invocation_state["semantic_context"] = dict(semantic_context)
            result = await cube_capability.invoke(invocation_state, principal)
            state.cube_result = result
            state.hybrid_evidence = None
            return {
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

    toolkit.register_tool_function(query_cube_data)

    if ontology_capability is not None:

        async def search_business_objects(
            query: str,
            object_types: list[str] | None = None,
        ) -> ToolResponse:
            """Search governed business objects such as regions, campaigns, and products."""

            requested = set(object_types) if object_types is not None else None

            async def operation() -> dict[str, Any]:
                state.begin_evidence_mutation()
                if requested is not None and not requested.issubset(_OBJECT_TYPES):
                    raise ValueError("unsupported ontology object type")
                result = await ontology_capability.search_objects(
                    query,
                    object_types=cast(set[ObjectType] | None, requested),
                    principal=principal,
                )
                _collect_ontology_payload(state, result)
                return result

            _, _, response = await _execute(
                capability="ontology_search",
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
            """Get one business object's governed links and Cube dimension bindings."""

            async def operation() -> dict[str, Any]:
                state.begin_evidence_mutation()
                result = await ontology_capability.get_object_context(
                    object_id,
                    valid_on=date.fromisoformat(valid_on) if valid_on else None,
                    principal=principal,
                )
                _collect_ontology_payload(state, result)
                return result

            _, _, response = await _execute(
                capability="ontology_context",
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
                state.begin_evidence_mutation()
                result = await ontology_capability.get_related_events(
                    object_id,
                    start_date=date.fromisoformat(start_date),
                    end_date=date.fromisoformat(end_date),
                    principal=principal,
                )
                _collect_ontology_payload(state, result)
                return result

            _, _, response = await _execute(
                capability="ontology_events",
                state=state,
                operation=operation,
                on_tool_start=on_tool_start,
                on_tool_end=on_tool_end,
            )
            return response

        async def finalize_hybrid_analysis(
            hypothesis: str | None = None,
            recommendation: str | None = None,
        ) -> ToolResponse:
            """Finalize Cube and Ontology evidence without supplying claim IDs or refs.

            Leave both fields empty for factual source mapping. Add a one-line
            hypothesis only for an explicitly unconfirmed interpretation, and a
            one-line recommendation only when the user asks for a next step.
            """

            def operation() -> dict[str, Any]:
                state.require_clean_evidence_sources()
                state.begin_evidence_mutation()
                if state.cube_result is None:
                    raise ValueError("hybrid analysis requires Cube evidence")
                cube_evidence = EvidencePack.model_validate(state.cube_result.get("evidence_pack"))
                hypothesis_text = _optional_claim_statement(hypothesis, "hypothesis")
                recommendation_text = _optional_claim_statement(
                    recommendation,
                    "recommendation",
                )
                ontology_objects = [
                    _OBJECT_ADAPTER.validate_python(item)
                    for item in state.ontology_objects.values()
                ]
                ontology_links = [
                    OntologyLink.model_validate(item) for item in state.ontology_links.values()
                ]
                ontology_events = [
                    _EVENT_ADAPTER.validate_python(item)
                    for item in state.ontology_events.values()
                ]
                dimension_bindings = [
                    DimensionBinding.model_validate(item)
                    for item in state.dimension_bindings.values()
                ]
                cube_refs = _cube_claim_refs(cube_evidence, dimension_bindings)
                ontology_refs = _ontology_claim_refs(state)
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
                        evidence_refs=cube_refs,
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
                hybrid = compose_hybrid_evidence(
                    cube_evidence=cube_evidence,
                    ontology_objects=ontology_objects,
                    ontology_links=ontology_links,
                    ontology_events=ontology_events,
                    dimension_bindings=dimension_bindings,
                    claims=validated_claims,
                )
                state.hybrid_evidence = hybrid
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
                if "campaign:review" not in principal.scopes:
                    raise ValueError("action proposal requires campaign:review scope")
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
