import asyncio
import json
import sqlite3
from concurrent.futures import ThreadPoolExecutor
from datetime import date, datetime, time, timedelta, timezone
from threading import Barrier, Lock
from types import SimpleNamespace
from urllib.parse import quote

import pytest
from pydantic import ValidationError

from app.actions.contracts import ActionCommandResult, ActionRecord, ActionStatus
from app.actions.service import (
    ActionAccessError,
    ActionService,
    IdempotencyConflictError,
    InvalidActionTransitionError,
    InvalidRecommendationError,
    MissingSubjectError,
)
from app.actions.store import ActionStore
from app.auth import Principal
from app.cube.contracts import EvidencePack, ResultEvidence
from app.evidence.composer import compose_hybrid_evidence
from app.evidence.contracts import Claim, HybridEvidencePack
from app.ontology.contracts import (
    CampaignEndedEarlyEvent,
    CampaignObject,
    DimensionBinding,
    OntologyLink,
    RegionObject,
)
from app.ontology.gateway import (
    DefinitiveOntologyActionError,
    UncertainOntologyActionError,
)


def principal(
    *,
    subject: str | None = "user-42",
    tenant: str | None = "tenant-1",
) -> Principal:
    return Principal(
        role="admin",
        region=None,
        subject=subject,
        tenant=tenant,
        scopes=frozenset({"campaign:review"}),
    )


def valid_hybrid_pack() -> HybridEvidencePack:
    cube_evidence = EvidencePack(
        intent="breakdown",
        query_summary={
            "query": {
                "filters": [
                    {
                        "member": "sales.region",
                        "operator": "equals",
                        "values": ["华南"],
                    }
                ]
            }
        },
        row_count=1,
        result_sets=[
            ResultEvidence(
                query_id="sales-july",
                purpose="South China sales in July 2026",
                columns=["sales.region", "sales.net_revenue"],
                rows=[{"sales.region": "华南", "sales.net_revenue": "151528.00"}],
                row_count=1,
            )
        ],
        time_range=["2026-07-01", "2026-07-31"],
    )
    region = RegionObject(
        object_type="region",
        object_id="cn-south",
        name="华南",
        valid_from=date(2020, 1, 1),
        valid_to=None,
    )
    campaign = CampaignObject(
        object_type="campaign",
        object_id="summer-sale",
        name="夏季促销",
        valid_from=date(2026, 7, 1),
        valid_to=date(2026, 7, 31),
    )
    link = OntologyLink(
        link_id="campaign-region",
        link_type="campaign_active_in_region",
        source_object_id=campaign.object_id,
        target_object_id=region.object_id,
        valid_from=date(2026, 7, 1),
        valid_to=date(2026, 7, 31),
    )
    occurred_on = date(2026, 7, 20)
    event = CampaignEndedEarlyEvent(
        event_id="campaign-ended-early",
        event_type="campaign_ended_early",
        campaign_id=campaign.object_id,
        occurred_at=datetime.combine(occurred_on, time(hour=12), tzinfo=timezone.utc),
        planned_end_on=occurred_on + timedelta(days=10),
        actual_end_on=occurred_on,
        valid_from=occurred_on,
        valid_to=occurred_on,
    )
    binding = DimensionBinding(
        binding_id="south-china-sales-region",
        object_id=region.object_id,
        object_type="region",
        cube_member_id="sales.region",
        cube_filter_value="华南",
        valid_from=date(2020, 1, 1),
        valid_to=None,
    )
    association = Claim(
        id="association-1",
        type="association",
        relationship_kind="temporal_dimension_association",
        evidence_refs=[
            "cube:sales-july:row:0",
            "ontology:object:cn-south",
            "ontology:event:campaign-ended-early",
        ],
    )
    hypothesis = Claim(
        id="hypothesis-1",
        type="hypothesis",
        statement="活动提前结束可能影响了销售表现。",
        evidence_refs=["ontology:event:campaign-ended-early"],
        depends_on_claim_ids=[association.id],
        requires_confirmation=True,
    )
    recommendation = Claim(
        id="recommendation-1",
        type="recommendation",
        statement="复核华南活动提前结束情况。",
        depends_on_claim_ids=[hypothesis.id],
    )
    return compose_hybrid_evidence(
        cube_evidence=cube_evidence,
        ontology_objects=[region, campaign],
        ontology_links=[link],
        ontology_events=[event],
        dimension_bindings=[binding],
        claims=[association, hypothesis, recommendation],
    )


def recompose_pack(
    pack: HybridEvidencePack,
    *,
    claims=None,
    events=None,
) -> HybridEvidencePack:
    return compose_hybrid_evidence(
        cube_evidence=pack.cube_evidence,
        ontology_objects=list(pack.ontology_objects),
        ontology_links=list(pack.ontology_links),
        ontology_events=list(events or pack.ontology_events),
        dimension_bindings=list(pack.dimension_bindings),
        claims=list(claims or pack.claims),
    )


class RecordingOntologyGateway:
    def __init__(self, *, execute_error: Exception | None = None):
        self.execute_error = execute_error
        self.executions: list[dict[str, object]] = []
        self.lookups: list[dict[str, object]] = []
        self.remote_results: dict[str, object] = {}
        self._lock = Lock()

    async def execute_campaign_review(self, *, campaign_id, reason, idempotency_key, principal):
        with self._lock:
            self.executions.append(
                {
                    "campaign_id": campaign_id,
                    "reason": reason,
                    "idempotency_key": idempotency_key,
                    "principal": principal,
                }
            )
        if self.execute_error is not None:
            raise self.execute_error
        return "review-1"

    async def get_campaign_review_result(self, *, idempotency_key, principal):
        with self._lock:
            self.lookups.append({"idempotency_key": idempotency_key, "principal": principal})
        return self.remote_results.get(
            idempotency_key,
            SimpleNamespace(status="unknown", external_action_id=None),
        )


def service(tmp_path, gateway=None, authorize=None):
    return ActionService(
        store=ActionStore(tmp_path / "actions.sqlite"),
        gateway=gateway or RecordingOntologyGateway(),
        authorize=authorize or (lambda principal, action: True),
    )


def propose(action_service: ActionService, *, key: str = "proposal-key-1"):
    return action_service.propose(
        evidence_pack=valid_hybrid_pack(),
        recommendation_claim_id="recommendation-1",
        principal=principal(),
        idempotency_key=key,
    )


def test_proposal_requires_a_validated_recommendation_from_the_pack(tmp_path):
    action_service = service(tmp_path)
    pack = valid_hybrid_pack()

    with pytest.raises(InvalidRecommendationError):
        action_service.propose(
            evidence_pack=pack,
            recommendation_claim_id="association-1",
            principal=principal(),
            idempotency_key="proposal-key-1",
        )

    invalid_recommendation = Claim(
        id="recommendation-invalid",
        type="recommendation",
        statement="没有有效依赖的建议。",
        depends_on_claim_ids=["missing"],
    )
    invalid_pack = pack.model_copy(update={"claims": [invalid_recommendation]})
    with pytest.raises(ValueError, match="earlier supported claim"):
        action_service.propose(
            evidence_pack=invalid_pack,
            recommendation_claim_id=invalid_recommendation.id,
            principal=principal(),
            idempotency_key="proposal-key-2",
        )


def test_proposal_derives_exactly_one_campaign_from_association_event(tmp_path):
    action_service = service(tmp_path)
    pack = valid_hybrid_pack()
    association, hypothesis, recommendation = pack.claims
    association_without_event = association.model_copy(
        update={
            "evidence_refs": (
                "cube:sales-july:row:0",
                "ontology:object:cn-south",
            )
        }
    )
    no_event_reference_pack = recompose_pack(
        pack,
        claims=[association_without_event, hypothesis, recommendation],
    )

    with pytest.raises(InvalidRecommendationError, match="exactly one campaign event"):
        action_service.propose(
            evidence_pack=no_event_reference_pack,
            recommendation_claim_id=recommendation.id,
            principal=principal(),
            idempotency_key="no-event-key",
        )

    second_event = pack.ontology_events[0].model_copy(update={"event_id": "campaign-ended-early-2"})
    association_with_two_events = association.model_copy(
        update={
            "evidence_refs": association.evidence_refs + ("ontology:event:campaign-ended-early-2",)
        }
    )
    multiple_events_pack = recompose_pack(
        pack,
        claims=[association_with_two_events, hypothesis, recommendation],
        events=[pack.ontology_events[0], second_event],
    )
    with pytest.raises(InvalidRecommendationError, match="exactly one campaign event"):
        action_service.propose(
            evidence_pack=multiple_events_pack,
            recommendation_claim_id=recommendation.id,
            principal=principal(),
            idempotency_key="multiple-event-key",
        )

    action = propose(action_service)
    assert action.campaign_id == "summer-sale"


def test_proposal_decodes_quoted_event_reference_component(tmp_path):
    action_service = service(tmp_path)
    pack = valid_hybrid_pack()
    association, hypothesis, recommendation = pack.claims
    event_id = "campaign:ended/early"
    event = pack.ontology_events[0].model_copy(update={"event_id": event_id})
    association = association.model_copy(
        update={
            "evidence_refs": (
                "cube:sales-july:row:0",
                "ontology:object:cn-south",
                f"ontology:event:{quote(event_id, safe='')}",
            )
        }
    )
    hypothesis = hypothesis.model_copy(
        update={"evidence_refs": (f"ontology:event:{quote(event_id, safe='')}",)}
    )
    encoded_event_pack = recompose_pack(
        pack,
        claims=[association, hypothesis, recommendation],
        events=[event],
    )

    action = action_service.propose(
        evidence_pack=encoded_event_pack,
        recommendation_claim_id=recommendation.id,
        principal=principal(),
        idempotency_key="encoded-event-key",
    )

    assert action.campaign_id == "summer-sale"


@pytest.mark.parametrize(
    ("updates", "field"),
    [
        ({"action_id": ""}, "action_id"),
        ({"reason": "   "}, "reason"),
        ({"idempotency_key": ""}, "idempotency_key"),
        ({"version": 0}, "version"),
    ],
)
def test_action_record_rejects_blank_strings_and_nonpositive_version(updates, field):
    payload = {
        "action_id": "action-1",
        "status": "awaiting_confirmation",
        "campaign_id": "summer-sale",
        "recommendation_claim_id": "recommendation-1",
        "reason": "复核活动",
        "owner_tenant": "tenant-1",
        "created_by_subject": "user-42",
        "idempotency_key": "proposal-key",
        "version": 1,
    }
    payload.update(updates)

    with pytest.raises(ValidationError, match=field):
        ActionRecord.model_validate(payload)


def action_payload(**updates):
    payload = {
        "action_id": "action-1",
        "status": "awaiting_confirmation",
        "campaign_id": "summer-sale",
        "recommendation_claim_id": "recommendation-1",
        "reason": "复核活动",
        "owner_tenant": "tenant-1",
        "created_by_subject": "user-42",
        "idempotency_key": "proposal-key",
        "version": 1,
    }
    payload.update(updates)
    return payload


@pytest.mark.parametrize(
    "payload",
    [
        action_payload(status="succeeded", confirmed_by="user", confirmed_from_version=1),
        action_payload(
            status="succeeded",
            confirmed_by="user",
            confirmed_from_version=1,
            external_action_id="remote-1",
            failure_code="must-not-exist",
        ),
        action_payload(status="failed", confirmed_by="user", confirmed_from_version=1),
        action_payload(
            status="failed",
            confirmed_by="user",
            confirmed_from_version=1,
            failure_code="rejected",
            external_action_id="must-not-exist",
        ),
        action_payload(confirmed_by="user", confirmed_from_version=1),
        action_payload(cancelled_by="user", cancelled_from_version=1),
        action_payload(external_action_id="must-not-exist"),
        action_payload(failure_code="must-not-exist"),
        action_payload(status="cancelled"),
        action_payload(status="cancelled", cancelled_by="user"),
        action_payload(
            status="cancelled",
            cancelled_by="user",
            cancelled_from_version=1,
            confirmed_by="user",
            confirmed_from_version=1,
        ),
        action_payload(
            status="cancelled",
            cancelled_by="user",
            cancelled_from_version=1,
            external_action_id="must-not-exist",
        ),
        action_payload(
            status="cancelled",
            cancelled_by="user",
            cancelled_from_version=1,
            failure_code="must-not-exist",
        ),
        action_payload(status="approved"),
        action_payload(status="executing", confirmed_by="user"),
        action_payload(
            status="approved",
            confirmed_by="user",
            confirmed_from_version=1,
            cancelled_by="other",
            cancelled_from_version=1,
        ),
        action_payload(
            status="executing",
            confirmed_by="user",
            confirmed_from_version=1,
            external_action_id="must-not-exist",
        ),
        action_payload(
            status="succeeded",
            external_action_id="remote-1",
        ),
    ],
)
def test_action_record_rejects_cross_field_state_violations(payload):
    with pytest.raises(ValidationError, match="action state fields"):
        ActionRecord.model_validate(payload)


@pytest.mark.parametrize(
    ("outcome", "action"),
    [
        (
            "failed",
            ActionRecord.model_validate(
                action_payload(
                    status="succeeded",
                    confirmed_by="user",
                    confirmed_from_version=1,
                    external_action_id="remote-1",
                )
            ),
        ),
        (
            "succeeded",
            ActionRecord.model_validate(
                action_payload(
                    status="failed",
                    confirmed_by="user",
                    confirmed_from_version=1,
                    failure_code="rejected",
                )
            ),
        ),
        (
            "reconciliation_required",
            ActionRecord.model_validate(
                action_payload(
                    status="succeeded",
                    confirmed_by="user",
                    confirmed_from_version=1,
                    external_action_id="remote-1",
                )
            ),
        ),
    ],
)
def test_action_command_result_rejects_outcome_status_mismatch(outcome, action):
    with pytest.raises(ValidationError, match="outcome must match action status"):
        ActionCommandResult(outcome=outcome, action=action)


def test_store_rejects_invalid_action_state_during_recovery(tmp_path):
    store = ActionStore(tmp_path / "actions.sqlite")
    payload = action_payload(external_action_id="impossible-before-confirmation")
    with sqlite3.connect(store.path) as conn:
        conn.execute(
            """INSERT INTO campaign_review_actions
            (action_id, owner_tenant, idempotency_key, version, record_json)
            VALUES (?, ?, ?, ?, ?)""",
            (
                payload["action_id"],
                payload["owner_tenant"],
                payload["idempotency_key"],
                1,
                json.dumps(payload),
            ),
        )

    with pytest.raises(ValidationError, match="action state fields"):
        store.get(payload["action_id"])


def test_duplicate_proposal_idempotency_key_returns_the_same_record(tmp_path):
    action_service = service(tmp_path)

    first = propose(action_service, key="stable-proposal-key")
    duplicate = propose(action_service, key="stable-proposal-key")

    assert duplicate == first
    assert (
        action_service.store.get_by_idempotency_key(
            "stable-proposal-key",
            owner_tenant="tenant-1",
        )
        == first
    )


def test_same_tenant_idempotency_key_rejects_a_different_proposal(tmp_path):
    action_service = service(tmp_path)
    propose(action_service, key="stable-proposal-key")

    with pytest.raises(IdempotencyConflictError, match="another proposal"):
        action_service.propose(
            evidence_pack=valid_hybrid_pack(),
            recommendation_claim_id="recommendation-1",
            principal=principal(subject="user-84"),
            idempotency_key="stable-proposal-key",
        )


def test_different_tenants_can_reuse_the_same_idempotency_key(tmp_path):
    store = ActionStore(tmp_path / "actions.sqlite")
    tenant_one = ActionRecord.model_validate(action_payload(idempotency_key="shared-key"))
    tenant_two = ActionRecord.model_validate(
        action_payload(
            action_id="action-2",
            owner_tenant="tenant-2",
            created_by_subject="user-84",
            idempotency_key="shared-key",
        )
    )

    assert store.create_or_get(tenant_one) == tenant_one
    assert store.create_or_get(tenant_two) == tenant_two
    assert store.get_by_idempotency_key("shared-key", owner_tenant="tenant-1") == tenant_one
    assert store.get_by_idempotency_key("shared-key", owner_tenant="tenant-2") == tenant_two


def test_store_migrates_legacy_global_idempotency_without_losing_data(tmp_path):
    path = tmp_path / "actions.sqlite"
    legacy = ActionRecord.model_validate(action_payload(idempotency_key="shared-key"))
    with sqlite3.connect(path) as conn:
        conn.execute(
            """CREATE TABLE campaign_review_actions (
                action_id TEXT PRIMARY KEY,
                idempotency_key TEXT NOT NULL UNIQUE,
                version INTEGER NOT NULL,
                record_json TEXT NOT NULL
            )"""
        )
        conn.execute(
            """INSERT INTO campaign_review_actions
            (action_id, idempotency_key, version, record_json)
            VALUES (?, ?, ?, ?)""",
            (
                legacy.action_id,
                legacy.idempotency_key,
                legacy.version,
                legacy.model_dump_json(),
            ),
        )
        conn.execute(
            """CREATE TABLE action_transition_outbox (
                transition_id TEXT PRIMARY KEY,
                action_id TEXT NOT NULL,
                action_type TEXT NOT NULL,
                from_status TEXT,
                to_status TEXT NOT NULL,
                principal_subject TEXT NOT NULL,
                principal_tenant TEXT NOT NULL,
                version INTEGER NOT NULL,
                projected INTEGER NOT NULL DEFAULT 0,
                created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
                UNIQUE(action_id, version)
            )"""
        )
        conn.execute(
            """INSERT INTO action_transition_outbox
            (transition_id, action_id, action_type, from_status, to_status,
             principal_subject, principal_tenant, version)
            VALUES ('transition-1', 'action-1', 'campaign_review', NULL,
                    'awaiting_confirmation', 'user-42', 'tenant-1', 1)"""
        )

    store = ActionStore(path)
    tenant_two = ActionRecord.model_validate(
        action_payload(
            action_id="action-2",
            owner_tenant="tenant-2",
            created_by_subject="user-84",
            idempotency_key="shared-key",
        )
    )

    assert store.get_by_idempotency_key("shared-key", owner_tenant="tenant-1") == legacy
    assert store.create_or_get(tenant_two) == tenant_two
    assert store.get_by_idempotency_key("shared-key", owner_tenant="tenant-2") == tenant_two
    transitions = store.list_unprojected_transitions()
    assert len(transitions) == 2
    assert (transitions[0].transition_id, transitions[0].action_id) == (
        "transition-1",
        "action-1",
    )
    assert transitions[1].action_id == "action-2"


def test_proposal_persists_verified_owner_and_requires_full_identity(tmp_path):
    action_service = service(tmp_path)

    action = propose(action_service)

    assert action.owner_tenant == "tenant-1"
    assert action.created_by_subject == "user-42"
    for incomplete in (principal(subject=None), principal(tenant=None)):
        with pytest.raises(MissingSubjectError, match="subject and tenant"):
            action_service.propose(
                evidence_pack=valid_hybrid_pack(),
                recommendation_claim_id="recommendation-1",
                principal=incomplete,
                idempotency_key=f"missing-{incomplete.subject}-{incomplete.tenant}",
            )


@pytest.mark.asyncio
async def test_cross_tenant_and_cross_subject_access_is_indistinguishable_from_missing(
    tmp_path,
):
    action_service = service(tmp_path)
    action = propose(action_service)
    outsiders = (
        principal(tenant="tenant-2"),
        principal(subject="user-99"),
    )

    for outsider in outsiders:
        with pytest.raises(ActionAccessError, match="action unavailable"):
            action_service.get(action.action_id, principal=outsider)
        with pytest.raises(ActionAccessError, match="action unavailable"):
            await action_service.confirm(
                action.action_id,
                principal=outsider,
                expected_version=1,
            )
        with pytest.raises(ActionAccessError, match="action unavailable"):
            action_service.cancel(
                action.action_id,
                principal=outsider,
                expected_version=1,
            )
        with pytest.raises(ActionAccessError, match="action unavailable"):
            await action_service.reconcile(
                action.action_id,
                principal=outsider,
                expected_version=1,
            )


@pytest.mark.asyncio
async def test_store_writes_each_real_state_change_to_transactional_outbox(tmp_path):
    action_service = service(tmp_path)
    action = propose(action_service)

    completed = await action_service.confirm(
        action.action_id,
        principal=principal(),
        expected_version=1,
    )
    duplicate = await action_service.confirm(
        action.action_id,
        principal=principal(),
        expected_version=1,
    )

    assert duplicate == completed
    events = action_service.store.list_unprojected_transitions(action.action_id)
    assert [(event.from_status, event.to_status, event.version) for event in events] == [
        (None, "awaiting_confirmation", 1),
        ("awaiting_confirmation", "approved", 2),
        ("approved", "executing", 3),
        ("executing", "succeeded", 4),
    ]
    assert {event.principal_subject for event in events} == {"user-42"}
    assert {event.principal_tenant for event in events} == {"tenant-1"}


def test_concurrent_duplicate_proposals_create_one_record(tmp_path):
    action_service = service(tmp_path)

    with ThreadPoolExecutor(max_workers=8) as executor:
        actions = list(
            executor.map(
                lambda _: propose(action_service, key="concurrent-proposal-key"),
                range(8),
            )
        )

    assert {action.action_id for action in actions} == {actions[0].action_id}


@pytest.mark.asyncio
async def test_action_requires_principal_with_stable_subject(tmp_path):
    action_service = service(tmp_path)
    action = propose(action_service)

    with pytest.raises(MissingSubjectError):
        await action_service.confirm(
            action.action_id,
            principal=principal(subject=None),
            expected_version=1,
        )


@pytest.mark.asyncio
async def test_missing_and_unauthorized_actions_share_one_safe_error(tmp_path):
    action_service = service(
        tmp_path,
        authorize=lambda principal, action: False,
    )
    action = propose(action_service)

    with pytest.raises(PermissionError) as unauthorized:
        await action_service.confirm(
            action.action_id,
            principal=principal(),
            expected_version=1,
        )
    with pytest.raises(PermissionError) as missing:
        await action_service.confirm(
            "missing-action",
            principal=principal(),
            expected_version=1,
        )

    assert type(unauthorized.value) is type(missing.value)
    assert str(unauthorized.value) == str(missing.value) == "action unavailable"


@pytest.mark.asyncio
async def test_confirmation_executes_once_with_principal_and_idempotency_key(tmp_path):
    gateway = RecordingOntologyGateway()
    action_service = service(tmp_path, gateway=gateway)
    action = propose(action_service)

    result = await action_service.confirm(
        action.action_id,
        principal=principal(),
        expected_version=1,
    )

    assert result.outcome == "succeeded"
    assert result.action.status is ActionStatus.SUCCEEDED
    assert result.action.confirmed_by == "user-42"
    assert gateway.executions == [
        {
            "campaign_id": "summer-sale",
            "reason": "建议：复核华南活动提前结束情况。",
            "idempotency_key": "proposal-key-1",
            "principal": principal(),
        }
    ]

    duplicate = await action_service.confirm(
        action.action_id,
        principal=principal(),
        expected_version=1,
    )
    assert duplicate == result
    assert len(gateway.executions) == 1


@pytest.mark.asyncio
async def test_uncertain_execute_failure_stays_executing_for_reconciliation(tmp_path):
    gateway = RecordingOntologyGateway(
        execute_error=UncertainOntologyActionError("unknown remote outcome")
    )
    action_service = service(tmp_path, gateway=gateway)
    action = propose(action_service)

    result = await action_service.confirm(
        action.action_id,
        principal=principal(),
        expected_version=1,
    )

    assert result.outcome == "reconciliation_required"
    assert result.action.status is ActionStatus.EXECUTING
    assert result.action.failure_code is None
    assert action_service.store.get(action.action_id) == result.action


@pytest.mark.asyncio
async def test_definitive_execute_failure_is_persisted_as_failed(tmp_path):
    gateway = RecordingOntologyGateway(
        execute_error=DefinitiveOntologyActionError("action was rejected")
    )
    action_service = service(tmp_path, gateway=gateway)
    action = propose(action_service)

    result = await action_service.confirm(
        action.action_id,
        principal=principal(),
        expected_version=1,
    )

    assert result.outcome == "failed"
    assert result.action.status is ActionStatus.FAILED
    assert result.action.failure_code == "ontology_action_failed"


@pytest.mark.asyncio
async def test_reconcile_queries_remote_result_without_retrying_execution(tmp_path):
    gateway = RecordingOntologyGateway(
        execute_error=UncertainOntologyActionError("unknown remote outcome")
    )
    action_service = service(tmp_path, gateway=gateway)
    action = propose(action_service)
    uncertain = await action_service.confirm(
        action.action_id,
        principal=principal(),
        expected_version=1,
    )
    gateway.remote_results[action.idempotency_key] = SimpleNamespace(
        status="succeeded",
        external_action_id="remote-review-1",
    )

    reconciled = await action_service.reconcile(
        action.action_id,
        principal=principal(),
        expected_version=uncertain.action.version,
    )

    assert reconciled.outcome == "succeeded"
    assert reconciled.action.status is ActionStatus.SUCCEEDED
    assert reconciled.action.external_action_id == "remote-review-1"
    assert len(gateway.executions) == 1
    assert gateway.lookups == [
        {"idempotency_key": action.idempotency_key, "principal": principal()}
    ]


@pytest.mark.asyncio
async def test_reconcile_unknown_result_remains_executing(tmp_path):
    gateway = RecordingOntologyGateway(
        execute_error=UncertainOntologyActionError("unknown remote outcome")
    )
    action_service = service(tmp_path, gateway=gateway)
    action = propose(action_service)
    uncertain = await action_service.confirm(
        action.action_id,
        principal=principal(),
        expected_version=1,
    )

    result = await action_service.reconcile(
        action.action_id,
        principal=principal(),
        expected_version=uncertain.action.version,
    )

    assert result.outcome == "reconciliation_required"
    assert result.action.status is ActionStatus.EXECUTING
    assert len(gateway.executions) == 1


@pytest.mark.asyncio
async def test_reconcile_remote_failure_is_terminal_without_external_success_id(tmp_path):
    gateway = RecordingOntologyGateway(
        execute_error=UncertainOntologyActionError("unknown remote outcome")
    )
    action_service = service(tmp_path, gateway=gateway)
    action = propose(action_service)
    uncertain = await action_service.confirm(
        action.action_id,
        principal=principal(),
        expected_version=1,
    )
    gateway.remote_results[action.idempotency_key] = SimpleNamespace(
        status="failed",
        external_action_id="must-not-be-recorded-as-success",
    )

    result = await action_service.reconcile(
        action.action_id,
        principal=principal(),
        expected_version=uncertain.action.version,
    )

    assert result.outcome == "failed"
    assert result.action.status is ActionStatus.FAILED
    assert result.action.failure_code == "ontology_action_failed"
    assert result.action.external_action_id is None
    assert len(gateway.executions) == 1


def persist_crash_state(
    action_service: ActionService,
    action: ActionRecord,
    status: ActionStatus,
) -> ActionRecord:
    approved = action.model_copy(
        update={
            "status": ActionStatus.APPROVED,
            "confirmed_by": "user-42",
            "confirmed_from_version": 1,
            "version": 2,
        }
    )
    assert action_service.store.replace(approved, expected_version=1)
    if status is ActionStatus.APPROVED:
        return approved
    executing = approved.model_copy(update={"status": ActionStatus.EXECUTING, "version": 3})
    assert action_service.store.replace(executing, expected_version=2)
    return executing


@pytest.mark.asyncio
@pytest.mark.parametrize("crash_status", [ActionStatus.APPROVED, ActionStatus.EXECUTING])
async def test_reconcile_not_found_never_redispatches_eventually_consistent_action(
    tmp_path, crash_status
):
    gateway = RecordingOntologyGateway()
    action_service = service(tmp_path, gateway=gateway)
    action = propose(action_service)
    crashed = persist_crash_state(action_service, action, crash_status)
    gateway.remote_results[action.idempotency_key] = SimpleNamespace(
        status="not_found",
        external_action_id=None,
    )

    result = await action_service.reconcile(
        action.action_id,
        principal=principal(),
        expected_version=crashed.version,
    )

    assert result.outcome == "reconciliation_required"
    assert result.action.status is ActionStatus.EXECUTING
    assert gateway.executions == []


@pytest.mark.asyncio
async def test_reconcile_remote_success_after_local_write_crash_does_not_redispatch(tmp_path):
    gateway = RecordingOntologyGateway()
    action_service = service(tmp_path, gateway=gateway)
    action = propose(action_service)
    crashed = persist_crash_state(action_service, action, ActionStatus.EXECUTING)
    gateway.remote_results[action.idempotency_key] = SimpleNamespace(
        status="succeeded",
        external_action_id="remote-review-1",
    )

    result = await action_service.reconcile(
        action.action_id,
        principal=principal(),
        expected_version=crashed.version,
    )

    assert result.outcome == "succeeded"
    assert result.action.external_action_id == "remote-review-1"
    assert gateway.executions == []


def _run_async(call):
    try:
        return asyncio.run(call())
    except Exception as exc:
        return exc


def test_concurrent_confirmations_execute_gateway_once(tmp_path):
    gateway = RecordingOntologyGateway()
    barrier = Barrier(2)

    def authorize(principal, action):
        barrier.wait()
        return True

    action_service = service(tmp_path, gateway=gateway, authorize=authorize)
    action = propose(action_service)

    def confirm():
        return action_service.confirm(
            action.action_id,
            principal=principal(),
            expected_version=1,
        )

    with ThreadPoolExecutor(max_workers=2) as executor:
        results = list(executor.map(lambda _: _run_async(confirm), range(2)))

    assert len(gateway.executions) == 1
    assert action_service.store.get(action.action_id).status is ActionStatus.SUCCEEDED
    assert sum(not isinstance(result, Exception) for result in results) >= 1


def test_confirm_and_cancel_race_has_one_winner(tmp_path):
    gateway = RecordingOntologyGateway()
    barrier = Barrier(2)

    def authorize(principal, action):
        barrier.wait()
        return True

    action_service = service(tmp_path, gateway=gateway, authorize=authorize)
    action = propose(action_service)

    def confirm():
        return asyncio.run(
            action_service.confirm(
                action.action_id,
                principal=principal(),
                expected_version=1,
            )
        )

    def cancel():
        return action_service.cancel(
            action.action_id,
            principal=principal(),
            expected_version=1,
        )

    def capture(call):
        try:
            return call()
        except Exception as exc:
            return exc

    with ThreadPoolExecutor(max_workers=2) as executor:
        futures = [executor.submit(capture, confirm), executor.submit(capture, cancel)]
        results = [future.result() for future in futures]

    stored = action_service.store.get(action.action_id)
    assert stored.status in {ActionStatus.SUCCEEDED, ActionStatus.CANCELLED}
    assert sum(not isinstance(result, Exception) for result in results) == 1
    assert len(gateway.executions) == (1 if stored.status is ActionStatus.SUCCEEDED else 0)


@pytest.mark.asyncio
async def test_reconcile_and_terminal_transitions_are_fail_closed(tmp_path):
    action_service = service(tmp_path)
    action = propose(action_service)

    with pytest.raises(InvalidActionTransitionError):
        await action_service.reconcile(
            action.action_id,
            principal=principal(),
            expected_version=1,
        )

    cancelled = action_service.cancel(
        action.action_id,
        principal=principal(),
        expected_version=1,
    )
    with pytest.raises(InvalidActionTransitionError):
        await action_service.confirm(
            cancelled.action_id,
            principal=principal(),
            expected_version=cancelled.version,
        )
