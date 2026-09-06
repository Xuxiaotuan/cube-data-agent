from __future__ import annotations

import json
import os
import sqlite3
from datetime import datetime, timezone
from pathlib import Path
from uuid import uuid4

import httpx
import jwt
import psycopg
import pytest
import yaml
from agentscope.agent import AgentBase
from agentscope.message import Msg

from app.agent.agentscope_runtime import AgentScopeRuntime
from app.agent.session_store import SessionStore
from app.api import app
from app.audit import AuditStore
from app.config import Settings
from app.cube.contracts import AnalysisPlan, BusinessFilter, EvidencePack
from app.ontology.runtime import build_local_ontology_action_services


SCENARIO = yaml.safe_load(
    Path(__file__).with_name("l5_vertical_slice_cases.yaml").read_text(encoding="utf-8")
)["scenario"]
ROOT = Path(__file__).resolve().parents[2]
ADMIN_DSN = os.getenv(
    "LOCAL_ONTOLOGY_ADMIN_DSN",
    "postgresql://analytics:analytics@localhost:5432/analytics",
)
MODEL_AUTHORED_FINAL = (
    "华南销售变化与夏季促销提前结束在时间和区域上重合；这只是关联，建议人工复核活动执行情况。"
)
def assert_concrete_hybrid_answer(answer: str) -> None:
    assert "151,528.00" in answer and "华南" in answer
    assert "夏季促销" in answer and "2026-07-20" in answer
    assert "2026-07-31" in answer and "不证明因果" in answer
    assert "待确认假设" in answer and "建议" in answer


class ScriptedL5Agent(AgentBase):
    """Make tool selection deterministic while every business capability stays real."""

    def __init__(self, toolkit, memory, *, idempotency_key: str):
        super().__init__()
        self.toolkit = toolkit
        self.memory = memory
        self.idempotency_key = idempotency_key

    async def observe(self, msg):
        return None

    async def reply(self, msg, structured_model=None):
        await self.memory.add(msg)
        calls = [
            ("query_cube_data", {}),
            (
                "search_business_objects",
                {"query": "华南", "object_types": ["region"]},
            ),
            (
                "search_business_objects",
                {"query": "夏季促销", "object_types": ["campaign"]},
            ),
            (
                "get_object_context",
                {"object_id": "region:cn-south", "valid_on": "2026-07-20"},
            ),
            (
                "get_related_events",
                {
                    "object_id": "campaign:summer-2026",
                    "start_date": "2026-07-01",
                    "end_date": "2026-07-31",
                },
            ),
            (
                "finalize_hybrid_analysis",
                {
                    "include_hypothesis": True,
                    "include_recommendation": True,
                },
            ),
            (
                "propose_campaign_review",
                {
                    "recommendation_claim_id": "recommendation-1",
                    "idempotency_key": self.idempotency_key,
                },
            ),
        ]
        for index, (name, arguments) in enumerate(calls):
            responses = await self.toolkit.call_tool_function(
                {
                    "type": "tool_use",
                    "id": f"tool-{index}",
                    "name": name,
                    "input": arguments,
                }
            )
            async for _ in responses:
                pass
        reply = Msg(
            "assistant",
            MODEL_AUTHORED_FINAL,
            "assistant",
            metadata={"public_final": True},
        )
        await self.print(reply, True)
        await self.memory.add(reply)
        return reply


class ScenarioCubeCapability:
    """Deterministic Cube contract; a separate opt-in test covers the real service."""

    model_version = "cube-contract-test"

    async def invoke(self, state, principal, *, emit_text=None):
        evidence = EvidencePack.model_validate(SCENARIO["cube_evidence"])
        return {
            "answer": "",
            "cube_query": evidence.query_summary["query"],
            "cube_queries": [
                {
                    "name": evidence.result_sets[0].query_id,
                    "query": evidence.query_summary["query"],
                }
            ],
            "evidence": {
                "row_count": evidence.row_count,
                "data": evidence.result_sets[0].rows,
            },
            "evidence_pack": evidence,
            "semantic_context": {"view": "sales"},
        }


class DeterministicCubePlanner:
    def __init__(self):
        self.closed = False

    @property
    def raw_model(self):
        return object()

    async def ainvoke_structured(self, schema, messages):
        assert schema is AnalysisPlan
        return AnalysisPlan(
            subject="sales",
            intent="breakdown",
            metric_concept="sales.net_revenue",
            dimension_concepts=["sales.region"],
            time_dimension_concept="sales.order_date",
            date_range=(datetime(2026, 7, 1).date(), datetime(2026, 7, 31).date()),
            filters=[
                BusinessFilter(
                    field="sales.region",
                    operator="equals",
                    values=["华南"],
                )
            ],
            reason="deterministic real-Cube acceptance plan",
        )

    async def aclose(self):
        self.closed = True


def _parse_sse(payload: str) -> list[tuple[str, dict]]:
    events = []
    for block in payload.strip().split("\n\n"):
        lines = block.splitlines()
        name = next(line.removeprefix("event: ") for line in lines if line.startswith("event: "))
        data = next(line.removeprefix("data: ") for line in lines if line.startswith("data: "))
        events.append((name, json.loads(data)))
    return events


def _identity_token(
    settings: Settings,
    *,
    tenant: str = "tenant-a",
    signing_secret: str | None = None,
) -> str:
    now = datetime.now(timezone.utc)
    return jwt.encode(
        {
            "sub": "user-42",
            "tenant": tenant,
            "role": "admin",
            "scope": "ontology:read campaign:review action:read action:confirm",
            "iss": settings.identity_jwt_issuer,
            "aud": settings.identity_jwt_audience,
            "iat": now,
            "exp": now.timestamp() + 300,
        },
        signing_secret or settings.identity_jwt_secret,
        algorithm="HS256",
    )


def _review_rows(idempotency_key: str) -> list[tuple]:
    with psycopg.connect(ADMIN_DSN) as connection:
        return connection.execute(
            """
            SELECT tenant_id, subject, campaign_id, reason, operation_id, status
            FROM ontology.campaign_review
            WHERE idempotency_key = %s
            ORDER BY tenant_id
            """,
            (idempotency_key,),
        ).fetchall()


@pytest.mark.asyncio
@pytest.mark.skipif(
    os.getenv("RUN_LOCAL_ONTOLOGY_EVALS") != "1",
    reason="set RUN_LOCAL_ONTOLOGY_EVALS=1 to run real PostgreSQL HTTP acceptance",
)
async def test_l5_http_flow_uses_real_local_ontology_and_requires_signed_confirmation(
    monkeypatch,
    tmp_path,
) -> None:
    with psycopg.connect(ADMIN_DSN, autocommit=True) as connection:
        connection.execute((ROOT / "data" / "local_ontology.sql").read_text(encoding="utf-8"))

    idempotency_key = f"http-flow-{uuid4().hex}"
    settings = Settings(
        _env_file=None,
        app_env="production",
        identity_jwt_secret="test-identity-secret-32-bytes-long",
        identity_jwt_issuer="https://identity.test",
        identity_jwt_audience="cube-data-agent-test",
        action_store_path=str(tmp_path / "actions.sqlite"),
    )
    monkeypatch.setattr("app.auth.get_settings", lambda: settings)
    services = await build_local_ontology_action_services(settings)
    cube = ScenarioCubeCapability()
    audit = AuditStore(tmp_path / "audit.sqlite")
    runtime = AgentScopeRuntime(
        model=object(),
        cube_capability=cube,
        ontology_capability=services.ontology_capability,
        action_service=services.action_service,
        session_store=SessionStore(tmp_path / "sessions.sqlite"),
        agent_factory=lambda toolkit, memory: ScriptedL5Agent(
            toolkit,
            memory,
            idempotency_key=idempotency_key,
        ),
    )
    monkeypatch.setattr(app.state, "runtime", runtime, raising=False)
    monkeypatch.setattr(app.state, "cube_capability", cube, raising=False)
    monkeypatch.setattr(
        app.state,
        "ontology_capability",
        services.ontology_capability,
        raising=False,
    )
    monkeypatch.setattr(app.state, "action_service", services.action_service, raising=False)
    monkeypatch.setattr(app.state, "audit", audit, raising=False)

    authorization = {"authorization": f"Bearer {_identity_token(settings)}"}
    try:
        transport = httpx.ASGITransport(app=app)
        async with httpx.AsyncClient(transport=transport, base_url="http://test") as client:
            response = await client.post(
                "/threads/local-l5-http/messages",
                headers=authorization,
                json={"question": SCENARIO["question"]},
            )
            events = _parse_sse(response.text)
            assert events[-1][0] == "completed", events[-1]
            completed = next(payload for name, payload in events if name == "completed")
            proposal = completed["action_proposal"]

            assert_concrete_hybrid_answer(completed["answer"])
            assert MODEL_AUTHORED_FINAL not in response.text
            assert proposal["status"] == "awaiting_confirmation"
            assert _review_rows(idempotency_key) == []

            rejected = [
                await client.post(
                    f"/actions/{proposal['action_id']}/confirm",
                    json={"expected_version": proposal["version"]},
                ),
                await client.post(
                    f"/actions/{proposal['action_id']}/confirm",
                    headers={
                        "authorization": (
                            "Bearer "
                            f"{_identity_token(settings, signing_secret='wrong-signing-secret-32-bytes-long')}"
                        )
                    },
                    json={"expected_version": proposal["version"]},
                ),
                await client.post(
                    f"/actions/{proposal['action_id']}/confirm",
                    headers={
                        "authorization": f"Bearer {_identity_token(settings, tenant='tenant-b')}"
                    },
                    json={"expected_version": proposal["version"]},
                ),
            ]
            assert [item.status_code for item in rejected] == [404, 404, 404]
            assert all(item.json() == {"detail": "action unavailable"} for item in rejected)
            assert _review_rows(idempotency_key) == []

            confirmation = await client.post(
                f"/actions/{proposal['action_id']}/confirm",
                headers=authorization,
                json={"expected_version": proposal["version"]},
            )
            duplicate = await client.post(
                f"/actions/{proposal['action_id']}/confirm",
                headers=authorization,
                json={"expected_version": proposal["version"]},
            )

        assert confirmation.status_code == 200
        assert confirmation.json()["action"]["status"] == "succeeded"
        assert duplicate.status_code == 200
        assert duplicate.json() == confirmation.json()

        rows = _review_rows(idempotency_key)
        assert len(rows) == 1
        tenant, subject, campaign, reason, operation_id, status = rows[0]
        assert (tenant, subject, campaign, reason, status) == (
            "tenant-a",
            "user-42",
            "campaign:summer-2026",
            "建议：复核相关业务事件与指标变化。",
            "succeeded",
        )
        assert operation_id.startswith("local-review:")

        claims = {item["id"]: item for item in completed["answer_card"]["claims"]}
        assert set(claims) == {
            "cube-fact",
            "ontology-fact",
            "cross-system-association",
            "hypothesis-1",
            "recommendation-1",
        }
        association_sources = claims["cross-system-association"]["source_refs"]
        assert any("sales-july:row:0" in item for item in association_sources)
        assert any("ontology:object:region%3Acn-south" in item for item in association_sources)
        assert any(
            "ontology:event:event%3Asummer-2026-ended-early" in item for item in association_sources
        )
        assert claims["hypothesis-1"]["requires_confirmation"] is True
        assert claims["recommendation-1"]["source_refs"]

        with sqlite3.connect(audit.path) as connection:
            transitions = [
                json.loads(row[0])["to_status"]
                for row in connection.execute(
                    """
                    SELECT payload_json FROM run_event
                    WHERE event_type = 'action_state_changed'
                    ORDER BY created_at, sequence_no
                    """
                ).fetchall()
            ]
        assert transitions == ["awaiting_confirmation", "approved", "executing", "succeeded"]
    finally:
        await services.close()
        with psycopg.connect(ADMIN_DSN, autocommit=True) as connection:
            connection.execute(
                "DELETE FROM ontology.campaign_review WHERE idempotency_key = %s",
                (idempotency_key,),
            )


@pytest.mark.asyncio
@pytest.mark.skipif(
    os.getenv("RUN_LOCAL_ONTOLOGY_EVALS") != "1",
    reason="set RUN_LOCAL_ONTOLOGY_EVALS=1 to run real Cube and PostgreSQL acceptance",
)
async def test_real_cube_and_postgres_hybrid_flow_reaches_asgi_completed(
    monkeypatch,
    tmp_path,
) -> None:
    with psycopg.connect(ADMIN_DSN, autocommit=True) as connection:
        connection.execute((ROOT / "data" / "local_ontology.sql").read_text(encoding="utf-8"))

    idempotency_key = f"real-cube-flow-{uuid4().hex}"
    settings = Settings(
        _env_file=None,
        app_env="production",
        identity_jwt_secret="test-identity-secret-32-bytes-long",
        identity_jwt_issuer="https://identity.test",
        identity_jwt_audience="cube-data-agent-test",
        action_store_path=str(tmp_path / "actions.sqlite"),
    )
    deterministic_model = DeterministicCubePlanner()
    monkeypatch.setattr("app.api.get_settings", lambda: settings)
    monkeypatch.setattr("app.auth.get_settings", lambda: settings)
    monkeypatch.setattr("app.api.build_chat_model", lambda _settings: deterministic_model)
    audit = AuditStore(tmp_path / "audit.sqlite")
    monkeypatch.setattr("app.api.AuditStore", lambda _path: audit)

    services = None
    cube_http = None
    try:
        async with app.router.lifespan_context(app):
            services = app.state.ontology_action_services
            cube = app.state.cube_capability
            cube_http = app.state.cube_client._http
            app.state.runtime = AgentScopeRuntime(
                model=app.state.runtime.model,
                cube_capability=cube,
                ontology_capability=app.state.ontology_capability,
                action_service=app.state.action_service,
                session_store=SessionStore(tmp_path / "sessions.sqlite"),
                agent_factory=lambda toolkit, memory: ScriptedL5Agent(
                    toolkit,
                    memory,
                    idempotency_key=idempotency_key,
                ),
            )

            authorization = {"authorization": f"Bearer {_identity_token(settings)}"}
            transport = httpx.ASGITransport(app=app)
            async with httpx.AsyncClient(transport=transport, base_url="http://test") as client:
                response = await client.post(
                    "/threads/real-cube-local-l5/messages",
                    headers=authorization,
                    json={"question": SCENARIO["question"]},
                )
                events = _parse_sse(response.text)
                assert events[-1][0] == "completed", events[-1]
                completed = events[-1][1]
                proposal = completed["action_proposal"]
                assert_concrete_hybrid_answer(completed["answer"])
                assert MODEL_AUTHORED_FINAL not in response.text
                assert _review_rows(idempotency_key) == []

                confirmation = await client.post(
                    f"/actions/{proposal['action_id']}/confirm",
                    headers=authorization,
                    json={"expected_version": proposal["version"]},
                )
                duplicate = await client.post(
                    f"/actions/{proposal['action_id']}/confirm",
                    headers=authorization,
                    json={"expected_version": proposal["version"]},
                )

            assert confirmation.status_code == 200
            assert confirmation.json()["action"]["status"] == "succeeded"
            assert duplicate.json() == confirmation.json()

            cube_pack = completed["answer_card"]["evidence"]
            cube_rows = [
                row for item in cube_pack if item["kind"] == "cube_query" for row in item["rows"]
            ]
            assert cube_rows == [{"sales.region": "华南", "sales.net_revenue": "151528.00"}]
            assert proposal["campaign_id"] == "campaign:summer-2026"
            assert {claim["type"] for claim in completed["answer_card"]["claims"]} == {
                "fact",
                "association",
                "hypothesis",
                "recommendation",
            }

            rows = _review_rows(idempotency_key)
            assert len(rows) == 1
            assert rows[0][:4] == (
                "tenant-a",
                "user-42",
                "campaign:summer-2026",
                "建议：复核相关业务事件与指标变化。",
            )
            assert rows[0][4].startswith("local-review:")
            assert rows[0][5] == "succeeded"

            with sqlite3.connect(audit.path) as connection:
                transitions = [
                    json.loads(row[0])["to_status"]
                    for row in connection.execute(
                        """
                        SELECT payload_json FROM run_event
                        WHERE event_type = 'action_state_changed'
                        ORDER BY created_at, sequence_no
                        """
                    ).fetchall()
                ]
            assert transitions == [
                "awaiting_confirmation",
                "approved",
                "executing",
                "succeeded",
            ]

        assert services is not None
        assert services.lifecycle._pool.closed
        assert cube_http is not None and cube_http.is_closed
        assert deterministic_model.closed
    finally:
        with psycopg.connect(ADMIN_DSN, autocommit=True) as connection:
            connection.execute(
                """
                DELETE FROM ontology.campaign_review
                WHERE tenant_id = 'tenant-a' AND idempotency_key = %s
                """,
                (idempotency_key,),
            )
