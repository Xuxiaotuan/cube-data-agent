from __future__ import annotations

import asyncio
import json
import os
import socket
import sys
from datetime import date, datetime, timedelta, timezone
from pathlib import Path
from urllib.parse import quote
from uuid import uuid4

import httpx
import jwt
import psycopg
import pytest

from app.agent.toolkit_factory import TurnCapabilityState, build_turn_toolkit
from app.api import app
from app.auth import Principal
from app.config import Settings
from app.cube.contracts import EvidencePack, ResultEvidence
from app.ontology.runtime import build_local_ontology_action_services
from app.ontology.verification import (
    LocalReadInputs,
    verify_local_action,
    verify_local_read_slice,
)
from app.presentation import AnswerCard


pytestmark = [
    pytest.mark.asyncio,
    pytest.mark.skipif(
        os.getenv("RUN_LOCAL_ONTOLOGY_EVALS") != "1",
        reason="set RUN_LOCAL_ONTOLOGY_EVALS=1 to run the real Local Ontology vertical",
    ),
]

ROOT = Path(__file__).resolve().parents[2]
ADMIN_DSN = os.getenv(
    "LOCAL_ONTOLOGY_ADMIN_DSN",
    "postgresql://analytics:analytics@localhost:5432/analytics",
)


class _DeterministicCubeCapability:
    async def invoke(self, state, principal, *, emit_text=None):
        evidence = EvidencePack(
            intent="breakdown",
            query_summary={
                "query": {
                    "measures": ["sales.net_revenue"],
                    "dimensions": ["sales.region"],
                    "timeDimensions": [
                        {
                            "dimension": "sales.order_date",
                            "dateRange": ["2026-07-01", "2026-07-31"],
                        }
                    ],
                    "filters": [
                        {
                            "member": "sales.region",
                            "operator": "equals",
                            "values": ["华南"],
                        }
                    ],
                }
            },
            row_count=1,
            result_sets=[
                ResultEvidence(
                    query_id="governed-correction-sales",
                    purpose="South China net revenue in July 2026",
                    columns=["sales.region", "sales.net_revenue"],
                    rows=[{"sales.region": "华南", "sales.net_revenue": "151528.00"}],
                    row_count=1,
                )
            ],
            time_range=["2026-07-01", "2026-07-31"],
        )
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


async def _call_tool(toolkit, name: str, arguments: dict | None = None) -> dict:
    responses = await toolkit.call_tool_function(
        {
            "type": "tool_use",
            "id": f"governance-{name}",
            "name": name,
            "input": arguments or {},
        }
    )
    collected = [response async for response in responses]
    assert len(collected) == 1
    return json.loads(collected[0].content[0]["text"])


async def _collect_hybrid_state(
    *,
    ontology_capability,
    principal: Principal,
    object_id: str,
) -> TurnCapabilityState:
    toolkit, state = build_turn_toolkit(
        question="2026 年 7 月华南销售的业务语义是什么？",
        principal=principal,
        request_principal={
            "role": principal.role,
            "region": principal.region,
            "subject": principal.subject,
            "tenant": principal.tenant,
            "scopes": sorted(principal.scopes),
        },
        cube_capability=_DeterministicCubeCapability(),
        ontology_capability=ontology_capability,
        action_service=None,
        semantic_context=None,
    )
    await _call_tool(toolkit, "query_cube_data")
    await _call_tool(
        toolkit,
        "get_object_context",
        {"object_id": object_id, "valid_on": "2026-07-20"},
    )
    await _call_tool(
        toolkit,
        "finalize_hybrid_analysis",
        {
            "claims": [
                {
                    "id": "governed-dimension-association",
                    "type": "association",
                    "relationship_kind": "dimension_association",
                    "evidence_refs": [
                        "cube:governed-correction-sales:row:0",
                        f"ontology:object:{quote(object_id, safe='')}",
                    ],
                }
            ]
        },
    )
    assert state.hybrid_evidence is not None
    return state


def _identity_token(
    settings: Settings,
    *,
    subject: str,
    scopes: set[str],
) -> str:
    now = datetime.now(timezone.utc)
    return jwt.encode(
        {
            "sub": subject,
            "tenant": "tenant-a",
            "role": "admin",
            "scope": " ".join(sorted(scopes)),
            "iss": settings.identity_jwt_issuer,
            "aud": settings.identity_jwt_audience,
            "iat": now,
            "exp": now + timedelta(minutes=5),
        },
        settings.identity_jwt_secret,
        algorithm="HS256",
    )


def _canonical_bytes(value: object) -> bytes:
    return json.dumps(
        value,
        ensure_ascii=False,
        sort_keys=True,
        separators=(",", ":"),
    ).encode("utf-8")


@pytest.fixture(scope="module", autouse=True)
def apply_local_ontology_schema() -> None:
    with psycopg.connect(ADMIN_DSN, autocommit=True) as connection:
        connection.execute((ROOT / "data" / "local_ontology.sql").read_text(encoding="utf-8"))


@pytest.mark.asyncio
async def test_standard_local_runtime_reads_governed_slice_and_persists_one_review(
    tmp_path,
) -> None:
    key = f"local-vertical-{uuid4().hex}"
    principal = Principal(
        role="admin",
        region=None,
        subject="local-vertical-user",
        tenant="tenant-a",
        scopes=frozenset({"action:confirm"}),
    )
    settings = Settings(
        _env_file=None,
        action_store_path=str(tmp_path / "actions.sqlite"),
    )
    services = await build_local_ontology_action_services(settings)
    gateway = services.lifecycle.gateway
    try:
        await services.probe()
        read_result = await verify_local_read_slice(
            gateway,
            principal=principal,
            inputs=LocalReadInputs(
                region_object_id="region:cn-south",
                campaign_object_id="campaign:summer-2026",
                expected_event_id="event:summer-2026-ended-early",
                expected_cube_filter_value="华南",
                valid_on=date(2026, 7, 20),
                start_date=date(2026, 7, 1),
                end_date=date(2026, 7, 31),
            ),
        )
        metric = await gateway.get_metric_reference("sales.net_revenue", principal=principal)

        other_tenant = Principal(
            role="admin",
            region=None,
            subject="other-user",
            tenant="tenant-b",
        )
        south_manager = Principal(
            role="regional_manager",
            region="华南",
            subject="south-manager",
            tenant="tenant-a",
        )
        assert await gateway.search_objects("夏季", principal=other_tenant) == []
        assert {
            item.object_id for item in await gateway.search_objects("", principal=south_manager)
        } == {"region:cn-south", "campaign:summer-2026"}

        result = await verify_local_action(
            gateway,
            principal=principal,
            campaign_object_id="campaign:summer-2026",
            reason="复核夏季促销提前结束",
            idempotency_key=key,
            max_attempts=1,
            delay_seconds=0,
            probe_idempotency=True,
        )

        assert read_result.region_object_id == "region:cn-south"
        assert read_result.campaign_object_id == "campaign:summer-2026"
        assert read_result.event_id == "event:summer-2026-ended-early"
        assert read_result.binding_id == "binding:region-cn-south"
        assert metric.metric_id == "metric:net-revenue"
        assert result.status == "succeeded"

        with psycopg.connect(ADMIN_DSN) as connection:
            rows = connection.execute(
                """
                SELECT tenant_id, subject, campaign_id, reason, operation_id
                FROM ontology.campaign_review
                WHERE tenant_id = 'tenant-a' AND idempotency_key = %s
                """,
                (key,),
            ).fetchall()
        assert rows == [
            (
                "tenant-a",
                "local-vertical-user",
                "campaign:summer-2026",
                "复核夏季促销提前结束",
                result.external_action_id,
            )
        ]
    finally:
        await services.close()
        with psycopg.connect(ADMIN_DSN, autocommit=True) as connection:
            connection.execute(
                "DELETE FROM ontology.campaign_review WHERE tenant_id = 'tenant-a' AND idempotency_key = %s",
                (key,),
            )


@pytest.mark.asyncio
async def test_governed_correction_changes_published_hybrid_source_without_changing_cube(
    monkeypatch,
    tmp_path,
) -> None:
    suffix = uuid4().hex
    object_id = f"region:governance-{suffix}"
    binding_id = f"binding:governance-{suffix}"
    before_name = "华南治理测试区"
    after_name = "华南治理测试大区"
    services = None
    settings = Settings(
        _env_file=None,
        app_env="production",
        identity_jwt_secret="local-governance-secret-32-bytes-long",
        identity_jwt_issuer="https://identity.local-governance.test",
        identity_jwt_audience="cube-data-agent-local-governance",
        action_store_path=str(tmp_path / "actions.sqlite"),
    )
    author_token = _identity_token(
        settings,
        subject="ontology-author",
        scopes={"ontology:approve", "ontology:edit", "ontology:read"},
    )
    reviewer_token = _identity_token(
        settings,
        subject="ontology-reviewer",
        scopes={"ontology:approve", "ontology:read"},
    )
    author_headers = {"authorization": f"Bearer {author_token}"}
    reviewer_headers = {"authorization": f"Bearer {reviewer_token}"}
    agent_principal = Principal(
        role="admin",
        region=None,
        subject="ontology-reader",
        tenant="tenant-a",
        scopes=frozenset({"ontology:read"}),
    )

    try:
        with psycopg.connect(ADMIN_DSN) as connection:
            connection.execute(
                """
                INSERT INTO ontology.business_object (
                    tenant_id, object_id, object_type, name, valid_from, valid_to, version
                ) VALUES ('tenant-a', %s, 'region', %s, '2020-01-01', NULL, 1)
                """,
                (object_id, before_name),
            )
            connection.execute(
                """
                INSERT INTO ontology.dimension_binding (
                    tenant_id, binding_id, object_id, object_type, cube_member_id,
                    cube_filter_value, valid_from, valid_to, version
                ) VALUES (
                    'tenant-a', %s, %s, 'region', 'sales.region',
                    '华南', '2020-01-01', NULL, 1
                )
                """,
                (binding_id, object_id),
            )

        monkeypatch.setattr("app.auth.get_settings", lambda: settings)
        services = await build_local_ontology_action_services(settings)
        monkeypatch.setattr(
            app.state,
            "ontology_change_service",
            services.change_service,
            raising=False,
        )

        before_state = await _collect_hybrid_state(
            ontology_capability=services.ontology_capability,
            principal=agent_principal,
            object_id=object_id,
        )
        before_hybrid = before_state.hybrid_evidence
        assert before_hybrid is not None
        assert before_hybrid.ontology_objects[0].name == before_name

        encoded_object_id = quote(object_id, safe="")
        transport = httpx.ASGITransport(app=app)
        async with httpx.AsyncClient(transport=transport, base_url="http://test") as client:
            source_before = await client.get(
                f"/ontology/sources/object/{encoded_object_id}",
                headers=author_headers,
            )
            assert source_before.status_code == 200, source_before.text
            source_before_payload = source_before.json()
            assert source_before_payload["payload"]["name"] == before_name
            assert source_before_payload["version"] == 1

            created = await client.post(
                "/ontology/change-requests",
                headers=author_headers,
                json={
                    "target_kind": "object",
                    "target_id": object_id,
                    "base_version": source_before_payload["version"],
                    "proposed_payload": {
                        "object_type": "region",
                        "object_id": object_id,
                        "name": after_name,
                        "valid_from": "2020-01-01",
                        "valid_to": None,
                    },
                    "reason": "统一治理测试区域名称",
                    "source_run_id": "run-governed-correction",
                    "source_evidence_id": (
                        f"run-governed-correction:ontology:object:{encoded_object_id}"
                    ),
                },
            )
            assert created.status_code == 201, created.text
            created_payload = created.json()
            change_id = created_payload["change_id"]
            assert created_payload["created_by_subject"] == "ontology-author"

            draft_source = await client.get(
                f"/ontology/sources/object/{encoded_object_id}",
                headers=author_headers,
            )
            assert draft_source.status_code == 200, draft_source.text
            assert draft_source.json() == source_before_payload

            draft_state = await _collect_hybrid_state(
                ontology_capability=services.ontology_capability,
                principal=agent_principal,
                object_id=object_id,
            )
            draft_hybrid = draft_state.hybrid_evidence
            assert draft_hybrid is not None
            assert draft_hybrid.ontology_objects[0].name == before_name
            assert after_name not in json.dumps(
                draft_state.ontology_evidence(),
                ensure_ascii=False,
            )

            submitted = await client.post(
                f"/ontology/change-requests/{change_id}/submit",
                headers=author_headers,
                json={"expected_version": created_payload["version"]},
            )
            assert submitted.status_code == 200, submitted.text
            submitted_payload = submitted.json()
            assert submitted_payload["status"] == "pending_review"

            pending_source = await client.get(
                f"/ontology/sources/object/{encoded_object_id}",
                headers=author_headers,
            )
            assert pending_source.status_code == 200, pending_source.text
            assert pending_source.json() == source_before_payload

            pending_state = await _collect_hybrid_state(
                ontology_capability=services.ontology_capability,
                principal=agent_principal,
                object_id=object_id,
            )
            pending_hybrid = pending_state.hybrid_evidence
            assert pending_hybrid is not None
            assert pending_hybrid.ontology_objects[0].name == before_name
            assert after_name not in json.dumps(
                pending_state.ontology_evidence(),
                ensure_ascii=False,
            )

            self_approval = await client.post(
                f"/ontology/change-requests/{change_id}/approve",
                headers=author_headers,
                json={
                    "expected_request_version": submitted_payload["version"],
                    "expected_target_version": source_before_payload["version"],
                },
            )
            assert self_approval.status_code == 403, self_approval.text
            assert self_approval.json() == {"detail": "ontology review forbidden"}
            pending_after_self_approval = await client.get(
                f"/ontology/change-requests/{change_id}",
                headers=author_headers,
            )
            assert pending_after_self_approval.status_code == 200
            assert pending_after_self_approval.json()["status"] == "pending_review"
            assert pending_after_self_approval.json()["version"] == submitted_payload["version"]

            approved = await client.post(
                f"/ontology/change-requests/{change_id}/approve",
                headers=reviewer_headers,
                json={
                    "expected_request_version": submitted_payload["version"],
                    "expected_target_version": source_before_payload["version"],
                },
            )
            assert approved.status_code == 200, approved.text
            approved_payload = approved.json()
            assert approved_payload["status"] == "approved"
            assert approved_payload["created_by_subject"] == "ontology-author"
            assert approved_payload["reviewed_by_subject"] == "ontology-reviewer"

            source_after = await client.get(
                f"/ontology/sources/object/{encoded_object_id}",
                headers=reviewer_headers,
            )
            assert source_after.status_code == 200, source_after.text
            source_after_payload = source_after.json()

        assert source_after_payload["payload"]["name"] == after_name
        assert source_after_payload["version"] == source_before_payload["version"] + 1

        after_state = await _collect_hybrid_state(
            ontology_capability=services.ontology_capability,
            principal=agent_principal,
            object_id=object_id,
        )
        after_hybrid = after_state.hybrid_evidence
        assert after_hybrid is not None
        assert after_hybrid.ontology_objects[0].name == after_name
        assert after_hybrid.claims[0].evidence_refs == (
            "cube:governed-correction-sales:row:0",
            f"ontology:object:{encoded_object_id}",
        )

        answer_card = AnswerCard.from_state(
            {"hybrid_evidence": after_hybrid},
            source_namespace="run-governed-correction",
        )
        object_source = next(
            item for item in answer_card.evidence if item.kind == "ontology_object"
        )
        assert object_source.canonical_id == f"ontology:object:{encoded_object_id}"
        assert object_source.id == (
            f"run-governed-correction:ontology:object:{encoded_object_id}"
        )
        assert object_source.rows[0]["name"] == after_name
        assert object_source.id in answer_card.claims[0].source_refs

        assert _canonical_bytes(after_hybrid.cube_evidence.query_summary) == _canonical_bytes(
            before_hybrid.cube_evidence.query_summary
        )
        assert _canonical_bytes(after_hybrid.cube_evidence.result_sets[0].rows) == _canonical_bytes(
            before_hybrid.cube_evidence.result_sets[0].rows
        )
    finally:
        try:
            if services is not None:
                await services.close()
        finally:
            with psycopg.connect(ADMIN_DSN) as connection:
                connection.execute(
                    """
                    DELETE FROM ontology.change_audit
                    WHERE tenant_id = 'tenant-a'
                      AND target_kind = 'object'
                      AND target_id = %s
                    """,
                    (object_id,),
                )
                connection.execute(
                    """
                    DELETE FROM ontology.change_request
                    WHERE tenant_id = 'tenant-a'
                      AND target_kind = 'object'
                      AND target_id = %s
                    """,
                    (object_id,),
                )
                connection.execute(
                    """
                    DELETE FROM ontology.dimension_binding
                    WHERE tenant_id = 'tenant-a' AND binding_id = %s
                    """,
                    (binding_id,),
                )
                connection.execute(
                    """
                    DELETE FROM ontology.business_object
                    WHERE tenant_id = 'tenant-a' AND object_id = %s
                    """,
                    (object_id,),
                )


@pytest.mark.asyncio
async def test_real_http_and_javascript_governance_flow_keeps_versions_context_and_card_question(
    tmp_path,
) -> None:
    suffix = uuid4().hex
    object_id = f"region:browser-governance-{suffix}"
    binding_id = f"binding:browser-governance-{suffix}"
    after_name = "垂直测试治理大区"
    identity_secret = "browser-governance-secret-32-bytes-long"
    settings = Settings(
        _env_file=None,
        app_env="production",
        identity_jwt_secret=identity_secret,
        identity_jwt_issuer="https://identity.browser-governance.test",
        identity_jwt_audience="cube-data-agent-browser-governance",
    )
    author_token = _identity_token(
        settings,
        subject="browser-author",
        scopes={"ontology:edit", "ontology:read"},
    )
    reviewer_token = _identity_token(
        settings,
        subject="browser-reviewer",
        scopes={"ontology:approve", "ontology:read"},
    )
    server = None
    with socket.socket() as listener:
        listener.bind(("127.0.0.1", 0))
        port = listener.getsockname()[1]

    try:
        with psycopg.connect(ADMIN_DSN, autocommit=True) as connection:
            connection.execute(
                """
                INSERT INTO ontology.business_object (
                    tenant_id, object_id, object_type, name, valid_from, valid_to, version
                ) VALUES ('tenant-a', %s, 'region', '垂直测试区域', '2020-01-01', NULL, 4)
                """,
                (object_id,),
            )
            connection.execute(
                """
                INSERT INTO ontology.dimension_binding (
                    tenant_id, binding_id, object_id, object_type, cube_member_id,
                    cube_filter_value, valid_from, valid_to, version
                ) VALUES (
                    'tenant-a', %s, %s, 'region', 'sales.region',
                    '华南', '2020-01-01', NULL, 3
                )
                """,
                (binding_id, object_id),
            )

        server_env = os.environ | {
            "APP_ENV": "production",
            "IDENTITY_JWT_SECRET": identity_secret,
            "IDENTITY_JWT_ISSUER": settings.identity_jwt_issuer,
            "IDENTITY_JWT_AUDIENCE": settings.identity_jwt_audience,
            "ONTOLOGY_DATABASE_URL": (
                "postgresql://ontology_app:ontology_app@localhost:5432/analytics"
            ),
            "ACTION_STORE_PATH": str(tmp_path / "browser-actions.sqlite"),
            "DEEPSEEK_API_KEY": "browser-test-not-used",
        }
        server = await asyncio.create_subprocess_exec(
            sys.executable,
            "-m",
            "uvicorn",
            "app.api:app",
            "--host",
            "127.0.0.1",
            "--port",
            str(port),
            "--log-level",
            "warning",
            cwd=ROOT,
            env=server_env,
            stdout=asyncio.subprocess.PIPE,
            stderr=asyncio.subprocess.STDOUT,
        )
        base_url = f"http://127.0.0.1:{port}"
        async with httpx.AsyncClient(base_url=base_url, timeout=1) as client:
            startup_deadline = asyncio.get_running_loop().time() + 120
            while asyncio.get_running_loop().time() < startup_deadline:
                if server.returncode is not None:
                    break
                try:
                    response = await client.get("/healthz")
                    if response.status_code == 200:
                        break
                except httpx.HTTPError:
                    pass
                await asyncio.sleep(0.05)
            else:
                pytest.fail("real ASGI server did not start within 120 seconds")
        if server.returncode is not None:
            output = (await server.stdout.read()).decode()
            pytest.fail(f"real ASGI server exited early: {output}")

        node_env = os.environ | {
            "ONTOLOGY_GOVERNANCE_BASE_URL": base_url,
            "ONTOLOGY_GOVERNANCE_OBJECT_ID": object_id,
            "ONTOLOGY_GOVERNANCE_AUTHOR_TOKEN": author_token,
            "ONTOLOGY_GOVERNANCE_REVIEWER_TOKEN": reviewer_token,
            "ONTOLOGY_GOVERNANCE_AFTER_NAME": after_name,
        }
        node = await asyncio.create_subprocess_exec(
            "node",
            "tests/static_ontology_governance_test.mjs",
            cwd=ROOT,
            env=node_env,
            stdout=asyncio.subprocess.PIPE,
            stderr=asyncio.subprocess.STDOUT,
        )
        node_output, _ = await node.communicate()
        assert node.returncode == 0, node_output.decode()
        assert "real ontology governance cross-layer test passed" in node_output.decode()
    finally:
        if server is not None and server.returncode is None:
            server.terminate()
            try:
                await asyncio.wait_for(server.wait(), timeout=10)
            except TimeoutError:
                server.kill()
                await server.wait()
        with psycopg.connect(ADMIN_DSN, autocommit=True) as connection:
            connection.execute(
                """
                DELETE FROM ontology.change_audit
                WHERE tenant_id = 'tenant-a' AND target_id = %s
                """,
                (object_id,),
            )
            connection.execute(
                """
                DELETE FROM ontology.change_request
                WHERE tenant_id = 'tenant-a' AND target_id = %s
                """,
                (object_id,),
            )
            connection.execute(
                "DELETE FROM ontology.dimension_binding WHERE binding_id = %s",
                (binding_id,),
            )
            connection.execute(
                "DELETE FROM ontology.business_object WHERE object_id = %s",
                (object_id,),
            )
