from app.presentation import AnswerCard


def test_answer_card_links_metrics_and_charts_to_evidence():
    card = AnswerCard.from_state({
        "answer": "按区域分析完成",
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

    assert card.metrics[0].source_ref == "q_breakdown"
    assert card.visualizations[0].source_refs == ["q_breakdown"]
    assert card.evidence[0].rows[0]["region"] == "华东"
    assert card.evidence[0].query == {"dimensions": ["sales.region"]}


def test_answer_card_for_general_chat_has_no_data_artifacts():
    card = AnswerCard.from_state({"answer": "你好"})

    assert card.text == "你好"
    assert card.metrics == []
    assert card.visualizations == []
    assert card.evidence == []
