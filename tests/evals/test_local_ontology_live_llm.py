from __future__ import annotations

import os

import httpx
import pytest

from app.agent.agentscope_runtime import AgentScopeRuntime
from app.agent.session_store import SessionStore
from app.agent.skills import SkillRegistry
from app.auth import Principal, create_cube_token
from app.config import Settings
from app.cube.capability import CubeCapability
from app.cube.client import CubeClient
from app.llm import build_chat_model
from app.ontology.runtime import build_local_ontology_action_services


pytestmark = [
    pytest.mark.live_llm,
    pytest.mark.asyncio,
    pytest.mark.skipif(
        os.getenv("RUN_LIVE_LLM_EVALS") != "1" or os.getenv("RUN_LOCAL_ONTOLOGY_EVALS") != "1",
        reason="set RUN_LIVE_LLM_EVALS=1 and RUN_LOCAL_ONTOLOGY_EVALS=1",
    ),
]


async def test_real_agentscope_deepseek_routes_hybrid_question_without_action(tmp_path) -> None:
    settings = Settings(action_store_path=str(tmp_path / "actions.sqlite"))
    if not settings.deepseek_api_key:
        pytest.fail("DEEPSEEK_API_KEY is required for the live hybrid routing check")

    model = build_chat_model(settings)
    services = await build_local_ontology_action_services(settings)
    cube_http = httpx.AsyncClient(timeout=settings.cube_timeout_seconds)
    cube = CubeCapability(
        settings=settings,
        client=CubeClient(settings, http_client=cube_http),
        llm=model,
        answerer=None,
        allowed_views=SkillRegistry.from_directory().allowed_views(),
    )
    runtime = AgentScopeRuntime(
        model=model,
        cube_capability=cube,
        ontology_capability=services.ontology_capability,
        action_service=services.action_service,
        session_store=SessionStore(tmp_path / "sessions.sqlite"),
    )
    live_principal = Principal(
        role="admin",
        region=None,
        subject="live-llm-user",
        tenant="tenant-a",
        scopes=frozenset({"ontology:read"}),
    )
    principal_payload = {
        "role": live_principal.role,
        "region": live_principal.region,
        "subject": live_principal.subject,
        "tenant": live_principal.tenant,
        "scopes": sorted(live_principal.scopes),
    }

    try:
        await services.probe()
        with cube.client.token_context(create_cube_token(settings, live_principal)):
            await cube.client.get_meta()
        events = [
            event
            async for event in runtime.run_turn(
                "2026年7月华南销售变化是否与夏季促销提前结束有关？请查询销售额和业务事件，区分事实、关联和假设，不要发起动作。",
                "live-local-hybrid",
                principal_payload,
            )
        ]
    finally:
        await cube_http.aclose()
        await services.close()
        await model.aclose()

    routed_capabilities = [
        output["capability"]
        for event in events
        if event.kind == "trace"
        and isinstance((step := event.payload.get("step")), dict)
        and isinstance((output := step.get("output")), dict)
        and isinstance(output.get("capability"), str)
    ]
    failed_capabilities = [
        output["capability"]
        for event in events
        if event.kind == "trace"
        and isinstance((step := event.payload.get("step")), dict)
        and step.get("status") == "failed"
        and isinstance((output := step.get("output")), dict)
        and isinstance(output.get("capability"), str)
    ]
    if events[-1].kind != "completed":
        assert "cube_query" in routed_capabilities
        assert "ontology_search" in routed_capabilities
        assert "action_proposal" not in routed_capabilities
        assert events[-1].kind == "failed"
        assert events[-1].payload.get("code") == "TOOL_CONTRACT_INPUT"
        assert failed_capabilities
        assert set(failed_capabilities) == {"hybrid_evidence"}
        pytest.xfail(
            "live model routed both data sources but did not satisfy one or more "
            "hybrid evidence input contracts; "
            f"failed_capabilities={failed_capabilities}, terminal={events[-1].payload}"
        )
    capabilities = events[-1].payload["capabilities_used"]
    assert "cube_query" in capabilities
    assert "ontology_search" in capabilities
    assert "ontology_events" in capabilities
    assert "hybrid_evidence" in capabilities
    assert "action_proposal" not in capabilities
