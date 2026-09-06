from __future__ import annotations

from collections.abc import Mapping
from decimal import Decimal, InvalidOperation
from typing import Any
from urllib.parse import quote

from app.evidence.contracts import Claim, HybridEvidencePack


_RELATIONSHIP_LABELS = {
    "temporal_association": "时间重合",
    "dimension_association": "业务维度重合",
    "temporal_dimension_association": "时间与业务维度重合",
}
_MEMBER_LABELS = {
    "sales.net_revenue": "销售额",
    "sales.region": "区域",
    "sales.product_category": "产品品类",
    "sales.order_date": "日期",
    "net_revenue": "销售额",
    "region": "区域",
    "product_category": "产品品类",
    "change_percent": "变化百分比",
    "change:percent": "变化百分比",
}
_OBJECT_TYPE_LABELS = {
    "region": "区域",
    "product_category": "产品品类",
    "campaign": "活动",
}


def _as_dict(value: Any) -> dict[str, Any]:
    if hasattr(value, "model_dump"):
        return value.model_dump(mode="json")
    return dict(value) if isinstance(value, Mapping) else {}


def _member_label(value: object) -> str:
    identifier = str(value)
    short_name = identifier.rsplit(".", 1)[-1]
    return _MEMBER_LABELS.get(identifier, _MEMBER_LABELS.get(short_name, short_name.replace("_", " ")))


def _decimal(value: object) -> Decimal | None:
    if isinstance(value, bool) or value is None:
        return None
    try:
        parsed = Decimal(str(value).replace(",", ""))
    except (InvalidOperation, ValueError):
        return None
    return parsed if parsed.is_finite() else None


def _number(value: object) -> str:
    parsed = _decimal(value)
    if parsed is None:
        return str(value)
    original = str(value)
    decimal_places = len(original.rsplit(".", 1)[1]) if "." in original else 0
    return f"{parsed:,.{decimal_places}f}"


def _value(key: str, value: object) -> str:
    rendered = _number(value)
    if "percent" in key.lower() or "百分比" in _member_label(key):
        rendered += "%"
    return rendered


def _period(query: Mapping[str, Any] | None) -> tuple[str, str] | None:
    if not query:
        return None
    dimensions = query.get("timeDimensions") or query.get("time_dimensions") or []
    if not isinstance(dimensions, (list, tuple)) or not dimensions:
        return None
    first = dimensions[0]
    if not isinstance(first, Mapping):
        return None
    date_range = first.get("dateRange") or first.get("date_range") or []
    if not isinstance(date_range, (list, tuple)) or len(date_range) != 2:
        return None
    return str(date_range[0]), str(date_range[1])


def _query_specs(cube: Mapping[str, Any]) -> dict[str, dict[str, Any]]:
    summary = cube.get("query_summary")
    query = summary.get("query") if isinstance(summary, Mapping) else None
    if not isinstance(query, (list, tuple)):
        return {}
    return {
        str(item.get("name") or item.get("query_id")): dict(item)
        for item in query
        if isinstance(item, Mapping) and (item.get("name") or item.get("query_id"))
    }


def _query_period(
    cube: Mapping[str, Any],
    query_id: str,
    query: Mapping[str, Any] | None,
) -> tuple[str, str] | None:
    explicit = _period(query)
    if explicit:
        return explicit
    time_range = cube.get("time_range") or []
    if query_id != "previous" and isinstance(time_range, (list, tuple)) and len(time_range) == 2:
        return str(time_range[0]), str(time_range[1])
    return None


def _format_period(period: tuple[str, str] | None) -> str:
    return f"{period[0]} 至 {period[1]}" if period else ""


def _cube_lookup(cube: Mapping[str, Any]) -> dict[str, dict[str, Any]]:
    lookup: dict[str, dict[str, Any]] = {}
    specs = _query_specs(cube)
    for result in cube.get("result_sets") or []:
        if not isinstance(result, Mapping):
            continue
        query_id = str(result.get("query_id", ""))
        base_ref = f"cube:{quote(query_id, safe='')}"
        spec = specs.get(query_id, {})
        query = spec.get("query") if isinstance(spec.get("query"), Mapping) else None
        entry = {
            "kind": "query",
            "query_id": query_id,
            "purpose": str(result.get("purpose") or ""),
            "rows": list(result.get("rows") or []),
            "query": query,
            "spec": spec,
            "period": _query_period(cube, query_id, query),
        }
        lookup[base_ref] = entry
        for index, row in enumerate(entry["rows"]):
            lookup[f"{base_ref}:row:{index}"] = {
                **entry,
                "kind": "row",
                "row": row,
                "row_index": index,
            }
    for key, value in (cube.get("key_values") or {}).items():
        lookup[f"cube:key:{quote(str(key), safe='')}"] = {
            "kind": "key",
            "name": str(key),
            "value": value,
        }
    for key, value in (cube.get("calculations") or {}).items():
        lookup[f"cube:calculation:{quote(str(key), safe='')}"] = {
            "kind": "calculation",
            "name": str(key),
            "value": value,
        }
    return lookup


def _query_label(entry: Mapping[str, Any]) -> str:
    details = [str(entry.get("purpose") or "")]
    period = _format_period(entry.get("period"))
    if period:
        details.append(period)
    details = [item for item in details if item]
    suffix = f"（{'；'.join(details)}）" if details else ""
    return f"查询 {entry['query_id']}{suffix}"


def _row_values(row: object) -> str:
    if not isinstance(row, Mapping) or not row:
        return "空行"
    return "，".join(
        f"{_member_label(key)}={_value(str(key), value)}" for key, value in row.items()
    )


def _comparable_query_shape(entry: Mapping[str, Any]) -> tuple[Any, ...] | None:
    spec = entry.get("spec")
    query = entry.get("query")
    if not isinstance(spec, Mapping) or not isinstance(query, Mapping):
        return None
    time_dimensions = []
    for item in query.get("timeDimensions") or query.get("time_dimensions") or []:
        if not isinstance(item, Mapping):
            return None
        time_dimensions.append(
            tuple(sorted((key, repr(value)) for key, value in item.items() if key not in {"dateRange", "date_range"}))
        )
    return (
        spec.get("role"),
        spec.get("measure"),
        spec.get("breakdown_id"),
        spec.get("breakdown_member"),
        repr(query.get("measures") or []),
        repr(query.get("dimensions") or []),
        repr(query.get("filters") or []),
        repr(query.get("order") or []),
        query.get("limit"),
        query.get("timezone"),
        tuple(time_dimensions),
    )


def _comparison(
    entries: list[dict[str, Any]],
) -> tuple[str, dict[str, Any], dict[str, Any]] | None:
    rows = [entry for entry in entries if entry.get("kind") == "row"]
    baseline_rows = [
        entry
        for entry in rows
        if isinstance(entry.get("spec"), Mapping)
        and entry.get("spec", {}).get("role") == "baseline"
    ]
    candidates = baseline_rows or rows
    by_period = {
        period: [
            entry
            for entry in candidates
            if isinstance(entry.get("spec"), Mapping)
            and entry.get("spec", {}).get("period") == period
        ]
        for period in ("current", "previous")
    }
    if len(by_period["current"]) != 1 or len(by_period["previous"]) != 1:
        return None
    current = by_period["current"][0]
    previous = by_period["previous"][0]
    current_shape = _comparable_query_shape(current)
    if current_shape is None or current_shape != _comparable_query_shape(previous):
        return None
    measure = current.get("spec", {}).get("measure")
    current_row = current.get("row")
    previous_row = previous.get("row")
    if not measure or not isinstance(current_row, Mapping) or not isinstance(previous_row, Mapping):
        return None
    query = current.get("query")
    dimensions = query.get("dimensions") if isinstance(query, Mapping) else None
    if not isinstance(dimensions, (list, tuple)):
        return None
    if any(
        dimension not in current_row
        or dimension not in previous_row
        or current_row[dimension] != previous_row[dimension]
        for dimension in dimensions
    ):
        return None
    if not current.get("period") or not previous.get("period"):
        return None
    current_value = _decimal(current_row.get(measure))
    previous_value = _decimal(previous_row.get(measure))
    if current_value is None or previous_value is None:
        return None
    delta = current_value - previous_value
    direction = "增加" if delta > 0 else "减少" if delta < 0 else "持平"
    delta_text = _number(abs(delta))
    if previous_value == 0:
        change = f"{direction} {delta_text}（上期为 0，百分比变化不可计算）"
    elif delta:
        percent = delta / previous_value * Decimal("100")
        change = f"{direction} {delta_text}（{percent:+.2f}%）"
    else:
        change = "持平（0.00%）"
    text = (
        f"本期 {_format_period(current.get('period')) or '未标明期间'} 的{_member_label(measure)}为 "
        f"{_value(str(measure), current_row[measure])}；上期 "
        f"{_format_period(previous.get('period')) or '未标明期间'} 为 "
        f"{_value(str(measure), previous_row[measure])}；同口径比较{change}"
        f"（查询 {current['query_id']}、{previous['query_id']}）"
    )
    return text, current, previous


def _render_cube_fact(pack: Mapping[str, Any], claim: Claim) -> str:
    cube = _as_dict(pack.get("cube_evidence"))
    lookup = _cube_lookup(cube)
    entries = [lookup[reference] for reference in claim.evidence_refs if reference in lookup]
    comparison = _comparison(entries)
    if comparison:
        text, current, previous = comparison
        extras = [entry for entry in entries if entry is not current and entry is not previous]
        suffix = f"；另有 {len(extras)} 个明细证据项详见引用" if extras else ""
        return f"事实：{text}{suffix}。"

    parts: list[str] = []
    missing = False
    shown_entries = entries[:3]
    for entry in shown_entries:
        kind = entry["kind"]
        if kind == "row":
            parts.append(
                f"{_query_label(entry)}第 {entry['row_index'] + 1} 行：{_row_values(entry.get('row'))}"
            )
        elif kind == "query":
            rows = entry.get("rows") or []
            if not rows:
                label = _query_label(entry)
                spacer = "" if label.endswith("）") else " "
                parts.append(f"{label}{spacer}未返回可陈述的数据")
                missing = True
            else:
                shown = rows[:2]
                summary = "；".join(
                    f"第 {index + 1} 行：{_row_values(row)}" for index, row in enumerate(shown)
                )
                remainder = f"；其余 {len(rows) - len(shown)} 行详见该查询引用" if len(rows) > len(shown) else ""
                parts.append(f"{_query_label(entry)}返回 {summary}{remainder}")
        elif kind == "key":
            parts.append(
                f"{_member_label(entry['name'])}={_value(entry['name'], entry['value'])}"
                f"（Cube 关键值 {entry['name']}）"
            )
        elif kind == "calculation":
            parts.append(
                f"{_member_label(entry['name'])}={_value(entry['name'], entry['value'])}"
                f"（计算 {entry['name']}）"
            )
    if len(entries) > len(shown_entries):
        parts.append(f"其余 {len(entries) - len(shown_entries)} 个证据项详见引用")
    if not parts:
        return "事实：所引用的 Cube 证据不存在可陈述的数据；当前证据不足，不能给出数值结论。"
    periods = {
        entry.get("spec", {}).get("period")
        for entry in entries
        if isinstance(entry.get("spec"), Mapping)
    }
    incomparable = {"current", "previous"}.issubset(periods)
    suffix = ""
    if missing and not any(entry["kind"] != "query" for entry in entries):
        suffix = "；当前证据不足，不能给出数值结论"
    elif incomparable:
        suffix = "；两项证据不同口径，未计算期间变化"
    return f"事实：{'；'.join(parts)}{suffix}。"


def _ontology_lookup(pack: Mapping[str, Any]) -> tuple[dict[str, dict[str, Any]], dict[str, dict[str, Any]]]:
    lookup: dict[str, dict[str, Any]] = {}
    objects: dict[str, dict[str, Any]] = {}
    for item in pack.get("ontology_objects") or []:
        data = _as_dict(item)
        object_id = str(data.get("object_id", ""))
        objects[object_id] = data
        lookup[f"ontology:object:{quote(object_id, safe='')}"] = {"kind": "object", **data}
    for item in pack.get("ontology_links") or []:
        data = _as_dict(item)
        lookup[f"ontology:link:{quote(str(data.get('link_id', '')), safe='')}"] = {"kind": "link", **data}
    for item in pack.get("ontology_events") or []:
        data = _as_dict(item)
        lookup[f"ontology:event:{quote(str(data.get('event_id', '')), safe='')}"] = {"kind": "event", **data}
    return lookup, objects


def _object_name(objects: Mapping[str, Mapping[str, Any]], object_id: object) -> str:
    item = objects.get(str(object_id), {})
    return str(item.get("name") or object_id)


def _render_ontology_item(entry: Mapping[str, Any], objects: Mapping[str, Mapping[str, Any]]) -> str:
    if entry["kind"] == "object":
        return (
            f"业务对象“{entry.get('name') or entry.get('object_id')}”"
            f"（{_OBJECT_TYPE_LABELS.get(str(entry.get('object_type')), entry.get('object_type'))}，"
            f"{entry.get('object_id')}）"
        )
    if entry["kind"] == "link":
        start = entry.get("valid_from")
        end = entry.get("valid_to") or "持续有效"
        source = _object_name(objects, entry.get("source_object_id"))
        target = _object_name(objects, entry.get("target_object_id"))
        relation = {
            "campaign_active_in_region": "在",
            "campaign_targets_product_category": "面向",
        }.get(str(entry.get("link_type")), "关联")
        return f"“{source}”{relation}“{target}”生效（{start} 至 {end}，关系 {entry.get('link_id')}）"
    campaign = _object_name(objects, entry.get("campaign_id"))
    actual_end = entry.get("actual_end_on") or str(entry.get("occurred_at", ""))[:10]
    return (
        f"活动“{campaign}”于 {actual_end} 提前结束，原计划结束日为 {entry.get('planned_end_on')}"
        f"（事件 {entry.get('event_id')}，对象 {entry.get('campaign_id')}）"
    )


def _render_ontology_fact(pack: Mapping[str, Any], claim: Claim) -> str:
    lookup, objects = _ontology_lookup(pack)
    parts = [
        _render_ontology_item(lookup[reference], objects)
        for reference in claim.evidence_refs
        if reference in lookup
    ]
    if not parts:
        return "事实：所引用的 Ontology 证据不存在可陈述的业务对象、关系或事件；当前证据不足。"
    shown = parts[:4]
    if len(parts) > len(shown):
        shown.append(f"其余 {len(parts) - len(shown)} 项详见引用")
    return f"事实：{'；'.join(shown)}。"


def _render_association(pack: Mapping[str, Any], claim: Claim) -> str:
    cube = _as_dict(pack.get("cube_evidence"))
    cube_lookup = _cube_lookup(cube)
    cube_entries = [cube_lookup[reference] for reference in claim.evidence_refs if reference in cube_lookup]
    ontology_lookup, objects = _ontology_lookup(pack)
    events = [ontology_lookup[reference] for reference in claim.evidence_refs if reference in ontology_lookup and ontology_lookup[reference]["kind"] == "event"]
    referenced_objects = [ontology_lookup[reference] for reference in claim.evidence_refs if reference in ontology_lookup and ontology_lookup[reference]["kind"] == "object"]
    details: list[str] = []
    rows = [entry for entry in cube_entries if entry.get("kind") == "row"]
    overlapping_pair = next(
        (
            (entry, event)
            for entry in cube_entries
            for event in events
            if entry.get("period")
            and entry["period"][0]
            <= str(event.get("actual_end_on") or event.get("occurred_at", ""))[:10]
            <= entry["period"][1]
        ),
        None,
    )
    dimension_rows = (
        [overlapping_pair[0]]
        if overlapping_pair and overlapping_pair[0].get("kind") == "row"
        else rows
    )
    bindings = [_as_dict(item) for item in pack.get("dimension_bindings") or []]
    for row_entry in dimension_rows:
        row = row_entry.get("row")
        if not isinstance(row, Mapping):
            continue
        for binding in bindings:
            member = str(binding.get("cube_member_id", ""))
            if str(row.get(member)) != str(binding.get("cube_filter_value")):
                continue
            bound = objects.get(str(binding.get("object_id")))
            referenced_object_ids = {str(item.get("object_id")) for item in referenced_objects}
            if bound and (not referenced_object_ids or str(binding.get("object_id")) in referenced_object_ids):
                details.append(
                    f"查询 {row_entry['query_id']} 的{_member_label(member)}={row[member]}"
                    f"与业务对象“{bound.get('name') or bound.get('object_id')}”匹配"
                )
                break
        if details:
            break
    if overlapping_pair:
        cube_entry, event = overlapping_pair
        campaign = _object_name(objects, event.get("campaign_id"))
        event_date = event.get("actual_end_on") or str(event.get("occurred_at", ""))[:10]
        details.append(
            f"数据周期 {_format_period(cube_entry['period'])} 包含活动“{campaign}”的提前结束日 {event_date}"
        )
    elif events and any(entry.get("period") for entry in cube_entries):
        event = events[0]
        cube_entry = next(entry for entry in cube_entries if entry.get("period"))
        campaign = _object_name(objects, event.get("campaign_id"))
        event_date = event.get("actual_end_on") or str(event.get("occurred_at", ""))[:10]
        details.append(
            f"数据周期 {_format_period(cube_entry['period'])} 与活动“{campaign}”的提前结束日 "
            f"{event_date} 不重合，未验证时间关联"
        )
        return f"关联：{'，且'.join(details)}；不证明因果。"
    elif events and cube_entries:
        event = events[0]
        campaign = _object_name(objects, event.get("campaign_id"))
        event_date = event.get("actual_end_on") or str(event.get("occurred_at", ""))[:10]
        details.append(
            f"引用的查询未提供可核对期间，活动“{campaign}”的提前结束日为 {event_date}，"
            "未验证时间关联"
        )
        return f"关联：{'，且'.join(details)}；不证明因果。"
    relationship = _RELATIONSHIP_LABELS[claim.relationship_kind]
    if details:
        return f"关联：{'，且'.join(details)}；这仅是{relationship}，不证明因果。"
    return f"关联：所引用的 Cube 与 Ontology 证据存在{relationship}；这仅是关联，不证明因果。"


def _render_claim_with_pack(claim: Claim, pack: Mapping[str, Any]) -> str:
    if claim.type == "fact":
        return (
            _render_cube_fact(pack, claim)
            if claim.fact_kind == "cube_observation"
            else _render_ontology_fact(pack, claim)
        )
    if claim.type == "association":
        return _render_association(pack, claim)
    if claim.type == "hypothesis":
        return f"待确认假设：{claim.statement}"
    return f"建议：{claim.statement}"


def render_claim(claim: Claim, pack: HybridEvidencePack | Mapping[str, Any] | None = None) -> str:
    """Render one claim; evidence-backed facts require the optional pack."""

    if pack is not None:
        return _render_claim_with_pack(claim, _as_dict(pack))
    if claim.type == "fact":
        source = "Cube 数字" if claim.fact_kind == "cube_observation" else "Ontology 业务"
        return f"事实：已验证 {source}证据。"
    if claim.type == "association":
        return f"关联：Cube 数字与 Ontology 业务证据存在{_RELATIONSHIP_LABELS[claim.relationship_kind]}；该关联不证明因果。"
    if claim.type == "hypothesis":
        return f"待确认假设：{claim.statement}"
    return f"建议：{claim.statement}"


def render_hybrid_claims(pack: HybridEvidencePack | Mapping[str, Any]) -> list[str]:
    """Return one deterministic, evidence-derived display block per structured claim."""

    payload = _as_dict(pack)
    return [
        _render_claim_with_pack(Claim.model_validate(item), payload)
        for item in payload.get("claims") or []
    ]


def render_hybrid_answer(pack: HybridEvidencePack) -> str:
    return "\n".join(render_hybrid_claims(pack))
