import hashlib
import json
from pathlib import Path


REPOSITORY_ROOT = Path(__file__).resolve().parents[1]
MANIFEST_PATH = REPOSITORY_ROOT / "app/ontology/default_semantic_manifest.json"
QUESTION_DATASET_PATH = REPOSITORY_ROOT / "tests/evals/semantic_manifest_questions.json"


def _load_json(path: Path) -> dict:
    return json.loads(path.read_text(encoding="utf-8"))


def _canonical_content_hash(manifest: dict) -> str:
    payload = {key: value for key, value in manifest.items() if key != "content_hash"}
    encoded = json.dumps(payload, ensure_ascii=False, sort_keys=True, separators=(",", ":"))
    return hashlib.sha256(encoded.encode()).hexdigest()


def _cube_semantic_ids(manifest: dict) -> set[str]:
    cube = manifest["cube_semantics"]
    return {
        item["semantic_id"]
        for section in ("measures", "dimensions")
        for item in cube[section]
    }


def test_default_manifest_is_a_complete_definition_only_v1() -> None:
    manifest = _load_json(MANIFEST_PATH)

    assert tuple(manifest) == (
        "manifest_id", "version", "status", "name", "owner", "content_hash",
        "capabilities", "object_types", "relation_types", "event_types", "action_types",
        "cube_semantics", "bindings", "rules", "examples",
    )
    assert manifest["manifest_id"] == "sales-ontology-manifest"
    assert manifest["version"] == 1
    assert manifest["status"] == "published"
    assert manifest["content_hash"] == _canonical_content_hash(manifest)

    assert {item["capability_id"] for item in manifest["capabilities"]} == {
        "sales_lookup", "driver_analysis", "campaign_impact_analysis", "campaign_review",
    }
    assert {item["object_type_id"] for item in manifest["object_types"]} == {
        "region", "product_category", "campaign", "sales_channel", "customer_segment",
    }
    assert len(manifest["relation_types"]) >= 8
    assert len(manifest["event_types"]) == 4
    assert {item["action_type_id"] for item in manifest["action_types"]} == {
        "campaign_review_proposal", "campaign_review_confirmation",
    }
    assert all("实例" in item["description"] for item in manifest["object_types"])


def test_default_manifest_matches_the_current_sales_cube_contract_and_rules() -> None:
    manifest = _load_json(MANIFEST_PATH)
    cube = manifest["cube_semantics"]

    assert cube["view"] == "sales"
    assert {item["cube_member_id"] for item in cube["measures"]} == {
        "sales.net_revenue", "sales.order_count", "sales.average_order_value",
    }
    assert all(item["data_type"] == "number" for item in cube["measures"])
    assert {item.get("aggregation") for item in cube["measures"]} == {
        "sum", "count_distinct", None,
    }
    assert {item["cube_member_id"] for item in cube["dimensions"]} == {
        "sales.order_date", "sales.region", "sales.channel", "sales.product_category", "sales.product_name",
    }
    assert all(item["data_type"] for item in cube["dimensions"])
    assert cube["constraints"] == {
        "required_time_range": True,
        "default_measure": "sales.net_revenue",
        "default_time_dimension": "sales.order_date",
        "allowed_granularities": ["day", "week", "month", "quarter", "year"],
        "preferred_dimensions": ["sales.region", "sales.channel", "sales.product_category"],
        "forbidden_dimensions": ["sales.product_name"],
        "max_measures": 5,
        "max_dimensions": 3,
        "max_rows": 500,
        "timezone": "Asia/Shanghai",
        "supported_intents": ["metric_lookup", "trend", "breakdown", "period_comparison", "root_cause"],
    }
    assert {item["cube_semantic_id"] for item in manifest["bindings"]} == {
        "sales_region", "product_category",
    }

    rule_ids = {item["rule_id"] for item in manifest["rules"]}
    assert rule_ids == {"fact", "association", "hypothesis", "recommendation"}
    association = next(item for item in manifest["rules"] if item["rule_id"] == "association")
    assert "Cube" in association["description"] and "Ontology" in association["description"]

    object_type_ids = {item["object_type_id"] for item in manifest["object_types"]}
    capability_ids = {item["capability_id"] for item in manifest["capabilities"]}
    assert all(
        set(item["object_type_ids"]).issubset(object_type_ids)
        and set(item["cube_semantic_ids"]).issubset(_cube_semantic_ids(manifest))
        and set(item["rule_ids"]).issubset(rule_ids)
        for item in manifest["capabilities"]
    )
    assert len(manifest["examples"]) >= 2
    assert {item["capability_id"] for item in manifest["examples"]}.issubset(capability_ids)


def test_semantic_manifest_question_dataset_is_fixed_and_governed() -> None:
    dataset = _load_json(QUESTION_DATASET_PATH)
    questions = dataset["questions"]
    capability_ids = {item["capability_id"] for item in _load_json(MANIFEST_PATH)["capabilities"]}

    assert dataset["dataset_id"] == "semantic-manifest-v1-business-questions"
    assert len(questions) >= 20
    assert all(item["question"] and item["expected_capability_id"] in capability_ids for item in questions)
    assert all(set(item["required_evidence"]) == {"cube", "ontology", "action"} for item in questions)
    assert {item["expected_capability_id"] for item in questions} == capability_ids
