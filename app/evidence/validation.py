from __future__ import annotations

from datetime import date
from typing import TYPE_CHECKING, Any, Iterable
from urllib.parse import quote

from app.ontology.bindings import DimensionBindingResolver

if TYPE_CHECKING:
    from app.cube.contracts import EvidencePack
    from app.ontology.contracts import DimensionBinding
    from app.evidence.contracts import Claim, HybridEvidencePack


def matching_cube_bindings(
    cube: EvidencePack, bindings: Iterable[DimensionBinding],
) -> set[str]:
    """Find bindings actually observed in this query bundle, not all read neighbors."""
    queries = _canonical_cube_queries(cube.query_summary)
    matched = set()
    for binding in bindings:
        filters = [_query_filters(query).get(binding.cube_member_id, ()) for query in queries]
        if any(filters):
            observed = all(
                group and all(operator == "equals" and values for operator, values in group)
                and binding.cube_filter_value in {value for _, values in group for value in values}
                for group in filters
            )
        else:
            observed = any(
                binding.cube_member_id in result.columns
                and any(str(row.get(binding.cube_member_id)) == binding.cube_filter_value for row in result.rows)
                for result in cube.result_sets
            )
        if observed:
            matched.add(binding.binding_id)
    return matched


def validate_hybrid_evidence(pack: HybridEvidencePack) -> None:
    start_date, end_date = _cube_period(pack.cube_evidence.time_range)
    evidence_ids = _evidence_ids(pack)
    _validate_references(pack)
    _validate_ontology_dates(pack, start_date, end_date)
    _validate_bindings(pack, start_date, end_date)
    _validate_claims(pack.claims, evidence_ids)


def _cube_period(time_range: tuple[str, ...]) -> tuple[date, date]:
    if len(time_range) != 2:
        raise ValueError("hybrid evidence requires a two-date Cube time range")
    try:
        start_date, end_date = (date.fromisoformat(item) for item in time_range)
    except ValueError as exc:
        raise ValueError("Cube time range must contain ISO dates") from exc
    if end_date < start_date:
        raise ValueError("Cube time range end must not precede start")
    return start_date, end_date


def _component(value: str) -> str:
    return quote(value, safe="")


def _register(identifiers: set[str], identifier: str) -> None:
    if identifier in identifiers:
        raise ValueError(f"duplicate evidence id: {identifier}")
    identifiers.add(identifier)


def _evidence_ids(pack: HybridEvidencePack) -> set[str]:
    identifiers: set[str] = set()
    for result in pack.cube_evidence.result_sets:
        query_id = f"cube:{_component(result.query_id)}"
        _register(identifiers, query_id)
        for index in range(len(result.rows)):
            _register(identifiers, f"{query_id}:row:{index}")
    for key in pack.cube_evidence.key_values:
        _register(identifiers, f"cube:key:{_component(key)}")
    for key in pack.cube_evidence.calculations:
        _register(identifiers, f"cube:calculation:{_component(key)}")
    for item in pack.ontology_objects:
        _register(identifiers, f"ontology:object:{_component(item.object_id)}")
    for item in pack.ontology_links:
        _register(identifiers, f"ontology:link:{_component(item.link_id)}")
    for item in pack.ontology_events:
        _register(identifiers, f"ontology:event:{_component(item.event_id)}")
    return identifiers


def _validate_references(pack: HybridEvidencePack) -> None:
    objects = {item.object_id: item for item in pack.ontology_objects}
    for link in pack.ontology_links:
        source = objects.get(link.source_object_id)
        target = objects.get(link.target_object_id)
        if source is None:
            raise ValueError(f"link source object does not exist: {link.source_object_id}")
        if target is None:
            raise ValueError(f"link target object does not exist: {link.target_object_id}")
        expected_types = {
            "campaign_active_in_region": ("campaign", "region"),
            "campaign_targets_product_category": ("campaign", "product_category"),
        }[link.link_type]
        if (source.object_type, target.object_type) != expected_types:
            raise ValueError(f"link endpoint types do not match: {link.link_id}")
        if not _interval_within(link, source) or not _interval_within(link, target):
            raise ValueError(f"link validity exceeds endpoint validity: {link.link_id}")
    for event in pack.ontology_events:
        campaign = objects.get(event.campaign_id)
        if campaign is None or campaign.object_type != "campaign":
            raise ValueError(f"event campaign object does not exist: {event.campaign_id}")
        if not _interval_within(event, campaign):
            raise ValueError(f"event validity exceeds campaign validity: {event.event_id}")
    for binding in pack.dimension_bindings:
        bound_object = objects.get(binding.object_id)
        if bound_object is None:
            raise ValueError(f"binding object does not exist: {binding.object_id}")
        if bound_object.object_type != binding.object_type:
            raise ValueError(f"binding object type does not match: {binding.object_id}")
        if not _interval_within(binding, bound_object):
            raise ValueError(f"binding validity exceeds object validity: {binding.binding_id}")


def _interval_within(child: Any, parent: Any) -> bool:
    child_end = child.valid_to or date.max
    parent_end = parent.valid_to or date.max
    return parent.valid_from <= child.valid_from and child_end <= parent_end


def _validate_ontology_dates(
    pack: HybridEvidencePack,
    start_date: date,
    end_date: date,
) -> None:
    evidence = [
        *((f"ontology:object:{item.object_id}", item) for item in pack.ontology_objects),
        *((f"ontology:link:{item.link_id}", item) for item in pack.ontology_links),
        *((f"ontology:event:{item.event_id}", item) for item in pack.ontology_events),
    ]
    for reference, item in evidence:
        valid_to = item.valid_to or date.max
        if item.valid_from > end_date or valid_to < start_date:
            raise ValueError(f"{reference} does not overlap Cube time range")
        occurred_at = getattr(item, "occurred_at", None)
        if occurred_at is not None and not start_date <= occurred_at.date() <= end_date:
            raise ValueError(f"{reference} does not overlap Cube time range")


def _validate_bindings(
    pack: HybridEvidencePack,
    start_date: date,
    end_date: date,
) -> None:
    resolver = DimensionBindingResolver(pack.dimension_bindings)
    cube_queries = _canonical_cube_queries(pack.cube_evidence.query_summary)
    for item in pack.ontology_objects:
        if item.object_type not in {"region", "product_category"}:
            continue
        member_ids = {
            binding.cube_member_id
            for binding in pack.dimension_bindings
            if binding.object_id == item.object_id
        }
        if not member_ids:
            raise ValueError(f"no binding covers requested period for {item.object_id}")
        for member_id in member_ids:
            binding = resolver.resolve_period(
                item.object_id,
                member_id,
                start_date,
                end_date,
            )
            query_filters = [
                _query_filters(query).get(member_id, ()) for query in cube_queries
            ]
            if any(query_filters):
                for filters in query_filters:
                    if not filters or any(
                        operator != "equals" or not values for operator, values in filters
                    ):
                        raise ValueError(
                            f"binding {binding.binding_id} requires a positive equals Cube filter"
                        )
                    accepted_values = {value for _, values in filters for value in values}
                    if binding.cube_filter_value not in accepted_values:
                        raise ValueError(
                            f"binding {binding.binding_id} does not match Cube filter value"
                        )
                continue
            if _result_rows_match_binding(pack, member_id, binding.cube_filter_value):
                continue
            raise ValueError(
                f"binding {binding.binding_id} requires a positive equals Cube filter or result row"
            )


def _result_rows_match_binding(
    pack: HybridEvidencePack,
    member_id: str,
    filter_value: str,
) -> bool:
    return any(
        member_id in result.columns
        and any(str(row.get(member_id)) == filter_value for row in result.rows)
        for result in pack.cube_evidence.result_sets
    )


def _canonical_cube_queries(query_summary: dict[str, Any]) -> tuple[dict[str, Any], ...]:
    query = query_summary.get("query")
    if isinstance(query, dict):
        return (query,)
    if not isinstance(query, (list, tuple)):
        return ()

    queries: list[dict[str, Any]] = []
    for bundle_item in query:
        if not isinstance(bundle_item, dict):
            return ()
        nested_query = bundle_item.get("query")
        if not isinstance(nested_query, dict):
            return ()
        queries.append(nested_query)
    return tuple(queries)


def _query_filters(query: dict[str, Any]) -> dict[str, tuple[tuple[str, set[str]], ...]]:
    collected: dict[str, list[tuple[str, set[str]]]] = {}
    filters = query.get("filters")
    if not isinstance(filters, (list, tuple)):
        return {}
    for value in filters:
        if not isinstance(value, dict):
            continue
        member = value.get("member")
        operator = value.get("operator")
        member_values = value.get("values")
        if not isinstance(member, str) or not isinstance(operator, str):
            continue
        values = (
            {str(item) for item in member_values}
            if isinstance(member_values, (list, tuple))
            else set()
        )
        collected.setdefault(member, []).append((operator, values))
    return {member: tuple(member_filters) for member, member_filters in collected.items()}


def _validate_claims(claims: Iterable[Claim], evidence_ids: set[str]) -> None:
    earlier_claims: dict[str, Claim] = {}
    for claim in claims:
        if claim.id in earlier_claims:
            raise ValueError(f"duplicate claim id: {claim.id}")
        unknown = [reference for reference in claim.evidence_refs if reference not in evidence_ids]
        if unknown:
            raise ValueError(f"unknown evidence reference: {unknown[0]}")
        dependencies = [earlier_claims.get(item) for item in claim.depends_on_claim_ids]
        if any(item is None for item in dependencies):
            raise ValueError(f"{claim.type} must depend on an earlier supported claim")

        if claim.type == "fact" and not claim.evidence_refs:
            raise ValueError("fact must cite evidence")
        if claim.type == "fact":
            has_cube = any(item.startswith("cube:") for item in claim.evidence_refs)
            has_ontology = any(item.startswith("ontology:") for item in claim.evidence_refs)
            if has_cube and has_ontology:
                raise ValueError("fact cannot combine Cube and Ontology evidence")
            expected_prefix = {
                "cube_observation": "cube:",
                "ontology_observation": "ontology:",
            }[claim.fact_kind]
            if any(not item.startswith(expected_prefix) for item in claim.evidence_refs):
                raise ValueError("fact_kind does not match evidence source")
        if claim.type == "association":
            has_cube = any(item.startswith("cube:") for item in claim.evidence_refs)
            has_ontology = any(item.startswith("ontology:") for item in claim.evidence_refs)
            if not has_cube or not has_ontology:
                raise ValueError("association requires both Cube and Ontology evidence")
        if claim.type == "hypothesis":
            depends_on_association = any(
                item is not None and item.type == "association" for item in dependencies
            )
            if not depends_on_association or not claim.requires_confirmation:
                raise ValueError(
                    "hypothesis must depend on an earlier association and requires confirmation"
                )
        if claim.type == "recommendation" and not dependencies:
            raise ValueError("recommendation must depend on an earlier supported claim")

        earlier_claims[claim.id] = claim
