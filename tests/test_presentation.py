from app.presentation import AnswerCard


def test_answer_card_links_metrics_and_charts_to_evidence():
    card = AnswerCard.from_state({
        "answer": "按区域分析完成",
        "question": "按区域查询销售额",
        "semantic_frame": {"domain": "sales", "measure": "sales.net_revenue"},
        "evidence": {"query": {"measures": ["sales.net_revenue"]}},
        "cube_queries": [{"name": "q_breakdown", "query": {"dimensions": ["sales.region"]}}],
        "evidence_pack": {
            "key_values": {"sales.net_revenue": 576508.0},
            "result_sets": [{
                "query_id": "q_breakdown",
                "purpose": "区域拆分",
                "rows": [
                    {"region": "华东", "value": "10"},
                    {"region": "华南", "value": "8"},
                ],
            }],
        },
    })

    assert card.metrics == []
    assert card.visualizations[0].source_refs == ["q_breakdown"]
    assert card.evidence[0].rows[0]["region"] == "华东"
    assert card.evidence[0].query == {"dimensions": ["sales.region"]}
    assert [step.id for step in card.trace] == ["semantic", "query", "result", "answer"]
    assert card.trace[1].output[0]["name"] == "q_breakdown"
    assert card.trace[1].summary.startswith("生成 1 个 Cube 查询")
    assert card.tables[0].row_source_refs == ["q_breakdown:row:0", "q_breakdown:row:1"]
    assert card.evidence[1].id == "q_breakdown:row:0"


def test_answer_card_for_general_chat_has_no_data_artifacts():
    card = AnswerCard.from_state({"answer": "你好", "question": "你好", "route_type": "skill", "team_skill": "general_chat"})

    assert card.text == "你好"
    assert card.metrics == []
    assert card.visualizations == []
    assert card.evidence == []
    assert [step.id for step in card.trace] == ["route", "answer"]
    assert card.trace[1].summary == "根据通用对话上下文生成回答"


def test_answer_card_clears_stale_cube_artifacts_for_general_chat():
    card = AnswerCard.from_state({
        "answer": "这是普通回答",
        "question": "帮我写一封邮件",
        "route_type": "skill",
        "team_skill": "general_chat",
        "evidence": {"query": {"measures": ["sales.net_revenue"]}},
        "cube_queries": [{"name": "old_query", "query": {"measures": ["sales.net_revenue"]}}],
        "evidence_pack": {"result_sets": [{"query_id": "old_query", "rows": [{"value": "10"}]}]},
        "analysis_plan": {"intent": "breakdown", "metric_concept": "sales.net_revenue"},
    })

    assert card.text == "这是普通回答"
    assert card.visualizations == []
    assert card.tables == []
    assert card.evidence == []
    assert [step.id for step in card.trace] == ["route", "answer"]


def test_answer_card_exposes_structured_rows_for_table_rendering():
    card = AnswerCard.from_state({
        "answer": "结果如下",
        "evidence_pack": {
            "result_sets": [{
                "query_id": "main",
                "purpose": "区域销售额",
                "rows": [{"sales.region": "华东", "sales.net_revenue": "10"}],
            }],
        },
        "cube_queries": [{"name": "main", "query": {"measures": ["sales.net_revenue"]}}],
    })

    assert card.visualizations == []
    assert card.tables[0].data[0]["sales.region"] == "华东"
