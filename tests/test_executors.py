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


def test_driver_executor_uses_recipe_primary_measure():
    result = ExecutorRegistry.default().execute("driver_decomposition", {
        "cube_results": {
            "current": {"data": [{"inventory.stock_available": "120"}]},
            "previous": {"data": [{"inventory.stock_available": "100"}]},
            "region_current": {"data": [{"inventory.region": "华东", "inventory.stock_available": "120"}]},
            "region_previous": {"data": [{"inventory.region": "华东", "inventory.stock_available": "100"}]},
        },
        "cube_queries": [{"name": "current"}, {"name": "previous"}],
        "query_specs": [
            {"name": "current", "role": "baseline", "period": "current", "measure": "inventory.stock_available"},
            {"name": "previous", "role": "baseline", "period": "previous", "measure": "inventory.stock_available"},
        ],
        "skill_definition": {"rules": [{"primary_measure": "inventory.stock_available"}]},
    })
    assert result["evidence"]["data"]["measure"] == "inventory.stock_available"
    assert result["evidence"]["data"]["change_percent"] == 20.0
