import json
import os
from pathlib import Path

import pytest

from app.agent.agentscope_runtime import AgentScopeRuntime
from app.agent.session_store import SessionStore
from app.config import Settings
from app.llm import build_chat_model

CASES = json.loads(
    Path(__file__).with_name("agent_routing_cases.yaml").read_text(encoding="utf-8")
)


class RoutingEvalCubeCapability:
    async def invoke(self, state, principal, *, emit_text=None):
        return {
            "answer": "查询完成。",
            "selected_skill": "routing_eval",
            "cube_query": {"measures": ["sales.net_revenue"]},
            "cube_queries": [
                {"name": "main", "query": {"measures": ["sales.net_revenue"]}}
            ],
            "evidence": {"row_count": 1, "data": [{"sales.net_revenue": "100"}]},
            "evidence_pack": {
                "intent": "metric_lookup",
                "row_count": 1,
                "result_sets": [{
                    "query_id": "main",
                    "purpose": "routing_eval",
                    "rows": [{"sales.net_revenue": "100"}],
                    "row_count": 1,
                }],
            },
            "semantic_context": {"view": "sales"},
        }


@pytest.mark.live_llm
@pytest.mark.skipif(
    os.getenv("RUN_LIVE_LLM_EVALS") != "1",
    reason="set RUN_LIVE_LLM_EVALS=1 to run the real AgentScope routing evaluation",
)
@pytest.mark.asyncio
@pytest.mark.parametrize("case", CASES, ids=[item["question"] for item in CASES])
async def test_real_agentscope_tool_routing(case, tmp_path):
    settings = Settings()
    if not settings.deepseek_api_key:
        pytest.fail("DEEPSEEK_API_KEY is required for live routing evaluation")
    model = build_chat_model(settings)
    runtime = AgentScopeRuntime(
        model=model,
        cube_capability=RoutingEvalCubeCapability(),
        session_store=SessionStore(tmp_path / "sessions.sqlite"),
    )

    try:
        for setup_question in case.get("setup", []):
            setup_events = [
                event
                async for event in runtime.run_turn(
                    setup_question,
                    "routing-eval",
                    {"role": "admin", "region": None},
                )
            ]
            assert setup_events[-1].kind == "completed"
        events = [
            event
            async for event in runtime.run_turn(
                case["question"],
                "routing-eval",
                {"role": "admin", "region": None},
            )
        ]
    finally:
        await model.aclose()

    assert events[-1].kind == "completed"
    assert events[-1].payload["capabilities_used"] == (
        [case["expected_capability"]] if case["expected_capability"] else []
    )
