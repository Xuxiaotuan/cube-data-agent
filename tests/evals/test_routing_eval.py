import json
from pathlib import Path

from app.agent.turn_operations import classify_turn_operation


CASES = json.loads(Path(__file__).with_name("langgraph_cases.yaml").read_text())


def test_turn_operation_eval_cases():
    for case in CASES:
        operation = classify_turn_operation(case["question"], {
            "view": "sales",
            "member_values": {"sales.region": ["华东"]},
            "dimension_aliases": {"channel": ["渠道"]},
        })
        if "expected_operation" in case:
            assert operation.kind == case["expected_operation"], case
        if "expected_intent" in case:
            assert operation.intent == case["expected_intent"], case
