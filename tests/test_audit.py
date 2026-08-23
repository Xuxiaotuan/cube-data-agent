import sqlite3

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
        skill="general_chat", capabilities_used=[], model_version=None,
        latency_ms=5, result_row_count=None,
    )
    with sqlite3.connect(path) as conn:
        row = conn.execute(
            "select query_count, capabilities_used_json from query_audit where run_id = ?",
            ("run-chat",),
        ).fetchone()
    assert row == (0, "[]")
