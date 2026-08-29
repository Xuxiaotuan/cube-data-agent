import json
from contextlib import contextmanager
from types import SimpleNamespace

import httpx
import pytest

from app.agent.agentscope_events import event_to_sse
from app.agent.agentscope_runtime import RuntimeEvent
from app.api import app, sse
from app.cube.client import CubeClientError


def parse_sse(payload: str) -> list[tuple[str, dict]]:
    events = []
    for block in payload.strip().split("\n\n"):
        lines = block.splitlines()
        name = next(line.removeprefix("event: ") for line in lines if line.startswith("event: "))
        data = next(line.removeprefix("data: ") for line in lines if line.startswith("data: "))
        events.append((name, json.loads(data)))
    return events


class RecordingAudit:
    def __init__(self):
        self.records = []

    def record(self, **record):
        self.records.append(record)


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


@pytest.mark.asyncio
async def test_readyz_probes_cube_with_an_authorization_context(monkeypatch):
    cube_client = ReadinessCubeClient()
    monkeypatch.setattr(
        app.state,
        "cube_capability",
        readiness_capability(cube_client),
        raising=False,
    )

    transport = httpx.ASGITransport(app=app)
    async with httpx.AsyncClient(transport=transport, base_url="http://test") as client:
        response = await client.get("/readyz")

    assert response.status_code == 200
    assert response.json() == {"status": "ready", "dependencies": {"cube": "ok"}}
    assert cube_client.calls == 1
    assert len(cube_client.tokens) == 1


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

    transport = httpx.ASGITransport(app=app)
    async with httpx.AsyncClient(transport=transport, base_url="http://test") as client:
        response = await client.get("/readyz")

    assert response.status_code == 503
    assert response.json() == {
        "status": "not_ready",
        "dependencies": {"cube": "unavailable"},
    }
    assert "sensitive upstream response" not in response.text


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
                    {"region": "华东", "net_revenue": "200"},
                    {"region": "华南", "net_revenue": "100"},
                ],
                "row_count": 2,
            }
        ],
    }
    completed = {
        "question": "查询区域销售额",
        "capabilities_used": ["cube_query"],
        "answer": "华东销售额最高",
        "evidence_pack": evidence_pack,
        "evidence": {"row_count": 2},
        "semantic_context": {"measure": "net_revenue"},
        "needs_clarification": False,
        "cube_query": {"measures": ["sales.net_revenue"]},
        "cube_queries": [
            {
                "name": "main",
                "query": {"measures": ["sales.net_revenue"]},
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
    assert [item["id"] for item in evidence_events] == ["main", "main:row:0", "main:row:1"]
    assert len({item["id"] for item in evidence_events}) == len(evidence_events)
    assert evidence_events[0]["query"] == {"measures": ["sales.net_revenue"]}
    visualization_events = [
        data["visualization"] for name, data in events if name == "visualization"
    ]
    assert len(visualization_events) == 1
    assert visualization_events[0]["source_refs"] == ["main"]

    completed_payload = events[-1][1]
    assert completed_payload["answer"] == "华东销售额最高"
    assert completed_payload["needs_clarification"] is False
    assert completed_payload["answer_card"]["text"] == "华东销售额最高"
    assert completed_payload["answer_card"]["evidence"][0]["query"] == {
        "measures": ["sales.net_revenue"]
    }
    assert runtime.calls == [
        (
            "查询区域销售额",
            "thread-1",
            {"role": "admin", "region": None},
        )
    ]
    assert audit.records[0]["capabilities_used"] == ["cube_query"]
    assert audit.records[0]["error_code"] is None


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
