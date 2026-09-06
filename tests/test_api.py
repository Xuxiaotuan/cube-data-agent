import json
from contextlib import contextmanager
from types import SimpleNamespace

import httpx
import jwt
import pytest

import app.api as api_module

from app.actions.contracts import ActionRecord, ActionStatus
from app.actions.service import ActionService
from app.actions.store import ActionStore
from app.agent.agentscope_events import event_to_sse
from app.agent.agentscope_runtime import RuntimeEvent
from app.api import (
    OntologyActionServices,
    app,
    build_ontology_action_services,
    lifespan,
    sse,
)
from app.cube.client import CubeClientError
from app.auth import Principal
from app.config import Settings
from app.ontology.manifest import load_bundled_semantic_manifest


def parse_sse(payload: str) -> list[tuple[str, dict]]:
    events = []
    for block in payload.strip().split("\n\n"):
        lines = block.splitlines()
        name = next(line.removeprefix("event: ") for line in lines if line.startswith("event: "))
        data = next(line.removeprefix("data: ") for line in lines if line.startswith("data: "))
        events.append((name, json.loads(data)))
    return events


@pytest.mark.asyncio
async def test_public_config_exposes_only_whether_local_development_identity_is_available(
    monkeypatch,
):
    monkeypatch.setattr(
        api_module,
        "get_settings",
        lambda: Settings(_env_file=None, app_env="development"),
    )
    development = await api_module.public_config()

    monkeypatch.setattr(
        api_module,
        "get_settings",
        lambda: Settings(_env_file=None, app_env="production"),
    )
    production = await api_module.public_config()

    assert development == {
        "max_question_length": 2000,
        "development_identity_enabled": True,
    }
    assert production == {
        "max_question_length": 2000,
        "development_identity_enabled": False,
    }


class RecordingAudit:
    def __init__(self, *, fail_transition_once: bool = False):
        self.records = []
        self.transitions = []
        self.fail_transition_once = fail_transition_once
        self._transition_ids = set()

    def record(self, **record):
        self.records.append(record)

    def record_action_transition(self, **transition):
        if self.fail_transition_once:
            self.fail_transition_once = False
            raise RuntimeError("sensitive audit backend failure")
        if transition["transition_id"] in self._transition_ids:
            return
        self._transition_ids.add(transition["transition_id"])
        self.transitions.append(transition)


class FakeRuntime:
    def __init__(self, events):
        self.events = events
        self.calls = []

    async def run_turn(self, question, thread_id, principal):
        self.calls.append((question, thread_id, principal))
        for event in self.events:
            yield event


class ReadinessCubeClient:
    def __init__(self, error=None):
        self.error = error
        self.calls = 0
        self.tokens = []

    @contextmanager
    def token_context(self, token):
        self.tokens.append(token)
        yield

    async def get_meta(self):
        self.calls += 1
        if self.error is not None:
            raise self.error
        return {"cubes": []}


def readiness_capability(cube_client):
    return SimpleNamespace(
        client=cube_client,
        settings=SimpleNamespace(
            cube_api_secret="readiness-test-secret-32-bytes-long",
            cube_token_ttl_seconds=300,
        ),
    )


class RecordingOntologyLifecycle:
    def __init__(self, *, error=None):
        self.error = error
        self.probe_calls = 0
        self.close_calls = 0

    async def probe(self):
        self.probe_calls += 1
        if self.error is not None:
            raise self.error

    async def close(self):
        self.close_calls += 1

    async def get_published_manifest(self):
        return load_bundled_semantic_manifest()

    @property
    def gateway(self):
        return self


def ontology_services(*, error=None):
    return OntologyActionServices(
        ontology_capability=object(),
        action_service=object(),
        change_service=object(),
        lifecycle=RecordingOntologyLifecycle(error=error),
    )


class LifespanHttpClient:
    async def __aenter__(self):
        return self

    async def __aexit__(self, exc_type, exc, traceback):
        return False


class LifespanChatModel:
    def __init__(self):
        self.close_calls = 0

    async def aclose(self):
        self.close_calls += 1


def current_cube_meta():
    return {
        "version": "cube-v1",
        "cubes": [
            {
                "name": "sales",
                "type": "view",
                "meta": {
                    "ai_context": {
                        "default_measure": "sales.net_revenue",
                        "default_time_dimension": "sales.order_date",
                        "required_time_range": True,
                        "allowed_granularities": ["day", "week", "month", "quarter", "year"],
                        "preferred_dimensions": [
                            "sales.region",
                            "sales.channel",
                            "sales.product_category",
                        ],
                        "forbidden_dimensions": ["sales.product_name"],
                        "supported_intents": [
                            "metric_lookup",
                            "trend",
                            "breakdown",
                            "period_comparison",
                            "root_cause",
                        ],
                    }
                },
                "measures": [
                    {
                        "name": "sales.net_revenue",
                        "type": "number",
                        "meta": {
                            "ai_context": {
                                "constraints": {
                                    "aggregation": "sum",
                                    "currency": "CNY",
                                    "required_filter": "order_status = completed",
                                    "timezone": "Asia/Shanghai",
                                }
                            }
                        },
                    },
                    {
                        "name": "sales.order_count",
                        "type": "number",
                        "meta": {
                            "ai_context": {
                                "constraints": {
                                    "aggregation": "count_distinct",
                                    "required_filter": "order_status = completed",
                                }
                            }
                        },
                    },
                    {
                        "name": "sales.average_order_value",
                        "type": "number",
                        "meta": {"ai_context": {}},
                    },
                ],
                "dimensions": [
                    {"name": "sales.order_date", "type": "time"},
                    {"name": "sales.region", "type": "string"},
                    {"name": "sales.channel", "type": "string"},
                    {"name": "sales.product_category", "type": "string"},
                    {"name": "sales.product_name", "type": "string"},
                ],
            }
        ],
    }


class LifespanCubeClient:
    def __init__(self):
        self.tokens = []

    @contextmanager
    def token_context(self, token):
        self.tokens.append(token)
        yield

    async def get_meta(self):
        return current_cube_meta()


def patch_lifespan_dependencies(monkeypatch, services):
    settings = SimpleNamespace(
        cube_timeout_seconds=1,
        conversation_history_character_budget=10,
        cube_api_secret="lifespan-cube-secret-32-bytes-long",
        cube_token_ttl_seconds=300,
    )
    chat_model = LifespanChatModel()
    monkeypatch.setattr("app.api.get_settings", lambda: settings)
    monkeypatch.setattr("app.api.httpx.AsyncClient", lambda **kwargs: LifespanHttpClient())
    monkeypatch.setattr("app.api.CubeClient", lambda *args, **kwargs: LifespanCubeClient())
    monkeypatch.setattr("app.api.build_chat_model", lambda settings: chat_model)
    monkeypatch.setattr(
        "app.api.SkillRegistry.from_directory",
        lambda: SimpleNamespace(allowed_views=lambda: set()),
    )
    monkeypatch.setattr("app.api.CubeCapability", lambda **kwargs: object())
    monkeypatch.setattr("app.api.AuditStore", lambda path: object())
    monkeypatch.setattr("app.api.AgentScopeRuntime", lambda **kwargs: object())

    async def build_services(settings, *, member_exists):
        return services

    monkeypatch.setattr("app.api.build_local_ontology_action_services", build_services)
    return chat_model


def test_production_api_has_no_global_ontology_factory_injection_point():
    assert not hasattr(api_module, "ontology_action_factory")
    assert not hasattr(api_module, "configure_ontology_action_factory")


@pytest.mark.asyncio
async def test_lifespan_probes_local_ontology_and_closes_it_on_shutdown(monkeypatch):
    services = ontology_services()
    chat_model = patch_lifespan_dependencies(monkeypatch, services)

    async with lifespan(app):
        assert app.state.ontology_action_services is services
        assert getattr(services, "change_service", None) is not None
        assert app.state.ontology_change_service is services.change_service
        assert services.lifecycle.probe_calls == 1
        assert services.lifecycle.close_calls == 0

    assert services.lifecycle.close_calls == 1
    assert chat_model.close_calls == 1


@pytest.mark.asyncio
async def test_lifespan_fails_closed_when_published_manifest_drifted_from_cube(monkeypatch):
    services = ontology_services()
    chat_model = patch_lifespan_dependencies(monkeypatch, services)

    async def drifted_catalog_provider():
        payload = current_cube_meta()
        payload["cubes"][0]["measures"] = [
            item
            for item in payload["cubes"][0]["measures"]
            if item["name"] != "sales.net_revenue"
        ]
        return api_module.SemanticCatalog.from_meta(payload)

    monkeypatch.setattr(
        api_module,
        "_build_cube_catalog_provider",
        lambda settings, cube_client: drifted_catalog_provider,
    )

    with pytest.raises(ValueError, match="unknown Cube measure: sales.net_revenue"):
        async with lifespan(app):
            pass

    assert services.lifecycle.close_calls == 1
    assert chat_model.close_calls == 1


@pytest.mark.asyncio
async def test_cube_member_validator_uses_fresh_metadata_under_stable_system_identity():
    settings = SimpleNamespace(
        cube_api_secret="cube-member-validator-secret-32-bytes-long",
        cube_token_ttl_seconds=300,
    )

    class MetadataClient:
        def __init__(self):
            self.tokens = []
            self.meta_calls = 0

        @contextmanager
        def token_context(self, token):
            self.tokens.append(token)
            yield

        async def get_meta(self):
            self.meta_calls += 1
            members = (
                [{"name": "sales.region"}]
                if self.meta_calls == 1
                else [{"name": "sales.product_category"}]
            )
            return {
                "cubes": [
                    {
                        "name": "sales",
                        "type": "view",
                        "measures": [],
                        "dimensions": members,
                    }
                ]
            }

    client = MetadataClient()
    member_exists = api_module._build_cube_member_exists(settings, client)

    assert await member_exists("sales.region") is True
    assert await member_exists("sales.region") is False
    assert client.meta_calls == 2
    claims = [
        jwt.decode(token, settings.cube_api_secret, algorithms=["HS256"])
        for token in client.tokens
    ]
    assert {claim["sub"] for claim in claims} == {"system:ontology-governance"}
    assert {claim["tenant"] for claim in claims} == {"system"}


@pytest.mark.asyncio
async def test_cube_catalog_provider_uses_fresh_metadata_under_stable_system_identity():
    settings = SimpleNamespace(
        cube_api_secret="cube-catalog-provider-secret-32-bytes-long",
        cube_token_ttl_seconds=300,
    )
    client = LifespanCubeClient()

    catalog = await api_module._build_cube_catalog_provider(settings, client)()

    assert catalog.model_version == "cube-v1"
    assert catalog.member("sales", "sales.order_date").member_type == "time"
    claims = [
        jwt.decode(token, settings.cube_api_secret, algorithms=["HS256"])
        for token in client.tokens
    ]
    assert {claim["sub"] for claim in claims} == {"system:manifest-governance"}
    assert {claim["tenant"] for claim in claims} == {"system"}


@pytest.mark.asyncio
async def test_lifespan_closes_local_ontology_when_startup_probe_fails(monkeypatch):
    services = ontology_services(error=RuntimeError("ontology unavailable"))
    chat_model = patch_lifespan_dependencies(monkeypatch, services)

    with pytest.raises(RuntimeError, match="ontology unavailable"):
        async with lifespan(app):
            pass

    assert services.lifecycle.close_calls == 1
    assert chat_model.close_calls == 1


async def post_with_runtime(monkeypatch, runtime):
    audit = RecordingAudit()
    monkeypatch.setattr(app.state, "runtime", runtime, raising=False)
    monkeypatch.setattr(app.state, "audit", audit, raising=False)
    monkeypatch.setattr(
        app.state,
        "cube_capability",
        SimpleNamespace(model_version="cube-v1"),
        raising=False,
    )
    transport = httpx.ASGITransport(app=app)
    async with httpx.AsyncClient(transport=transport, base_url="http://test") as client:
        response = await client.post(
            "/threads/thread-1/messages",
            headers={"x-role": "admin"},
            json={"question": "查询区域销售额"},
        )
    return response, audit


def action_principal() -> Principal:
    return Principal(
        role="admin",
        region=None,
        subject="user-42",
        tenant="tenant-1",
        scopes=frozenset({"campaign:review"}),
    )


def awaiting_action() -> ActionRecord:
    return ActionRecord(
        action_id="action-1",
        status=ActionStatus.AWAITING_CONFIRMATION,
        campaign_id="summer-sale",
        recommendation_claim_id="recommendation-1",
        reason="复核活动提前结束",
        owner_tenant="tenant-1",
        created_by_subject="user-42",
        idempotency_key="proposal-key-1",
        version=1,
    )


async def post_action_proposal(
    monkeypatch,
    tmp_path,
    *,
    audit: RecordingAudit,
):
    action = awaiting_action()
    service = ActionService(
        store=ActionStore(tmp_path / "actions.sqlite"),
        gateway=object(),
        authorize=lambda principal, record: bool(
            principal.scopes
            & {"action:read", "action:confirm", "action:cancel", "action:reconcile"}
        ),
    )
    service.store.create_or_get(action)
    runtime = FakeRuntime(
        [
            RuntimeEvent(
                "completed",
                {
                    "answer": "已生成待确认的活动复核建议",
                    "capabilities_used": ["action_proposal"],
                    "action_proposal": action.model_dump(mode="json"),
                },
            )
        ]
    )
    monkeypatch.setattr("app.api.principal_from_request", lambda request: action_principal())
    monkeypatch.setattr(app.state, "runtime", runtime, raising=False)
    monkeypatch.setattr(app.state, "action_service", service, raising=False)
    monkeypatch.setattr(app.state, "audit", audit, raising=False)
    monkeypatch.setattr(
        app.state,
        "cube_capability",
        SimpleNamespace(model_version="cube-v1"),
        raising=False,
    )
    transport = httpx.ASGITransport(app=app)
    async with httpx.AsyncClient(transport=transport, base_url="http://test") as client:
        response = await client.post(
            "/threads/thread-1/messages",
            json={"question": "生成活动复核建议"},
        )
    return response, service, action


@pytest.mark.asyncio
async def test_readyz_probes_cube_with_an_authorization_context(monkeypatch):
    cube_client = ReadinessCubeClient()
    monkeypatch.setattr(
        app.state,
        "cube_capability",
        readiness_capability(cube_client),
        raising=False,
    )
    services = ontology_services()
    monkeypatch.setattr(app.state, "ontology_action_services", services, raising=False)

    transport = httpx.ASGITransport(app=app)
    async with httpx.AsyncClient(transport=transport, base_url="http://test") as client:
        response = await client.get("/readyz")

    assert response.status_code == 200
    assert response.json() == {
        "status": "ready",
        "dependencies": {
            "cube": "ok",
            "ontology": "ok",
            "actions": "ok",
        },
    }
    assert cube_client.calls == 1
    assert len(cube_client.tokens) == 1
    assert services.lifecycle.probe_calls == 1


@pytest.mark.asyncio
async def test_readyz_reports_cube_unavailable_without_leaking_details(monkeypatch):
    cube_client = ReadinessCubeClient(
        CubeClientError("CUBE_NETWORK_ERROR", "sensitive upstream response")
    )
    monkeypatch.setattr(
        app.state,
        "cube_capability",
        readiness_capability(cube_client),
        raising=False,
    )
    services = ontology_services()
    monkeypatch.setattr(app.state, "ontology_action_services", services, raising=False)

    transport = httpx.ASGITransport(app=app)
    async with httpx.AsyncClient(transport=transport, base_url="http://test") as client:
        response = await client.get("/readyz")

    assert response.status_code == 503
    assert response.json() == {
        "status": "not_ready",
        "dependencies": {
            "cube": "unavailable",
            "ontology": "ok",
            "actions": "ok",
        },
    }
    assert "sensitive upstream response" not in response.text


@pytest.mark.asyncio
async def test_readyz_reports_ontology_probe_failure_without_leaking_details(monkeypatch):
    cube_client = ReadinessCubeClient()
    monkeypatch.setattr(
        app.state,
        "cube_capability",
        readiness_capability(cube_client),
        raising=False,
    )
    services = ontology_services(error=RuntimeError("secret DSN and database details"))
    monkeypatch.setattr(app.state, "ontology_action_services", services, raising=False)

    transport = httpx.ASGITransport(app=app)
    async with httpx.AsyncClient(transport=transport, base_url="http://test") as client:
        response = await client.get("/readyz")

    assert response.status_code == 503
    assert response.json() == {
        "status": "not_ready",
        "dependencies": {
            "cube": "ok",
            "ontology": "unavailable",
            "actions": "unavailable",
        },
    }
    assert "secret DSN" not in response.text
    assert services.lifecycle.probe_calls == 1


@pytest.mark.asyncio
async def test_ontology_action_services_have_an_explicit_async_factory_hook():
    expected = ontology_services()
    calls = []

    async def factory(**kwargs):
        calls.append(kwargs)
        return expected

    result = await build_ontology_action_services(
        factory,
        settings="settings",
    )

    assert result is expected
    assert calls == [{"settings": "settings"}]


def test_sse_event_is_valid_and_keeps_chinese_text():
    payload = sse("completed", {"answer": "查询完成"})
    assert payload.startswith("event: completed\n")
    assert "查询完成" in payload
    assert payload.endswith("\n\n")


def test_runtime_event_adapter_keeps_only_public_fields_and_server_ids():
    payload = event_to_sse(
        RuntimeEvent(
            kind="text_delta",
            payload={
                "text": "片段",
                "run_id": "untrusted-run",
                "thread_id": "untrusted-thread",
                "internal_debug": "must-not-leak",
            },
        ),
        run_id="run-1",
        thread_id="thread-1",
    )

    assert parse_sse(payload) == [
        (
            "text_delta",
            {"run_id": "run-1", "thread_id": "thread-1", "text": "片段"},
        )
    ]


@pytest.mark.asyncio
async def test_api_streams_runtime_events_and_deduplicates_answer_card_artifacts(monkeypatch):
    evidence_pack = {
        "intent": "metric_lookup",
        "row_count": 2,
        "result_sets": [
            {
                "query_id": "main",
                "purpose": "区域销售额",
                "rows": [
                    {"sales.region": "华东", "sales.net_revenue": "200"},
                    {"sales.region": "华南", "sales.net_revenue": "100"},
                ],
                "row_count": 2,
            }
        ],
    }
    completed = {
        "question": "查询区域销售额",
        "analysis_status": "partial",
        "capabilities_used": ["cube_query"],
        "answer": "华东销售额最高",
        "evidence_pack": evidence_pack,
        "evidence": {"row_count": 2},
        "semantic_context": {"measure": "net_revenue"},
        "needs_clarification": False,
        "cube_query": {"measures": ["sales.net_revenue"], "dimensions": ["sales.region"]},
        "cube_queries": [
            {
                "name": "main",
                "query": {"measures": ["sales.net_revenue"], "dimensions": ["sales.region"]},
            }
        ],
    }
    runtime = FakeRuntime(
        [
            RuntimeEvent("status", {"message": "正在执行查询"}),
            RuntimeEvent(
                "trace",
                {"step": {"id": "agent", "status": "completed", "summary": "Agent 已调用工具"}},
            ),
            RuntimeEvent("text_delta", {"text": "华东销售"}),
            RuntimeEvent("text_delta", {"text": "额最高"}),
            RuntimeEvent("evidence", {"evidence_pack": evidence_pack}),
            RuntimeEvent("completed", completed),
        ]
    )

    response, audit = await post_with_runtime(monkeypatch, runtime)

    assert response.status_code == 200
    events = parse_sse(response.text)
    assert [data["text"] for name, data in events if name == "text_delta"] == [
        "华东销售",
        "额最高",
    ]
    assert [name for name, _ in events][-1] == "completed", response.text
    assert all(data["run_id"].startswith("run_") for _, data in events)
    assert all(data["thread_id"] == "thread-1" for _, data in events)

    evidence_events = [data["evidence"] for name, data in events if name == "evidence"]
    run_id = events[0][1]["run_id"]
    assert [item["id"] for item in evidence_events] == [
        f"{run_id}:cube:main",
        f"{run_id}:cube:main:row:0",
        f"{run_id}:cube:main:row:1",
    ]
    assert len({item["id"] for item in evidence_events}) == len(evidence_events)
    assert evidence_events[0]["query"] == {"measures": ["sales.net_revenue"], "dimensions": ["sales.region"]}
    visualization_events = [
        data["visualization"] for name, data in events if name == "visualization"
    ]
    assert len(visualization_events) == 1
    assert visualization_events[0]["source_refs"] == [f"{run_id}:cube:main"]

    completed_payload = events[-1][1]
    assert completed_payload["answer"] == "华东销售额最高"
    assert completed_payload["needs_clarification"] is False
    assert completed_payload["answer_card"]["text"] == "华东销售额最高"
    assert completed_payload["answer_card"]["analysis_status"] == "partial"
    assert completed_payload["answer_card"]["evidence"][0]["query"] == {
        "measures": ["sales.net_revenue"], "dimensions": ["sales.region"]
    }
    assert runtime.calls == [
        (
            "查询区域销售额",
            "thread-1",
            {
                "role": "admin",
                "region": None,
                "subject": None,
                "tenant": None,
                "scopes": [],
            },
        )
    ]
    assert audit.records[0]["capabilities_used"] == ["cube_query"]
    assert audit.records[0]["principal_subject"] is None
    assert audit.records[0]["principal_tenant"] is None
    assert audit.records[0]["error_code"] is None


@pytest.mark.asyncio
async def test_completed_stream_exposes_safe_action_proposal_and_projects_initial_transition(
    monkeypatch,
    tmp_path,
):
    audit = RecordingAudit()

    response, service, action = await post_action_proposal(
        monkeypatch,
        tmp_path,
        audit=audit,
    )

    events = parse_sse(response.text)
    assert [name for name, _ in events][-1] == "completed"
    proposal = events[-1][1]["action_proposal"]
    assert proposal == {
        "action_id": "action-1",
        "action_type": "campaign_review",
        "status": "awaiting_confirmation",
        "campaign_id": "summer-sale",
        "recommendation_claim_id": "recommendation-1",
        "reason": "复核活动提前结束",
        "version": 1,
    }
    assert "owner_tenant" not in proposal
    assert "created_by_subject" not in proposal
    assert "idempotency_key" not in proposal
    assert service.store.list_unprojected_transitions(action.action_id) == []
    assert [
        (item["from_status"], item["to_status"], item["version"]) for item in audit.transitions
    ] == [(None, "awaiting_confirmation", 1)]


@pytest.mark.asyncio
async def test_initial_projection_failure_keeps_proposal_and_retry_is_idempotent(
    monkeypatch,
    tmp_path,
):
    audit = RecordingAudit(fail_transition_once=True)

    failed, service, action = await post_action_proposal(
        monkeypatch,
        tmp_path,
        audit=audit,
    )

    failed_events = parse_sse(failed.text)
    assert [name for name, _ in failed_events][-1] == "failed"
    assert failed_events[-1][1]["message"] == "请求处理失败，请稍后重试。"
    assert "sensitive audit backend failure" not in failed.text
    assert service.store.get(action.action_id) == action
    assert len(service.store.list_unprojected_transitions(action.action_id)) == 1

    retried, _, _ = await post_action_proposal(
        monkeypatch,
        tmp_path,
        audit=audit,
    )

    assert [name for name, _ in parse_sse(retried.text)][-1] == "completed"
    assert service.store.list_unprojected_transitions(action.action_id) == []
    assert [item["to_status"] for item in audit.transitions] == ["awaiting_confirmation"]


@pytest.mark.asyncio
async def test_api_forwards_failed_as_the_terminal_event(monkeypatch):
    runtime = FakeRuntime(
        [
            RuntimeEvent("status", {"message": "正在执行"}),
            RuntimeEvent(
                "failed",
                {"code": "RUNTIME_ERROR", "message": "运行时发生错误，请稍后重试。"},
            ),
        ]
    )

    response, audit = await post_with_runtime(monkeypatch, runtime)

    events = parse_sse(response.text)
    assert [name for name, _ in events] == ["status", "failed"]
    assert events[-1][1]["code"] == "RUNTIME_ERROR"
    assert events[-1][1]["message"] == "运行时发生错误，请稍后重试。"
    assert audit.records[0]["error_code"] == "RUNTIME_ERROR"


@pytest.mark.asyncio
async def test_api_hides_unhandled_runtime_exception(monkeypatch):
    class BrokenRuntime:
        async def run_turn(self, question, thread_id, principal):
            yield RuntimeEvent("status", {"message": "正在执行"})
            raise RuntimeError("database password is internal-secret")

    response, audit = await post_with_runtime(monkeypatch, BrokenRuntime())

    events = parse_sse(response.text)
    assert [name for name, _ in events] == ["status", "failed"]
    assert events[-1][1]["code"] == "AGENT_ERROR"
    assert events[-1][1]["message"] == "请求处理失败，请稍后重试。"
    assert "internal-secret" not in response.text
    assert audit.records[0]["error_code"] == "AGENT_ERROR"
