import pytest

from app.presentation import AnswerCard


def test_answer_card_exposes_manifest_audit_and_trace():
    audit = {
        "manifest_id": "sales-ontology-manifest",
        "manifest_version": 1,
        "manifest_hash": "a" * 64,
        "capability_id": "sales_lookup",
    }

    card = AnswerCard.from_state(
        {"question": "查询销售额", "answer": "销售额为 100 元", "semantic_audit": audit}
    )

    assert card.semantic_audit == audit
    semantic_step = next(step for step in card.trace if step.id == "manifest")
    assert "sales_lookup" in semantic_step.summary
    assert semantic_step.output == audit


def test_answer_card_links_metrics_and_charts_to_evidence():
    card = AnswerCard.from_state(
        {
            "answer": "按区域分析完成",
            "question": "按区域查询销售额",
            "semantic_frame": {"domain": "sales", "measure": "sales.net_revenue"},
            "evidence": {"query": {"measures": ["sales.net_revenue"]}},
            "cube_queries": [{"name": "q_breakdown", "query": {"measures": ["sales.net_revenue"], "dimensions": ["sales.region"]}}],
            "evidence_pack": {
                "semantic_context": {
                    "measure": "sales.net_revenue",
                    "definition": "支付金额扣除退款金额",
                },
                "key_values": {"sales.net_revenue": 576508.0},
                "result_sets": [
                    {
                        "query_id": "q_breakdown",
                        "purpose": "区域拆分",
                        "rows": [
                            {"sales.region": "华东", "sales.net_revenue": "10"},
                            {"sales.region": "华南", "sales.net_revenue": "8"},
                        ],
                    }
                ],
            },
        }
    )

    assert card.metrics == []
    assert card.visualizations[0].source_refs == ["cube:q_breakdown"]
    assert card.evidence[0].rows[0]["sales.region"] == "华东"
    assert card.evidence[0].query == {"measures": ["sales.net_revenue"], "dimensions": ["sales.region"]}
    assert card.evidence[0].semantic_context["definition"] == "支付金额扣除退款金额"
    assert [step.id for step in card.trace] == ["semantic", "query", "result", "answer"]
    assert card.trace[1].output[0]["name"] == "q_breakdown"
    assert card.trace[1].summary.startswith("生成 1 个 Cube 查询")
    assert card.tables[0].row_source_refs == [
        "cube:q_breakdown:row:0",
        "cube:q_breakdown:row:1",
    ]
    assert card.evidence[1].id == "cube:q_breakdown:row:0"


def test_answer_card_for_direct_answer_has_no_data_artifacts():
    card = AnswerCard.from_state({"answer": "你好", "question": "你好"})

    assert card.text == "你好"
    assert card.metrics == []
    assert card.visualizations == []
    assert card.evidence == []
    assert [step.id for step in card.trace] == ["answer"]
    assert card.trace[0].summary == "根据对话上下文生成回答"


def test_answer_card_exposes_structured_rows_for_table_rendering():
    card = AnswerCard.from_state(
        {
            "answer": "结果如下",
            "evidence_pack": {
                "result_sets": [
                    {
                        "query_id": "main",
                        "purpose": "区域销售额",
                        "rows": [{"sales.region": "华东", "sales.net_revenue": "10"}],
                    }
                ],
            },
            "cube_queries": [{"name": "main", "query": {"measures": ["sales.net_revenue"]}}],
        }
    )

    assert card.visualizations == []
    assert card.tables[0].data[0]["sales.region"] == "华东"


def test_answer_card_renders_structured_claim_without_model_authored_text():
    card = AnswerCard.from_state(
        {
            "hybrid_evidence": {
                "cube_evidence": {
                    "result_sets": [{"query_id": "sales", "rows": []}],
                },
                "claims": [
                    {
                        "id": "fact-1",
                        "type": "fact",
                        "fact_kind": "cube_observation",
                        "evidence_refs": ["cube:sales"],
                    }
                ],
            }
        }
    )

    assert card.claims[0].display_text == (
        "事实：查询 sales 未返回可陈述的数据；当前证据不足，不能给出数值结论。"
    )
    assert "text" not in card.claims[0].model_dump()
    assert "causal" not in card.claims[0].model_dump()


def test_answer_card_namespaces_sources_per_run():
    card = AnswerCard.from_state(
        {
            "answer": "结果如下",
            "evidence_pack": {
                "result_sets": [
                    {
                        "query_id": "main",
                        "purpose": "区域销售额",
                        "rows": [{"sales.region": "华南", "sales.net_revenue": "10"}],
                    }
                ]
            },
        },
        source_namespace="run-42",
    )

    assert card.evidence[0].id == "run-42:cube:main"
    assert card.evidence[0].canonical_id == "cube:main"
    assert card.tables[0].source_refs == ["run-42:cube:main"]
    assert card.tables[0].row_source_refs == ["run-42:cube:main:row:0"]


def test_answer_card_disambiguates_current_and_previous_query_sources():
    card = AnswerCard.from_state(
        {
            "hybrid_evidence": {
                "cube_evidence": {
                    "intent": "period_comparison",
                    "query_summary": {
                        "query": [
                            {
                                "name": "current",
                                "role": "baseline",
                                "period": "current",
                                "measure": "sales.net_revenue",
                                "query": {
                                    "measures": ["sales.net_revenue"],
                                    "dimensions": [],
                                    "filters": [],
                                    "timeDimensions": [
                                        {"dimension": "sales.order_date", "dateRange": ["2026-07-01", "2026-07-31"]}
                                    ],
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
                                    "filters": [],
                                    "timeDimensions": [
                                        {"dimension": "sales.order_date", "dateRange": ["2026-06-01", "2026-06-30"]}
                                    ],
                                },
                            },
                        ]
                    },
                    "result_sets": [
                        {"query_id": "current", "purpose": "baseline", "rows": [{"sales.net_revenue": "80"}]},
                        {"query_id": "previous", "purpose": "baseline", "rows": [{"sales.net_revenue": "100"}]},
                    ],
                },
                "claims": [
                    {
                        "id": "comparison",
                        "type": "fact",
                        "fact_kind": "cube_observation",
                        "evidence_refs": ["cube:current:row:0", "cube:previous:row:0"],
                    }
                ],
            }
        }
    )

    sources = {item.canonical_id: item for item in card.evidence}
    assert sources["cube:current"].purpose == (
        "baseline · 本期 2026-07-01 至 2026-07-31 · 查询 current"
    )
    assert sources["cube:previous"].purpose == (
        "baseline · 上期 2026-06-01 至 2026-06-30 · 查询 previous"
    )
    assert "同口径比较减少 20（-20.00%）" in card.claims[0].display_text


def test_ontology_only_answer_has_clickable_structured_sources():
    card = AnswerCard.from_state(
        {
            "answer": "夏季促销覆盖华南和服饰品类。",
            "ontology_evidence": {
                "objects": [
                    {
                        "object_type": "campaign",
                        "object_id": "campaign:summer",
                        "name": "夏季促销",
                        "valid_from": "2026-07-01",
                        "valid_to": "2026-07-31",
                    }
                ],
                "links": [
                    {
                        "link_id": "link:summer-south",
                        "link_type": "campaign_active_in_region",
                        "source_object_id": "campaign:summer",
                        "target_object_id": "region:cn-south",
                        "valid_from": "2026-07-01",
                        "valid_to": "2026-07-31",
                    }
                ],
                "events": [
                    {
                        "event_type": "campaign_ended_early",
                        "event_id": "event:summer-ended",
                        "campaign_id": "campaign:summer",
                        "occurred_at": "2026-07-20T12:00:00Z",
                        "planned_end_on": "2026-07-31",
                        "actual_end_on": "2026-07-20",
                        "valid_from": "2026-07-01",
                        "valid_to": "2026-07-31",
                    }
                ],
                "dimension_bindings": [
                    {
                        "binding_id": "binding:region-south",
                        "object_id": "region:cn-south",
                        "object_type": "region",
                        "cube_member_id": "sales.region",
                        "cube_filter_value": "华南",
                        "valid_from": "2020-01-01",
                        "valid_to": None,
                    }
                ],
            },
        },
        source_namespace="run-7",
    )

    assert {item.kind for item in card.evidence} == {
        "ontology_object",
        "ontology_link",
        "ontology_event",
        "dimension_binding",
    }
    assert all(item.id.startswith("run-7:ontology:") for item in card.evidence)


def test_ontology_metric_reference_is_a_structured_source_when_present():
    card = AnswerCard.from_state(
        {
            "ontology_evidence": {
                "metric_reference": {
                    "metric_id": "metric:net-revenue",
                    "cube_member_id": "sales.net_revenue",
                    "display_name": "销售额",
                    "owner": "sales-analytics",
                    "certification_status": "certified",
                    "valid_from": "2020-01-01",
                    "valid_to": None,
                }
            }
        },
        source_namespace="run-7",
    )

    assert len(card.evidence) == 1
    assert card.evidence[0].kind == "metric_reference"
    assert card.evidence[0].canonical_id == "ontology:metric:metric%3Anet-revenue"
    assert card.evidence[0].id == "run-7:ontology:metric:metric%3Anet-revenue"


def test_mixed_ontology_shapes_merge_and_keep_hybrid_claim_sources_resolvable():
    card = AnswerCard.from_state(
        {
            "ontology_evidence": {
                "objects": [
                    {
                        "object_type": "campaign",
                        "object_id": "campaign:summer",
                        "name": "夏季促销",
                        "valid_from": "2026-07-01",
                        "valid_to": "2026-07-31",
                    }
                ],
                "events": [
                    {
                        "event_type": "campaign_ended_early",
                        "event_id": "event:ended",
                        "campaign_id": "campaign:summer",
                        "occurred_at": "2026-07-20T12:00:00Z",
                        "planned_end_on": "2026-07-31",
                        "actual_end_on": "2026-07-20",
                        "valid_from": "2026-07-01",
                        "valid_to": "2026-07-31",
                    }
                ],
            },
            "hybrid_evidence": {
                "cube_evidence": {"result_sets": []},
                "ontology_objects": [
                    {
                        "object_type": "campaign",
                        "object_id": "campaign:summer",
                        "name": "夏季促销",
                        "valid_from": "2026-07-01",
                        "valid_to": "2026-07-31",
                    },
                    {
                        "object_type": "region",
                        "object_id": "region:cn-south",
                        "name": "华南",
                        "valid_from": "2020-01-01",
                        "valid_to": None,
                    },
                ],
                "ontology_events": [
                    {
                        "event_type": "campaign_ended_early",
                        "event_id": "event:ended",
                        "campaign_id": "campaign:summer",
                        "occurred_at": "2026-07-20T12:00:00Z",
                        "planned_end_on": "2026-07-31",
                        "actual_end_on": "2026-07-20",
                        "valid_from": "2026-07-01",
                        "valid_to": "2026-07-31",
                    }
                ],
                "claims": [
                    {
                        "id": "fact-1",
                        "type": "fact",
                        "fact_kind": "ontology_observation",
                        "evidence_refs": [
                            "ontology:object:region%3Acn-south",
                            "ontology:event:event%3Aended",
                        ],
                    }
                ],
            },
        },
        source_namespace="run-mixed",
    )

    source_ids = [item.id for item in card.evidence]
    assert source_ids.count("run-mixed:ontology:object:campaign%3Asummer") == 1
    assert "run-mixed:ontology:object:region%3Acn-south" in source_ids
    assert "run-mixed:ontology:event:event%3Aended" in source_ids
    assert card.claims[0].source_refs == [
        "run-mixed:ontology:object:region%3Acn-south",
        "run-mixed:ontology:event:event%3Aended",
    ]


def test_unrequested_plural_metric_payload_is_not_materialized():
    card = AnswerCard.from_state(
        {
            "ontology_evidence": {
                "metric_references": [
                    {
                        "metric_id": "metric:net-revenue",
                        "cube_member_id": "sales.net_revenue",
                        "display_name": "销售额",
                        "owner": "sales-analytics",
                        "certification_status": "certified",
                        "valid_from": "2020-01-01",
                        "valid_to": None,
                    }
                ]
            }
        }
    )

    assert card.evidence == []


def test_cube_query_public_id_cannot_collide_with_ontology_source():
    card = AnswerCard.from_state(
        {
            "hybrid_evidence": {
                "cube_evidence": {
                    "result_sets": [{"query_id": "ontology:event:x", "rows": [{"value": 1}]}]
                },
                "ontology_events": [{"event_id": "x", "event_type": "campaign_ended_early"}],
            }
        }
    )

    ids = {item.id for item in card.evidence}
    assert "cube:ontology%3Aevent%3Ax" in ids
    assert "ontology:event:x" in ids
    assert len(ids) == len(card.evidence)


def test_answer_card_exposes_hybrid_claims_and_clickable_ontology_sources():
    card = AnswerCard.from_state(
        {
            "answer": "销售变化与活动提前结束在时间和区域上重合。",
            "hybrid_evidence": {
                "cube_evidence": {
                    "intent": "breakdown",
                    "result_sets": [
                        {
                            "query_id": "sales/july",
                            "purpose": "华南 7 月销售额",
                            "rows": [{"sales.region": "华南", "sales.net_revenue": "151528.00"}],
                        }
                    ],
                },
                "ontology_objects": [
                    {
                        "object_type": "campaign",
                        "object_id": "summer:sale",
                        "name": "夏季促销",
                        "valid_from": "2026-07-01",
                        "valid_to": "2026-07-31",
                    }
                ],
                "ontology_links": [],
                "ontology_events": [
                    {
                        "event_type": "campaign_ended_early",
                        "event_id": "ended/early",
                        "campaign_id": "summer:sale",
                        "occurred_at": "2026-07-20T12:00:00Z",
                        "planned_end_on": "2026-07-30",
                        "actual_end_on": "2026-07-20",
                        "valid_from": "2026-07-20",
                        "valid_to": "2026-07-20",
                    }
                ],
                "dimension_bindings": [],
                "claims": [
                    {
                        "id": "association-1",
                        "type": "association",
                        "relationship_kind": "temporal_dimension_association",
                        "evidence_refs": [
                            "cube:sales%2Fjuly:row:0",
                            "ontology:event:ended%2Fearly",
                        ],
                        "depends_on_claim_ids": [],
                        "requires_confirmation": False,
                    }
                ],
            },
        },
        source_namespace="run-42",
    )

    assert {item.kind for item in card.evidence} >= {
        "cube_row",
        "ontology_object",
        "ontology_event",
    }
    claim = card.claims[0]
    assert claim.type == "association"
    assert claim.display_text == (
        "关联：引用的查询未提供可核对期间，活动“夏季促销”的提前结束日为 "
        "2026-07-20，未验证时间关联；不证明因果。"
    )
    assert claim.source_refs == [
        "run-42:cube:sales%2Fjuly:row:0",
        "run-42:ontology:event:ended%2Fearly",
    ]
    assert all(source in {item.id for item in card.evidence} for source in claim.source_refs)


def test_answer_card_materializes_key_and_calculation_claim_sources():
    card = AnswerCard.from_state(
        {
            "answer": "销售额下降 12%。",
            "hybrid_evidence": {
                "cube_evidence": {
                    "intent": "period_comparison",
                    "query_summary": {"query": {"measures": ["sales.net_revenue"]}},
                    "key_values": {"sales.net_revenue": "151528.00"},
                    "calculations": {"change:percent": -12.0},
                    "result_sets": [],
                },
                "ontology_objects": [],
                "ontology_links": [],
                "ontology_events": [],
                "dimension_bindings": [],
                "claims": [
                    {
                        "id": "fact-value",
                        "type": "fact",
                        "fact_kind": "cube_observation",
                        "evidence_refs": ["cube:key:sales.net_revenue"],
                    },
                    {
                        "id": "fact-change",
                        "type": "fact",
                        "fact_kind": "cube_observation",
                        "evidence_refs": ["cube:calculation:change%3Apercent"],
                    },
                ],
            },
        },
        source_namespace="run-42",
    )

    evidence = {item.canonical_id: item for item in card.evidence}
    assert evidence["cube:key:sales.net_revenue"].kind == "cube_key"
    assert evidence["cube:key:sales.net_revenue"].rows == [
        {"name": "sales.net_revenue", "value": "151528.00"}
    ]
    assert evidence["cube:calculation:change%3Apercent"].kind == "cube_calculation"
    assert evidence["cube:calculation:change%3Apercent"].rows == [
        {"name": "change:percent", "value": -12.0}
    ]
    assert card.metrics[0].source_ref == "run-42:cube:key:sales.net_revenue"
    assert card.claims[0].source_refs == ["run-42:cube:key:sales.net_revenue"]
    assert card.claims[1].source_refs == ["run-42:cube:calculation:change%3Apercent"]


def test_answer_card_rejects_claim_source_without_public_evidence():
    with pytest.raises(ValueError, match="claim evidence source is not present"):
        AnswerCard.from_state(
            {
                "hybrid_evidence": {
                    "cube_evidence": {"intent": "breakdown", "result_sets": []},
                    "ontology_objects": [],
                    "ontology_links": [],
                    "ontology_events": [],
                    "dimension_bindings": [],
                    "claims": [
                        {
                            "id": "fact-missing",
                            "type": "fact",
                            "fact_kind": "cube_observation",
                            "evidence_refs": ["cube:missing"],
                        }
                    ],
                }
            }
        )


def test_answer_card_resolves_transitive_claim_sources_in_stable_order():
    card = AnswerCard.from_state(
        {
            "hybrid_evidence": {
                "cube_evidence": {
                    "result_sets": [
                        {
                            "query_id": "sales",
                            "rows": [{"sales.region": "华南", "sales.net_revenue": "10"}],
                        }
                    ],
                },
                "ontology_events": [
                    {
                        "event_id": "ended",
                        "event_type": "campaign_ended_early",
                    }
                ],
                "claims": [
                    {
                        "id": "fact-1",
                        "type": "fact",
                        "fact_kind": "cube_observation",
                        "evidence_refs": ["cube:sales"],
                    },
                    {
                        "id": "association-1",
                        "type": "association",
                        "relationship_kind": "temporal_dimension_association",
                        "evidence_refs": [
                            "cube:sales:row:0",
                            "ontology:event:ended",
                        ],
                    },
                    {
                        "id": "hypothesis-1",
                        "type": "hypothesis",
                        "statement": "活动提前结束可能影响了销售。",
                        "evidence_refs": ["ontology:event:ended"],
                        "depends_on_claim_ids": ["association-1", "fact-1"],
                        "requires_confirmation": True,
                    },
                    {
                        "id": "recommendation-1",
                        "type": "recommendation",
                        "statement": "复核活动提前结束情况。",
                        "depends_on_claim_ids": ["hypothesis-1"],
                    },
                ],
            }
        },
        source_namespace="run-42",
    )

    assert card.claims[0].source_refs == ["run-42:cube:sales"]
    assert card.claims[1].source_refs == [
        "run-42:cube:sales:row:0",
        "run-42:ontology:event:ended",
    ]
    assert card.claims[2].source_refs == [
        "run-42:ontology:event:ended",
        "run-42:cube:sales:row:0",
        "run-42:cube:sales",
    ]
    assert card.claims[3].source_refs == [
        "run-42:ontology:event:ended",
        "run-42:cube:sales:row:0",
        "run-42:cube:sales",
    ]
    evidence_ids = {item.id for item in card.evidence}
    assert all(
        source_ref in evidence_ids for claim in card.claims for source_ref in claim.source_refs
    )


def test_answer_card_safely_resolves_missing_and_circular_claim_dependencies():
    card = AnswerCard.from_state(
        {
            "hybrid_evidence": {
                "cube_evidence": {
                    "result_sets": [{"query_id": "sales", "rows": []}],
                },
                "ontology_events": [
                    {
                        "event_id": "ended",
                        "event_type": "campaign_ended_early",
                    }
                ],
                "claims": [
                    {
                        "id": "cycle-a",
                        "type": "recommendation",
                        "statement": "循环中的建议 A。",
                        "evidence_refs": ["cube:sales"],
                        "depends_on_claim_ids": ["cycle-b"],
                    },
                    {
                        "id": "cycle-b",
                        "type": "recommendation",
                        "statement": "循环中的建议 B。",
                        "evidence_refs": ["ontology:event:ended"],
                        "depends_on_claim_ids": ["cycle-a"],
                    },
                    {
                        "id": "recommendation-1",
                        "type": "recommendation",
                        "statement": "依赖缺失 Claim 和循环 Claim 的建议。",
                        "depends_on_claim_ids": ["missing", "cycle-a"],
                    },
                ],
            }
        },
        source_namespace="run-42",
    )

    assert card.claims[0].source_refs == [
        "run-42:cube:sales",
        "run-42:ontology:event:ended",
    ]
    assert card.claims[1].source_refs == [
        "run-42:ontology:event:ended",
        "run-42:cube:sales",
    ]
    assert card.claims[2].source_refs == [
        "run-42:cube:sales",
        "run-42:ontology:event:ended",
    ]
