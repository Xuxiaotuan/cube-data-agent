from __future__ import annotations

from types import SimpleNamespace

import httpx
import pytest

from app.actions.contracts import ActionRecord, ActionStatus
from app.actions.service import ActionService
from app.actions.store import ActionStore
from app.api import app
from app.auth import Principal


class RecordingGateway:
    def __init__(self):
        self.executions = []
        self.remote_result = SimpleNamespace(status="unknown", external_action_id=None)

    async def execute_campaign_review(self, **kwargs):
        self.executions.append(kwargs)
        return "remote-review-1"

    async def get_campaign_review_result(self, **kwargs):
        return self.remote_result


class RecordingAudit:
    def __init__(self, *, fail_once: bool = False):
        self.transitions = []
        self.fail_once = fail_once
        self._seen = set()

    def record_action_transition(self, **payload):
        if self.fail_once:
            self.fail_once = False
            raise RuntimeError("sensitive audit disk failure")
        if payload["transition_id"] in self._seen:
            return
        self._seen.add(payload["transition_id"])
        self.transitions.append(payload)


def principal(*scopes: str, subject: str | None = "user-42") -> Principal:
    return Principal(
        role="admin",
        region=None,
        subject=subject,
        tenant="tenant-1",
        scopes=frozenset(scopes),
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


def action_service(tmp_path, *, authorize=None):
    gateway = RecordingGateway()
    service = ActionService(
        store=ActionStore(tmp_path / "actions.sqlite"),
        gateway=gateway,
        authorize=authorize or (lambda request_principal, action: True),
    )
    action = awaiting_action()
    service.store.create_or_get(action)
    return service, gateway, action


async def request(
    monkeypatch,
    method: str,
    path: str,
    *,
    request_principal: Principal,
    body: dict | None = None,
    bearer: bool = True,
):
    monkeypatch.setattr(
        "app.api.principal_from_request",
        lambda incoming: request_principal,
    )
    headers = {"authorization": "Bearer verified-token"} if bearer else {}
    transport = httpx.ASGITransport(app=app)
    async with httpx.AsyncClient(transport=transport, base_url="http://test") as client:
        return await client.request(method, path, headers=headers, json=body)


@pytest.fixture
def action_app_state(monkeypatch, tmp_path):
    service, gateway, action = action_service(tmp_path)
    audit = RecordingAudit()
    monkeypatch.setattr(app.state, "action_service", service, raising=False)
    monkeypatch.setattr(app.state, "audit", audit, raising=False)
    return service, gateway, action, audit


@pytest.mark.asyncio
async def test_action_api_returns_503_when_service_is_not_configured(monkeypatch):
    monkeypatch.delattr(app.state, "action_service", raising=False)

    response = await request(
        monkeypatch,
        "GET",
        "/actions/action-1",
        request_principal=principal("action:read"),
    )

    assert response.status_code == 503
    assert response.json() == {"detail": "action service unavailable"}


@pytest.mark.asyncio
async def test_get_action_requires_verified_subject_and_read_scope(
    monkeypatch,
    action_app_state,
):
    _, _, action, _ = action_app_state

    response = await request(
        monkeypatch,
        "GET",
        f"/actions/{action.action_id}",
        request_principal=principal("action:read"),
    )

    assert response.status_code == 200
    assert response.json() == {
        "action_id": "action-1",
        "action_type": "campaign_review",
        "status": "awaiting_confirmation",
        "campaign_id": "summer-sale",
        "recommendation_claim_id": "recommendation-1",
        "reason": "复核活动提前结束",
        "version": 1,
    }


@pytest.mark.asyncio
async def test_unverified_unauthorized_and_missing_actions_share_safe_404(
    monkeypatch,
    action_app_state,
):
    _, _, action, _ = action_app_state
    responses = [
        await request(
            monkeypatch,
            "GET",
            f"/actions/{action.action_id}",
            request_principal=principal("action:read"),
            bearer=False,
        ),
        await request(
            monkeypatch,
            "GET",
            f"/actions/{action.action_id}",
            request_principal=principal(),
        ),
        await request(
            monkeypatch,
            "GET",
            "/actions/missing-action",
            request_principal=principal("action:read"),
        ),
        await request(
            monkeypatch,
            "GET",
            f"/actions/{action.action_id}",
            request_principal=Principal(
                role="admin",
                region=None,
                subject="user-42",
                tenant="tenant-2",
                scopes=frozenset({"action:read"}),
            ),
        ),
    ]

    assert [(item.status_code, item.json()) for item in responses] == [
        (404, {"detail": "action unavailable"}),
        (404, {"detail": "action unavailable"}),
        (404, {"detail": "action unavailable"}),
        (404, {"detail": "action unavailable"}),
    ]


@pytest.mark.asyncio
async def test_confirm_action_audits_only_allowlisted_transition_fields(
    monkeypatch,
    action_app_state,
):
    _, gateway, action, audit = action_app_state
    request_principal = principal("action:confirm")

    response = await request(
        monkeypatch,
        "POST",
        f"/actions/{action.action_id}/confirm",
        request_principal=request_principal,
        body={"expected_version": 1},
    )

    assert response.status_code == 200
    assert response.json() == {
        "outcome": "succeeded",
        "action": {
            "action_id": "action-1",
            "action_type": "campaign_review",
            "status": "succeeded",
            "campaign_id": "summer-sale",
            "recommendation_claim_id": "recommendation-1",
            "reason": "复核活动提前结束",
            "version": 4,
        },
    }
    assert response.headers["x-run-id"].startswith("action_run_")
    assert gateway.executions[0]["principal"] == request_principal
    assert [
        (item["from_status"], item["to_status"], item["version"])
        for item in audit.transitions
    ] == [
        (None, "awaiting_confirmation", 1),
        ("awaiting_confirmation", "approved", 2),
        ("approved", "executing", 3),
        ("executing", "succeeded", 4),
    ]
    assert {item["principal_tenant"] for item in audit.transitions} == {"tenant-1"}
    assert all(item["run_id"] == response.headers["x-run-id"] for item in audit.transitions)
    assert all(set(item) == {
        "transition_id",
        "run_id",
        "action_id",
        "action_type",
        "from_status",
        "to_status",
        "principal_subject",
        "principal_tenant",
        "version",
    } for item in audit.transitions)

    duplicate = await request(
        monkeypatch,
        "POST",
        f"/actions/{action.action_id}/confirm",
        request_principal=request_principal,
        body={"expected_version": 1},
    )

    assert duplicate.status_code == 200
    assert len(audit.transitions) == 4


@pytest.mark.asyncio
async def test_cancel_and_reconcile_have_independent_scopes_and_audit(
    monkeypatch,
    tmp_path,
):
    service, gateway, action = action_service(tmp_path)
    audit = RecordingAudit()
    monkeypatch.setattr(app.state, "action_service", service, raising=False)
    monkeypatch.setattr(app.state, "audit", audit, raising=False)

    forbidden = await request(
        monkeypatch,
        "POST",
        f"/actions/{action.action_id}/cancel",
        request_principal=principal("action:reconcile"),
        body={"expected_version": 1},
    )
    cancelled = await request(
        monkeypatch,
        "POST",
        f"/actions/{action.action_id}/cancel",
        request_principal=principal("action:cancel"),
        body={"expected_version": 1},
    )

    assert forbidden.status_code == 404
    assert cancelled.status_code == 200
    assert cancelled.json() == {
        "action_id": "action-1",
        "action_type": "campaign_review",
        "status": "cancelled",
        "campaign_id": "summer-sale",
        "recommendation_claim_id": "recommendation-1",
        "reason": "复核活动提前结束",
        "version": 2,
    }

    second_service, gateway, second = action_service(tmp_path / "second")
    approved = second.model_copy(
        update={
            "status": ActionStatus.APPROVED,
            "confirmed_by": "user-42",
            "confirmed_from_version": 1,
            "version": 2,
        }
    )
    assert second_service.store.replace(approved, expected_version=1)
    gateway.remote_result = SimpleNamespace(
        status="succeeded",
        external_action_id="remote-review-2",
    )
    monkeypatch.setattr(app.state, "action_service", second_service, raising=False)

    reconciled = await request(
        monkeypatch,
        "POST",
        f"/actions/{second.action_id}/reconcile",
        request_principal=principal("action:reconcile"),
        body={"expected_version": 2},
    )

    assert reconciled.status_code == 200
    assert reconciled.json() == {
        "outcome": "succeeded",
        "action": {
            "action_id": "action-1",
            "action_type": "campaign_review",
            "status": "succeeded",
            "campaign_id": "summer-sale",
            "recommendation_claim_id": "recommendation-1",
            "reason": "复核活动提前结束",
            "version": 3,
        },
    }
    assert [item["to_status"] for item in audit.transitions] == [
        "awaiting_confirmation",
        "cancelled",
        "awaiting_confirmation",
        "approved",
        "succeeded",
    ]


@pytest.mark.asyncio
async def test_stale_and_invalid_transition_are_safe_conflicts(
    monkeypatch,
    action_app_state,
):
    _, _, action, audit = action_app_state

    stale = await request(
        monkeypatch,
        "POST",
        f"/actions/{action.action_id}/confirm",
        request_principal=principal("action:confirm"),
        body={"expected_version": 99},
    )
    invalid = await request(
        monkeypatch,
        "POST",
        f"/actions/{action.action_id}/reconcile",
        request_principal=principal("action:reconcile"),
        body={"expected_version": 1},
    )

    assert stale.status_code == invalid.status_code == 409
    assert stale.json() == invalid.json() == {"detail": "action conflict"}
    assert audit.transitions == []


@pytest.mark.asyncio
async def test_command_fails_before_transition_when_audit_service_is_missing(
    monkeypatch,
    action_app_state,
):
    service, _, action, _ = action_app_state
    monkeypatch.delattr(app.state, "audit", raising=False)
    request_principal = principal("action:confirm")

    response = await request(
        monkeypatch,
        "POST",
        f"/actions/{action.action_id}/confirm",
        request_principal=request_principal,
        body={"expected_version": 1},
    )

    assert response.status_code == 503
    assert response.json() == {"detail": "audit service unavailable"}
    assert service.get(action.action_id, principal=request_principal).status is (
        ActionStatus.AWAITING_CONFIRMATION
    )


@pytest.mark.asyncio
async def test_audit_failure_leaves_durable_outbox_and_retry_projects_without_fake_transition(
    monkeypatch,
    tmp_path,
):
    service, _, action = action_service(tmp_path)
    audit = RecordingAudit(fail_once=True)
    monkeypatch.setattr(app.state, "action_service", service, raising=False)
    monkeypatch.setattr(app.state, "audit", audit, raising=False)
    request_principal = principal("action:confirm")

    failed_projection = await request(
        monkeypatch,
        "POST",
        f"/actions/{action.action_id}/confirm",
        request_principal=request_principal,
        body={"expected_version": 1},
    )

    assert failed_projection.status_code == 500
    assert failed_projection.json() == {"detail": "action audit failed"}
    assert "sensitive audit disk failure" not in failed_projection.text
    assert service.get(action.action_id, principal=request_principal).status is (
        ActionStatus.SUCCEEDED
    )
    assert len(service.store.list_unprojected_transitions(action.action_id)) == 4

    retry = await request(
        monkeypatch,
        "POST",
        f"/actions/{action.action_id}/confirm",
        request_principal=request_principal,
        body={"expected_version": 1},
    )

    assert retry.status_code == 200
    assert service.store.list_unprojected_transitions(action.action_id) == []
    assert [item["to_status"] for item in audit.transitions] == [
        "awaiting_confirmation",
        "approved",
        "executing",
        "succeeded",
    ]
    assert len({item["transition_id"] for item in audit.transitions}) == 4
