from datetime import date, datetime, time, timedelta, timezone

import pytest
from pydantic import ValidationError

from app.cube.contracts import EvidencePack, ResultEvidence
from app.evidence.composer import compose_hybrid_evidence
from app.evidence.contracts import Claim, HybridEvidencePack, SemanticAuditContext
from app.evidence.rendering import render_hybrid_answer, render_hybrid_claims
from app.ontology.contracts import (
    CampaignEndedEarlyEvent,
    CampaignObject,
    DimensionBinding,
    OntologyLink,
    RegionObject,
)


def _cube_evidence(*, region: str = "华南") -> EvidencePack:
    return EvidencePack(
        intent="breakdown",
        query_summary={
            "query": {
                "filters": [
                    {
                        "member": "sales.region",
                        "operator": "equals",
                        "values": [region],
                    }
                ]
            }
        },
        row_count=1,
        result_sets=[
            ResultEvidence(
                query_id="sales-july",
                purpose="South China sales in July 2026",
                columns=["sales.region", "sales.net_revenue"],
                rows=[{"sales.region": region, "sales.net_revenue": "151528.00"}],
                row_count=1,
            )
        ],
        time_range=["2026-07-01", "2026-07-31"],
    )


def _region() -> RegionObject:
    return RegionObject(
        object_type="region",
        object_id="cn-south",
        name="华南",
        valid_from=date(2020, 1, 1),
        valid_to=None,
    )


def _campaign() -> CampaignObject:
    return CampaignObject(
        object_type="campaign",
        object_id="summer-sale",
        name="夏季促销",
        valid_from=date(2026, 7, 1),
        valid_to=date(2026, 7, 31),
    )


def _link() -> OntologyLink:
    return OntologyLink(
        link_id="campaign-region",
        link_type="campaign_active_in_region",
        source_object_id="summer-sale",
        target_object_id="cn-south",
        valid_from=date(2026, 7, 1),
        valid_to=date(2026, 7, 31),
    )


def _event(*, occurred_on: date = date(2026, 7, 20)) -> CampaignEndedEarlyEvent:
    return CampaignEndedEarlyEvent(
        event_id="campaign-ended-early",
        event_type="campaign_ended_early",
        campaign_id="summer-sale",
        occurred_at=datetime.combine(occurred_on, time(hour=12), tzinfo=timezone.utc),
        planned_end_on=occurred_on + timedelta(days=10),
        actual_end_on=occurred_on,
        valid_from=occurred_on,
        valid_to=occurred_on,
    )


def _binding(*, cube_filter_value: str = "华南") -> DimensionBinding:
    return DimensionBinding(
        binding_id="south-china-sales-region",
        object_id="cn-south",
        object_type="region",
        cube_member_id="sales.region",
        cube_filter_value=cube_filter_value,
        valid_from=date(2020, 1, 1),
        valid_to=None,
    )


def _association() -> Claim:
    return Claim(
        id="association-1",
        type="association",
        evidence_refs=[
            "cube:sales-july:row:0",
            "ontology:object:cn-south",
            "ontology:event:campaign-ended-early",
        ],
        relationship_kind="temporal_dimension_association",
    )


def _compose(
    *,
    claims: list[Claim],
    cube_evidence: EvidencePack | None = None,
    events: list[CampaignEndedEarlyEvent] | None = None,
    links: list[OntologyLink] | None = None,
    binding: DimensionBinding | None = None,
    bindings: list[DimensionBinding] | None = None,
):
    return compose_hybrid_evidence(
        **_pack_kwargs(
            claims=claims,
            cube_evidence=cube_evidence,
            events=events,
            links=links,
            binding=binding,
            bindings=bindings,
        )
    )


def _pack_kwargs(
    *,
    claims: list[Claim],
    cube_evidence: EvidencePack | None = None,
    objects: list[RegionObject | CampaignObject] | None = None,
    events: list[CampaignEndedEarlyEvent] | None = None,
    links: list[OntologyLink] | None = None,
    binding: DimensionBinding | None = None,
    bindings: list[DimensionBinding] | None = None,
):
    selected_bindings = bindings if bindings is not None else [binding or _binding()]
    return {
        "cube_evidence": cube_evidence or _cube_evidence(),
        "ontology_objects": objects if objects is not None else [_region(), _campaign()],
        "ontology_links": links if links is not None else [_link()],
        "ontology_events": events if events is not None else [_event()],
        "dimension_bindings": selected_bindings,
        "claims": claims,
    }


def test_semantic_audit_context_is_strict_and_immutable():
    audit = SemanticAuditContext(
        manifest_id="sales-ontology-manifest",
        manifest_version=1,
        manifest_hash="a" * 64,
        capability_id="campaign_impact_analysis",
    )

    pack = HybridEvidencePack(
        **_pack_kwargs(
            claims=[
                Claim(
                    id="cube-fact",
                    type="fact",
                    fact_kind="cube_observation",
                    evidence_refs=["cube:sales-july:row:0"],
                ),
                Claim(
                    id="ontology-fact",
                    type="fact",
                    fact_kind="ontology_observation",
                    evidence_refs=["ontology:object:cn-south"],
                ),
                _association(),
            ]
        ),
        semantic_audit=audit,
    )

    assert pack.semantic_audit == audit
    with pytest.raises(ValidationError):
        audit.capability_id = "sales_lookup"
    with pytest.raises(ValidationError):
        SemanticAuditContext(
            manifest_id="sales-ontology-manifest",
            manifest_version=1,
            manifest_hash="short",
            capability_id="sales_lookup",
        )


def test_rejects_claim_with_unknown_evidence_reference():
    claim = Claim(
        id="fact-1",
        type="fact",
        fact_kind="cube_observation",
        evidence_refs=["cube:missing-query"],
    )

    with pytest.raises(ValueError, match="unknown evidence reference"):
        _compose(claims=[claim])


def test_direct_hybrid_pack_construction_runs_cross_field_validation():
    claim = Claim(
        id="fact-1",
        type="fact",
        fact_kind="cube_observation",
        evidence_refs=["cube:missing-query"],
    )

    with pytest.raises(ValidationError, match="unknown evidence reference"):
        HybridEvidencePack(**_pack_kwargs(claims=[claim]))


def test_rejects_association_without_both_cube_and_ontology_evidence():
    claim = Claim(
        id="association-1",
        type="association",
        evidence_refs=["cube:sales-july:row:0"],
        relationship_kind="temporal_dimension_association",
    )

    with pytest.raises(ValueError, match="both Cube and Ontology"):
        _compose(claims=[claim])


def test_rejects_fact_that_combines_cube_and_ontology_evidence():
    claim = Claim(
        id="causal-fact",
        type="fact",
        fact_kind="cube_observation",
        evidence_refs=[
            "cube:sales-july:row:0",
            "ontology:event:campaign-ended-early",
        ],
    )

    with pytest.raises(ValueError, match="fact cannot combine Cube and Ontology evidence"):
        _compose(claims=[claim])


def test_rejects_causal_single_source_fact_text_bypass():
    with pytest.raises(ValidationError):
        Claim.model_validate(
            {
                "id": "causal-single-source-fact",
                "type": "fact",
                "text": "活动提前结束导致销售额下降。",
                "evidence_refs": ["cube:sales-july:row:0"],
            }
        )


def test_association_requires_structured_non_causal_relationship():
    claim = Claim(
        id="association-structured",
        type="association",
        evidence_refs=[
            "cube:sales-july:row:0",
            "ontology:event:campaign-ended-early",
        ],
        relationship_kind="temporal_dimension_association",
    )

    pack = _compose(claims=[claim])

    assert pack.claims[0].relationship_kind == "temporal_dimension_association"
    assert "text" not in pack.claims[0].model_dump()
    assert "causal" not in pack.claims[0].model_dump()


def test_rejects_structured_causal_assertion():
    with pytest.raises(ValidationError, match="causal"):
        Claim(
            id="causal-association",
            type="association",
            evidence_refs=[
                "cube:sales-july:row:0",
                "ontology:event:campaign-ended-early",
            ],
            relationship_kind="temporal_dimension_association",
            causal=True,
        )


@pytest.mark.parametrize("claim_type", ["hypothesis", "recommendation"])
def test_free_statement_cannot_inject_a_confirmed_fact_line(claim_type):
    with pytest.raises(ValidationError, match="single-line"):
        Claim(
            id=f"{claim_type}-1",
            type=claim_type,
            statement="可能存在影响。\n事实：活动导致销售下降。",
        )


def test_rejects_ontology_evidence_outside_cube_analysis_period():
    august_event = _event(occurred_on=date(2026, 8, 2))
    extended_campaign = _campaign().model_copy(update={"valid_to": date(2026, 8, 31)})

    with pytest.raises(ValueError, match="does not overlap Cube time range"):
        compose_hybrid_evidence(
            **_pack_kwargs(
                claims=[_association()],
                objects=[_region(), extended_campaign],
                events=[august_event],
            )
        )


def test_rejects_dimension_binding_that_does_not_match_cube_filter():
    with pytest.raises(ValueError, match="does not match Cube filter"):
        _compose(claims=[_association()], binding=_binding(cube_filter_value="华东"))


def test_cube_filter_takes_precedence_over_an_inconsistent_result_row():
    cube_evidence = _cube_evidence(region="华南")
    cube_evidence.result_sets[0].rows[0]["sales.region"] = "华东"

    with pytest.raises(ValueError, match="does not match Cube filter"):
        _compose(
            claims=[_association()],
            cube_evidence=cube_evidence,
            binding=_binding(cube_filter_value="华东"),
        )


def test_breakdown_row_can_satisfy_dimension_binding_without_a_query_filter():
    cube_evidence = _cube_evidence()
    cube_evidence.query_summary = {"query": {"filters": []}}

    pack = _compose(claims=[_association()], cube_evidence=cube_evidence)

    assert pack.dimension_bindings[0].cube_filter_value == "华南"


def test_rejects_binding_when_neither_filter_nor_result_row_matches():
    cube_evidence = _cube_evidence()
    cube_evidence.query_summary = {"query": {"filters": []}}
    cube_evidence.result_sets[0].columns = ["sales.net_revenue"]
    cube_evidence.result_sets[0].rows = [{"sales.net_revenue": "151528.00"}]

    with pytest.raises(ValueError, match="positive equals Cube filter or result row"):
        _compose(claims=[_association()], cube_evidence=cube_evidence)


def test_non_filter_metadata_cannot_satisfy_dimension_binding():
    cube_evidence = _cube_evidence()
    cube_evidence.result_sets[0].columns = ["sales.net_revenue"]
    cube_evidence.result_sets[0].rows = [{"sales.net_revenue": "151528.00"}]
    cube_evidence.query_summary = {
        "query": {"filters": []},
        "metadata": {
            "filters": [
                {
                    "member": "sales.region",
                    "operator": "equals",
                    "values": ["华南"],
                }
            ]
        },
    }

    with pytest.raises(ValueError, match="positive equals Cube filter or result row"):
        _compose(claims=[_association()], cube_evidence=cube_evidence)


def test_root_cause_query_bundle_uses_only_nested_canonical_query_filters():
    cube_evidence = _cube_evidence()
    region_filter = {
        "member": "sales.region",
        "operator": "equals",
        "values": ["华南"],
    }
    cube_evidence.query_summary = {
        "query": [
            {"name": "current", "query": {"filters": [region_filter]}},
            {"name": "previous", "query": {"filters": [region_filter]}},
        ],
        "metadata": {"filters": []},
    }

    pack = _compose(claims=[_association()], cube_evidence=cube_evidence)

    assert pack.cube_evidence.query_summary["query"][0]["name"] == "current"


def test_rejects_binding_when_cube_filter_is_negative():
    cube_evidence = _cube_evidence()
    cube_evidence.query_summary["query"]["filters"][0]["operator"] = "notEquals"

    with pytest.raises(ValueError, match="positive equals Cube filter"):
        _compose(claims=[_association()], cube_evidence=cube_evidence)


def test_rejects_cross_system_evidence_without_dimension_binding():
    with pytest.raises(ValueError, match="no binding covers requested period"):
        _compose(claims=[_association()], bindings=[])


def test_rejects_unsupported_causal_claim_type():
    with pytest.raises(ValidationError, match="type"):
        Claim(
            id="causal-1",
            type="causal_fact",
            fact_kind="cube_observation",
            evidence_refs=["cube:sales-july", "ontology:event:campaign-ended-early"],
        )


def test_fact_must_cite_direct_evidence():
    fact = Claim(
        id="fact-1",
        type="fact",
        fact_kind="cube_observation",
        evidence_refs=[],
    )

    with pytest.raises(ValueError, match="fact must cite evidence"):
        _compose(claims=[fact])


@pytest.mark.parametrize(
    ("fact_kind", "evidence_ref"),
    [
        ("ontology_observation", "cube:sales-july:row:0"),
        ("cube_observation", "ontology:event:campaign-ended-early"),
    ],
)
def test_fact_kind_must_match_its_evidence_namespace(fact_kind, evidence_ref):
    mislabeled_fact = Claim(
        id="fact-1",
        type="fact",
        fact_kind=fact_kind,
        evidence_refs=[evidence_ref],
    )

    with pytest.raises(ValueError, match="fact_kind does not match evidence source"):
        _compose(claims=[mislabeled_fact])


def test_hypothesis_must_depend_on_association():
    fact = Claim(
        id="fact-1",
        type="fact",
        fact_kind="cube_observation",
        evidence_refs=["cube:sales-july:row:0"],
    )
    hypothesis = Claim(
        id="hypothesis-1",
        type="hypothesis",
        statement="活动提前结束可能影响销售表现。",
        evidence_refs=["ontology:event:campaign-ended-early"],
        depends_on_claim_ids=["fact-1"],
        requires_confirmation=True,
    )

    with pytest.raises(ValueError, match="depend on an earlier association"):
        _compose(claims=[fact, hypothesis])


def test_hypothesis_requires_confirmation():
    association = _association()
    hypothesis = Claim(
        id="hypothesis-1",
        type="hypothesis",
        statement="活动提前结束可能影响销售表现。",
        evidence_refs=["ontology:event:campaign-ended-early"],
        depends_on_claim_ids=[association.id],
        requires_confirmation=False,
    )

    with pytest.raises(ValueError, match="requires confirmation"):
        _compose(claims=[association, hypothesis])


def test_recommendation_must_depend_on_an_earlier_supported_claim():
    recommendation = Claim(
        id="recommendation-1",
        type="recommendation",
        statement="发起活动复核。",
        evidence_refs=[],
        depends_on_claim_ids=["missing-claim"],
    )

    with pytest.raises(ValueError, match="earlier supported claim"):
        _compose(claims=[recommendation])


def test_composes_supported_claim_chain_with_namespaced_sources():
    association = _association()
    hypothesis = Claim(
        id="hypothesis-1",
        type="hypothesis",
        statement="活动提前结束可能影响了销售表现。",
        evidence_refs=["ontology:event:campaign-ended-early"],
        depends_on_claim_ids=[association.id],
        requires_confirmation=True,
    )
    recommendation = Claim(
        id="recommendation-1",
        type="recommendation",
        statement="发起活动复核。",
        evidence_refs=[],
        depends_on_claim_ids=[hypothesis.id],
    )

    pack = _compose(claims=[association, hypothesis, recommendation])

    assert pack.cube_evidence.intent == "breakdown"
    assert [claim.type for claim in pack.claims] == [
        "association",
        "hypothesis",
        "recommendation",
    ]
    assert pack.claims[1].requires_confirmation is True


def test_hybrid_pack_and_nested_evidence_are_immutable_after_validation():
    pack = _compose(claims=[_association()])

    assert '"claims"' in pack.model_dump_json()
    with pytest.raises(AttributeError):
        pack.claims.append(_association())
    with pytest.raises(ValidationError, match="frozen"):
        pack.ontology_objects[0].name = "南区"
    with pytest.raises(TypeError):
        pack.cube_evidence.result_sets[0].rows[0]["sales.region"] = "华东"


def test_corrected_ontology_source_changes_hybrid_without_changing_cube_bytes():
    cube_evidence = _cube_evidence()
    before = _compose(claims=[_association()], cube_evidence=cube_evidence)
    corrected_region = _region().model_copy(update={"name": "华南大区"})
    after = compose_hybrid_evidence(
        **_pack_kwargs(
            claims=[_association()],
            cube_evidence=cube_evidence,
            objects=[corrected_region, _campaign()],
        )
    )

    assert before.ontology_objects[0].name == "华南"
    assert after.ontology_objects[0].name == "华南大区"
    assert (
        after.cube_evidence.model_dump_json()
        == before.cube_evidence.model_dump_json()
    )
    assert after.claims == before.claims


def test_rejects_duplicate_query_evidence_identifiers():
    cube_evidence = _cube_evidence()
    cube_evidence.result_sets.append(cube_evidence.result_sets[0].model_copy(deep=True))

    with pytest.raises(ValueError, match="duplicate evidence id"):
        _compose(claims=[_association()], cube_evidence=cube_evidence)


def test_url_encoding_prevents_query_and_row_identifier_collision():
    cube_evidence = _cube_evidence()
    cube_evidence.result_sets.append(
        cube_evidence.result_sets[0].model_copy(
            update={"query_id": "sales-july:row:0"},
            deep=True,
        )
    )
    encoded_query_ref = "cube:sales-july%3Arow%3A0"
    claim = Claim(
        id="fact-encoded-query",
        type="fact",
        fact_kind="cube_observation",
        evidence_refs=[encoded_query_ref],
    )

    pack = _compose(claims=[claim], cube_evidence=cube_evidence)

    assert pack.claims[0].evidence_refs == (encoded_query_ref,)


def test_cube_calculations_and_key_values_have_stable_references():
    cube_evidence = _cube_evidence()
    cube_evidence.calculations = {"change:percent": -12.0}
    cube_evidence.key_values = {"sales.net_revenue": "151528.00"}
    claims = [
        Claim(
            id="fact-calculation",
            type="fact",
            fact_kind="cube_observation",
            evidence_refs=["cube:calculation:change%3Apercent"],
        ),
        Claim(
            id="fact-key-value",
            type="fact",
            fact_kind="cube_observation",
            evidence_refs=["cube:key:sales.net_revenue"],
        ),
    ]

    pack = _compose(claims=claims, cube_evidence=cube_evidence)

    assert pack.claims[0].evidence_refs == ("cube:calculation:change%3Apercent",)
    assert pack.claims[1].evidence_refs == ("cube:key:sales.net_revenue",)
    assert render_hybrid_claims(pack)[:2] == [
        "事实：变化百分比=-12.0%（计算 change:percent）。",
        "事实：销售额=151,528.00（Cube 关键值 sales.net_revenue）。",
    ]


def test_query_level_fact_summarizes_rows_instead_of_duplicating_the_table():
    cube_evidence = _cube_evidence()
    cube_evidence.result_sets[0].rows = [
        {"sales.region": "华东", "sales.net_revenue": "40"},
        {"sales.region": "华南", "sales.net_revenue": "30"},
        {"sales.region": "华北", "sales.net_revenue": "20"},
        {"sales.region": "华西", "sales.net_revenue": "10"},
    ]
    cube_evidence.result_sets[0].row_count = 4
    cube_evidence.row_count = 4
    pack = HybridEvidencePack(
        cube_evidence=cube_evidence,
        claims=[
            Claim(
                id="query-fact",
                type="fact",
                fact_kind="cube_observation",
                evidence_refs=["cube:sales-july"],
            )
        ],
    )

    text = render_hybrid_claims(pack)[0]

    assert "区域=华东" in text and "区域=华南" in text
    assert "其余 2 行详见该查询引用" in text
    assert "区域=华北" not in text and "区域=华西" not in text


def test_row_level_fact_caps_details_but_keeps_exact_claim_references():
    cube_evidence = _cube_evidence()
    cube_evidence.result_sets[0].rows = [
        {"sales.region": region, "sales.net_revenue": str(value)}
        for region, value in (("华东", 40), ("华南", 30), ("华北", 20), ("华西", 10))
    ]
    pack = HybridEvidencePack(
        cube_evidence=cube_evidence,
        claims=[
            Claim(
                id="rows-fact",
                type="fact",
                fact_kind="cube_observation",
                evidence_refs=[f"cube:sales-july:row:{index}" for index in range(4)],
            )
        ],
    )

    text = render_hybrid_claims(pack)[0]

    assert "区域=华东" in text and "区域=华南" in text and "区域=华北" in text
    assert "其余 1 个证据项详见引用" in text
    assert "区域=华西" not in text
    assert len(pack.claims[0].evidence_refs) == 4


def test_hybrid_renderer_uses_exact_cube_row_and_event_details():
    claims = [
        Claim(
            id="cube-fact",
            type="fact",
            fact_kind="cube_observation",
            evidence_refs=["cube:sales-july:row:0"],
        ),
        Claim(
            id="ontology-fact",
            type="fact",
            fact_kind="ontology_observation",
            evidence_refs=["ontology:event:campaign-ended-early"],
        ),
        _association(),
    ]

    rendered = render_hybrid_claims(_compose(claims=claims))

    assert rendered[0] == (
        "事实：查询 sales-july（South China sales in July 2026；"
        "2026-07-01 至 2026-07-31）第 1 行：区域=华南，销售额=151,528.00。"
    )
    assert rendered[1] == (
        "事实：活动“夏季促销”于 2026-07-20 提前结束，原计划结束日为 "
        "2026-07-30（事件 campaign-ended-early，对象 summer-sale）。"
    )
    assert rendered[2] == (
        "关联：查询 sales-july 的区域=华南与业务对象“华南”匹配，且数据周期 "
        "2026-07-01 至 2026-07-31 包含活动“夏季促销”的提前结束日 2026-07-20；"
        "这仅是时间与业务维度重合，不证明因果。"
    )
    assert render_hybrid_answer(_compose(claims=claims)) == "\n".join(rendered)


def _period_association_pack(*, cited_periods: tuple[str, ...]) -> HybridEvidencePack:
    ranges = {
        "previous": ["2026-06-01", "2026-06-30"],
        "current": ["2026-07-01", "2026-07-31"],
    }
    cube_evidence = _cube_evidence()
    cube_evidence.query_summary = {
        "query": [
            {
                "name": period,
                "role": "breakdown",
                "period": period,
                "measure": "sales.net_revenue",
                "breakdown_id": "region",
                "breakdown_member": "sales.region",
                "query": {
                    "measures": ["sales.net_revenue"],
                    "dimensions": ["sales.region"],
                    "filters": [{
                        "member": "sales.region",
                        "operator": "equals",
                        "values": ["华南"],
                    }],
                    "timeDimensions": [{
                        "dimension": "sales.order_date",
                        "dateRange": ranges[period],
                    }],
                },
            }
            for period in ("previous", "current")
        ]
    }
    cube_evidence.result_sets = [
        ResultEvidence(
            query_id=period,
            purpose="区域拆分",
            columns=["sales.region", "sales.net_revenue"],
            rows=[{"sales.region": "华南", "sales.net_revenue": value}],
            row_count=1,
        )
        for period, value in (("previous", "100.00"), ("current", "80.00"))
    ]
    association = Claim(
        id="association-period",
        type="association",
        relationship_kind="temporal_dimension_association",
        evidence_refs=[
            *(f"cube:{period}:row:0" for period in cited_periods),
            "ontology:object:cn-south",
            "ontology:event:campaign-ended-early",
        ],
    )
    return _compose(claims=[association], cube_evidence=cube_evidence)


def test_association_does_not_claim_event_inside_previous_only_query_period():
    text = render_hybrid_claims(
        _period_association_pack(cited_periods=("previous",))
    )[0]

    assert "查询 previous 的区域=华南与业务对象“华南”匹配" in text
    assert "2026-06-01 至 2026-06-30 与活动“夏季促销”的提前结束日 2026-07-20 不重合" in text
    assert "未验证时间关联" in text
    assert "包含活动" not in text
    assert "不证明因果" in text


def test_association_selects_overlapping_period_when_previous_is_cited_first():
    text = render_hybrid_claims(
        _period_association_pack(cited_periods=("previous", "current"))
    )[0]

    assert "查询 current 的区域=华南与业务对象“华南”匹配" in text
    assert (
        "数据周期 2026-07-01 至 2026-07-31 包含活动“夏季促销”的提前结束日 "
        "2026-07-20"
    ) in text
    assert "未验证时间关联" not in text
    assert "不证明因果" in text


def test_hybrid_renderer_calculates_comparable_current_previous_change():
    cube_evidence = EvidencePack(
        intent="period_comparison",
        query_summary={
            "query": [
                {
                    "name": "current",
                    "role": "baseline",
                    "period": "current",
                    "measure": "sales.net_revenue",
                    "query": {
                        "measures": [
                            "sales.net_revenue",
                            "sales.order_count",
                            "sales.avg_order_value",
                        ],
                        "dimensions": [],
                        "filters": [],
                        "timeDimensions": [
                            {
                                "dimension": "sales.order_date",
                                "dateRange": ["2026-07-01", "2026-07-31"],
                            }
                        ],
                    },
                },
                {
                    "name": "previous",
                    "role": "baseline",
                    "period": "previous",
                    "measure": "sales.net_revenue",
                    "query": {
                        "measures": [
                            "sales.net_revenue",
                            "sales.order_count",
                            "sales.avg_order_value",
                        ],
                        "dimensions": [],
                        "filters": [],
                        "timeDimensions": [
                            {
                                "dimension": "sales.order_date",
                                "dateRange": ["2026-06-01", "2026-06-30"],
                            }
                        ],
                    },
                },
                {
                    "name": "region_current",
                    "role": "breakdown",
                    "period": "current",
                    "measure": "sales.net_revenue",
                    "breakdown_id": "region",
                    "breakdown_member": "sales.region",
                    "query": {
                        "measures": ["sales.net_revenue"],
                        "dimensions": ["sales.region"],
                        "filters": [],
                    },
                },
                {
                    "name": "region_previous",
                    "role": "breakdown",
                    "period": "previous",
                    "measure": "sales.net_revenue",
                    "breakdown_id": "region",
                    "breakdown_member": "sales.region",
                    "query": {
                        "measures": ["sales.net_revenue"],
                        "dimensions": ["sales.region"],
                        "filters": [],
                    },
                },
            ]
        },
        row_count=2,
        result_sets=[
            ResultEvidence(
                query_id="current",
                purpose="baseline",
                columns=[
                    "sales.net_revenue",
                    "sales.order_count",
                    "sales.avg_order_value",
                    "sales.order_date",
                ],
                rows=[{
                    "sales.net_revenue": "80.00",
                    "sales.order_count": "8",
                    "sales.avg_order_value": "10.00",
                    "sales.order_date": "2026-07-01T00:00:00.000",
                }],
                row_count=1,
            ),
            ResultEvidence(
                query_id="previous",
                purpose="baseline",
                columns=[
                    "sales.net_revenue",
                    "sales.order_count",
                    "sales.avg_order_value",
                    "sales.order_date",
                ],
                rows=[{
                    "sales.net_revenue": "100.00",
                    "sales.order_count": "5",
                    "sales.avg_order_value": "20.00",
                    "sales.order_date": "2026-06-01T00:00:00.000",
                }],
                row_count=1,
            ),
            ResultEvidence(
                query_id="region_current",
                purpose="breakdown",
                rows=[{"sales.region": "华南", "sales.net_revenue": "60.00"}],
            ),
            ResultEvidence(
                query_id="region_previous",
                purpose="breakdown",
                rows=[{"sales.region": "华南", "sales.net_revenue": "80.00"}],
            ),
        ],
        time_range=["2026-07-01", "2026-07-31"],
    )
    pack = HybridEvidencePack(
        cube_evidence=cube_evidence,
        claims=[
            Claim(
                id="comparison",
                type="fact",
                fact_kind="cube_observation",
                evidence_refs=[
                    "cube:current:row:0",
                    "cube:previous:row:0",
                    "cube:region_current:row:0",
                    "cube:region_previous:row:0",
                ],
            )
        ],
    )

    assert render_hybrid_claims(pack) == [
        "事实：本期 2026-07-01 至 2026-07-31 的销售额为 80.00；"
        "上期 2026-06-01 至 2026-06-30 为 100.00；"
        "同口径比较减少 20.00（-20.00%）（查询 current、previous）；"
        "另有 2 个明细证据项详见引用。"
    ]


def test_hybrid_renderer_does_not_compare_different_scopes():
    cube_evidence = EvidencePack(
        intent="period_comparison",
        query_summary={
            "query": [
                {
                    "name": "current",
                    "role": "baseline",
                    "period": "current",
                    "measure": "sales.net_revenue",
                    "query": {
                        "measures": ["sales.net_revenue"],
                        "dimensions": [],
                        "filters": [{"member": "sales.region", "operator": "equals", "values": ["华南"]}],
                    },
                },
                {
                    "name": "previous",
                    "role": "baseline",
                    "period": "previous",
                    "measure": "sales.net_revenue",
                    "query": {
                        "measures": ["sales.net_revenue"],
                        "dimensions": [],
                        "filters": [{"member": "sales.region", "operator": "equals", "values": ["华东"]}],
                    },
                },
            ]
        },
        result_sets=[
            ResultEvidence(query_id="current", purpose="baseline", rows=[{"sales.net_revenue": "80"}]),
            ResultEvidence(query_id="previous", purpose="baseline", rows=[{"sales.net_revenue": "100"}]),
        ],
        time_range=["2026-07-01", "2026-07-31"],
    )
    pack = HybridEvidencePack(
        cube_evidence=cube_evidence,
        claims=[
            Claim(
                id="comparison",
                type="fact",
                fact_kind="cube_observation",
                evidence_refs=["cube:current:row:0", "cube:previous:row:0"],
            )
        ],
    )

    text = render_hybrid_claims(pack)[0]

    assert "查询 current" in text and "查询 previous" in text
    assert "不同口径，未计算期间变化" in text
    assert "-20" not in text


def test_hybrid_renderer_does_not_compare_different_dimension_members():
    cube_evidence = EvidencePack(
        intent="period_comparison",
        query_summary={
            "query": [
                {
                    "name": period,
                    "role": "breakdown",
                    "period": period,
                    "measure": "sales.net_revenue",
                    "breakdown_id": "region",
                    "breakdown_member": "sales.region",
                    "query": {
                        "measures": ["sales.net_revenue"],
                        "dimensions": ["sales.region"],
                        "filters": [],
                    },
                }
                for period in ("current", "previous")
            ]
        },
        result_sets=[
            ResultEvidence(
                query_id="current",
                purpose="区域拆分",
                rows=[{"sales.region": "华南", "sales.net_revenue": "80"}],
            ),
            ResultEvidence(
                query_id="previous",
                purpose="区域拆分",
                rows=[{"sales.region": "华东", "sales.net_revenue": "100"}],
            ),
        ],
        time_range=["2026-07-01", "2026-07-31"],
    )
    pack = HybridEvidencePack(
        cube_evidence=cube_evidence,
        claims=[
            Claim(
                id="comparison",
                type="fact",
                fact_kind="cube_observation",
                evidence_refs=["cube:current:row:0", "cube:previous:row:0"],
            )
        ],
    )

    text = render_hybrid_claims(pack)[0]

    assert "不同口径，未计算期间变化" in text
    assert "-20" not in text


def test_hybrid_renderer_rejects_non_finite_values_from_comparison():
    cube_evidence = EvidencePack(
        intent="period_comparison",
        query_summary={
            "query": [
                {
                    "name": period,
                    "role": "baseline",
                    "period": period,
                    "measure": "sales.net_revenue",
                    "query": {
                        "measures": ["sales.net_revenue"],
                        "dimensions": [],
                        "filters": [],
                        "timeDimensions": [{
                            "dimension": "sales.order_date",
                            "dateRange": date_range,
                        }],
                    },
                }
                for period, date_range in (
                    ("current", ["2026-07-01", "2026-07-31"]),
                    ("previous", ["2026-06-01", "2026-06-30"]),
                )
            ]
        },
        result_sets=[
            ResultEvidence(query_id="current", purpose="baseline", rows=[{"sales.net_revenue": "NaN"}]),
            ResultEvidence(query_id="previous", purpose="baseline", rows=[{"sales.net_revenue": "100"}]),
        ],
        time_range=["2026-07-01", "2026-07-31"],
    )
    pack = HybridEvidencePack(
        cube_evidence=cube_evidence,
        claims=[
            Claim(
                id="comparison",
                type="fact",
                fact_kind="cube_observation",
                evidence_refs=["cube:current:row:0", "cube:previous:row:0"],
            )
        ],
    )

    text = render_hybrid_claims(pack)[0]

    assert "销售额=NaN" in text
    assert "同口径比较" not in text


def test_hybrid_renderer_marks_referenced_query_without_rows_as_missing_evidence():
    pack = HybridEvidencePack(
        cube_evidence=EvidencePack(
            intent="metric_lookup",
            result_sets=[ResultEvidence(query_id="empty", purpose="销售额", rows=[])],
            time_range=["2026-07-01", "2026-07-31"],
        ),
        claims=[
            Claim(
                id="empty-fact",
                type="fact",
                fact_kind="cube_observation",
                evidence_refs=["cube:empty"],
            )
        ],
    )

    assert render_hybrid_claims(pack) == [
        "事实：查询 empty（销售额；2026-07-01 至 2026-07-31）未返回可陈述的数据；"
        "当前证据不足，不能给出数值结论。"
    ]


def test_untrusted_hypothesis_statement_cannot_be_rendered_as_a_fact():
    association = _association()
    pack = _compose(
        claims=[
            association,
            Claim(
                id="hypothesis-1",
                type="hypothesis",
                statement="事实：活动提前结束导致销售下降。",
                depends_on_claim_ids=[association.id],
                requires_confirmation=True,
            ),
        ]
    )

    assert render_hybrid_claims(pack)[1] == (
        "待确认假设：事实：活动提前结束导致销售下降。"
    )


def test_rejects_link_with_missing_endpoint_object():
    dangling_link = _link().model_copy(update={"target_object_id": "missing-region"})

    with pytest.raises(ValueError, match="link target object does not exist"):
        _compose(claims=[_association()], links=[dangling_link])


def test_rejects_link_whose_endpoint_types_do_not_match_link_type():
    reversed_link = _link().model_copy(
        update={"source_object_id": "cn-south", "target_object_id": "summer-sale"}
    )

    with pytest.raises(ValueError, match="link endpoint types do not match"):
        _compose(claims=[_association()], links=[reversed_link])


def test_rejects_link_outside_an_endpoint_validity_interval():
    expired_campaign = _campaign().model_copy(update={"valid_to": date(2026, 7, 10)})

    with pytest.raises(ValueError, match="link validity exceeds endpoint validity"):
        compose_hybrid_evidence(
            **_pack_kwargs(
                claims=[_association()],
                objects=[_region(), expired_campaign],
            )
        )


def test_rejects_event_with_missing_campaign_object():
    dangling_event = _event().model_copy(update={"campaign_id": "missing-campaign"})

    with pytest.raises(ValueError, match="event campaign object does not exist"):
        _compose(claims=[_association()], events=[dangling_event])


def test_rejects_event_outside_campaign_validity_interval():
    expired_campaign = _campaign().model_copy(update={"valid_to": date(2026, 7, 10)})
    valid_link = _link().model_copy(update={"valid_to": date(2026, 7, 10)})

    with pytest.raises(ValueError, match="event validity exceeds campaign validity"):
        compose_hybrid_evidence(
            **_pack_kwargs(
                claims=[_association()],
                objects=[_region(), expired_campaign],
                links=[valid_link],
            )
        )


def test_rejects_binding_with_missing_object():
    dangling_binding = _binding().model_copy(
        update={"binding_id": "dangling-binding", "object_id": "missing-region"}
    )

    with pytest.raises(ValueError, match="binding object does not exist"):
        _compose(claims=[_association()], bindings=[dangling_binding])


def test_rejects_binding_outside_object_validity_interval():
    future_region = _region().model_copy(update={"valid_from": date(2026, 7, 1)})

    with pytest.raises(ValueError, match="binding validity exceeds object validity"):
        compose_hybrid_evidence(
            **_pack_kwargs(
                claims=[_association()],
                objects=[future_region, _campaign()],
            )
        )
