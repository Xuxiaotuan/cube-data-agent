import sqlite3
import json

from app.audit import AuditStore


def test_audit_store_hashes_query_and_writes_run(tmp_path):
    path = tmp_path / "audit.sqlite"
    store = AuditStore(path)
    store.record(
        run_id="run-1", thread_id="thread-1", query={"measures": ["sales.net_revenue"]},
        skill="sales_analytics", model_version="v1", latency_ms=10, result_row_count=1,
    )
    with sqlite3.connect(path) as conn:
        row = conn.execute("select run_id, query_hash, query_count from query_audit").fetchone()
    assert row[0] == "run-1"
    assert len(row[1]) == 64
    assert row[2] == 1


def test_audit_store_records_query_bundle_result_hash_and_event(tmp_path):
    path = tmp_path / "audit.sqlite"
    store = AuditStore(path)
    store.record(
        run_id="run-bundle", thread_id="thread-1",
        query={"measures": ["sales.net_revenue"]},
        queries=[{"name": "current"}, {"name": "previous"}],
        result={"data": [{"value": "10"}]},
        evidence_refs=["current", "previous"],
        skill="root_cause_analysis", model_version="v1", latency_ms=10,
        result_row_count=1,
    )
    with sqlite3.connect(path) as conn:
        row = conn.execute(
            "select query_count, result_hash, evidence_refs_json from query_audit where run_id = ?",
            ("run-bundle",),
        ).fetchone()
        event = conn.execute(
            "select event_type, payload_hash from run_event where run_id = ?",
            ("run-bundle",),
        ).fetchone()
    assert row[0] == 2
    assert len(row[1]) == 64
    assert "current" in row[2]
    assert event[0] == "run_completed"
    assert len(event[1]) == 64


def test_audit_store_does_not_count_non_cube_run_as_query(tmp_path):
    path = tmp_path / "audit.sqlite"
    store = AuditStore(path)
    store.record(
        run_id="run-chat", thread_id="thread-1", query={}, queries=[],
        skill=None, capabilities_used=[], model_version=None,
        latency_ms=5, result_row_count=None,
    )
    with sqlite3.connect(path) as conn:
        row = conn.execute(
            "select query_count, capabilities_used_json from query_audit where run_id = ?",
            ("run-chat",),
        ).fetchone()
    assert row == (0, "[]")


def test_audit_store_records_principal_and_hybrid_reference_ids(tmp_path):
    path = tmp_path / "audit.sqlite"
    store = AuditStore(path)

    store.record(
        run_id="run-hybrid",
        thread_id="thread-1",
        query={"measures": ["sales.net_revenue"]},
        skill="sales_analytics",
        model_version="v1",
        latency_ms=12,
        result_row_count=1,
        principal_subject="user-42",
        principal_tenant="tenant-a",
        ontology_evidence_refs=["ontology:event:event-1"],
        claim_ids=["claim:association:1", "claim:recommendation:1"],
        action_ids=["action:review-1"],
    )

    with sqlite3.connect(path) as conn:
        row = conn.execute(
            """
            SELECT principal_subject, principal_tenant,
                   ontology_evidence_refs_json, claim_ids_json, action_ids_json
            FROM query_audit WHERE run_id = ?
            """,
            ("run-hybrid",),
        ).fetchone()

    assert row[:2] == ("user-42", "tenant-a")
    assert json.loads(row[2]) == ["ontology:event:event-1"]
    assert json.loads(row[3]) == ["claim:association:1", "claim:recommendation:1"]
    assert json.loads(row[4]) == ["action:review-1"]


def test_audit_store_records_semantic_manifest_identity(tmp_path):
    path = tmp_path / "audit.sqlite"
    store = AuditStore(path)
    semantic_audit = {
        "manifest_id": "sales-ontology-manifest",
        "manifest_version": 1,
        "manifest_hash": "a" * 64,
        "capability_id": "sales_lookup",
    }

    store.record(
        run_id="run-semantic",
        thread_id="thread-1",
        query={"measures": ["sales.net_revenue"]},
        skill="sales_analytics",
        model_version="v1",
        latency_ms=5,
        result_row_count=1,
        semantic_audit=semantic_audit,
    )

    with sqlite3.connect(path) as conn:
        value = conn.execute(
            "SELECT semantic_audit_json FROM query_audit WHERE run_id = ?",
            ("run-semantic",),
        ).fetchone()[0]
    assert json.loads(value) == semantic_audit


def test_audit_store_appends_redacted_action_state_transition(tmp_path):
    path = tmp_path / "audit.sqlite"
    store = AuditStore(path)

    store.record_action_transition(
        transition_id="transition-1",
        run_id="action-run-1",
        action_id="action-1",
        action_type="campaign_review",
        from_status="awaiting_confirmation",
        to_status="executing",
        principal_subject="user-42",
        principal_tenant="tenant-1",
        version=2,
    )
    store.record_action_transition(
        transition_id="transition-1",
        run_id="action-run-retry",
        action_id="action-1",
        action_type="campaign_review",
        from_status="awaiting_confirmation",
        to_status="executing",
        principal_subject="user-42",
        principal_tenant="tenant-1",
        version=2,
    )

    with sqlite3.connect(path) as conn:
        events = conn.execute(
            """
            SELECT event_type, payload_json, previous_hash
            FROM run_event WHERE event_type = 'action_state_changed'
            """,
        ).fetchall()

    assert len(events) == 1
    event_type, payload_json, previous_hash = events[0]
    payload = json.loads(payload_json)
    assert event_type == "action_state_changed"
    assert payload == {
        "action_id": "action-1",
        "action_type": "campaign_review",
        "from_status": "awaiting_confirmation",
        "principal_subject": "user-42",
        "principal_tenant": "tenant-1",
        "to_status": "executing",
        "version": 2,
    }
    assert previous_hash is None
