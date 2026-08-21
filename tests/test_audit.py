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
