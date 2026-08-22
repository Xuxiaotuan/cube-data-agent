from app.analysis.executors import ExecutorRegistry


def test_executor_registry_dispatches_generic_query():
    result = ExecutorRegistry.default().execute("generic_query", {
        "analysis_plan": {"intent": "breakdown"},
        "cube_result": {"data": [{"sales.region": "华东", "sales.net_revenue": "100"}]},
        "cube_query": {"measures": ["sales.net_revenue"]},
    })
    assert result["evidence"]["row_count"] == 1
    assert result["result_sets"][0].query_id == "main"


def test_executor_registry_rejects_unknown_executor():
    try:
        ExecutorRegistry.default().execute("missing", {})
    except ValueError as exc:
        assert "unknown executor" in str(exc)
    else:  # pragma: no cover
        raise AssertionError("expected unknown executor error")
