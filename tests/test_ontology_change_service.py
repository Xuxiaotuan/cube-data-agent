from __future__ import annotations

from datetime import date, datetime, timezone

import pytest
from pydantic import ValidationError

from app.auth import Principal
from app.ontology.change_contracts import (
    CreateOntologyChange,
    OntologyChangeRequest,
    OntologySource,
)
from app.ontology.change_service import (
    InvalidChangeTransitionError,
    OntologyChangeService,
    SelfApprovalError,
    StaleChangeVersionError,
)
from app.ontology.contracts import (
    CampaignEndedEarlyEvent,
    CampaignObject,
    DimensionBinding,
    MetricReference,
    OntologyLink,
    RegionObject,
)


def editor(*, tenant: str = "tenant-a", scopes: set[str] | None = None) -> Principal:
    return Principal(
        role="admin",
        region=None,
        subject="editor",
        tenant=tenant,
        scopes=frozenset(scopes or {"ontology:edit", "ontology:read"}),
    )


def reviewer(*, tenant: str = "tenant-a") -> Principal:
    return Principal(
        role="admin",
        region=None,
        subject="reviewer",
        tenant=tenant,
        scopes=frozenset({"ontology:approve", "ontology:read"}),
    )


def published_region() -> OntologySource:
    return OntologySource(
        kind="object",
        target_id="region:cn-south",
        version=1,
        payload=RegionObject(
            object_type="region",
            object_id="region:cn-south",
            name="华南",
            valid_from=date(2020, 1, 1),
            valid_to=None,
        ).model_dump(),
    )


def region_name_change(*, object_id: str = "region:cn-south") -> CreateOntologyChange:
    return CreateOntologyChange(
        target_kind="object",
        target_id=object_id,
        base_version=1,
        proposed_payload=RegionObject(
            object_type="region",
            object_id=object_id,
            name="华南大区",
            valid_from=date(2020, 1, 1),
            valid_to=None,
        ).model_dump(),
        reason="统一业务区域名称",
    )


def published_binding() -> OntologySource:
    return OntologySource(
        kind="binding",
        target_id="binding:cn-south",
        version=1,
        payload=DimensionBinding(
            binding_id="binding:cn-south",
            object_id="region:cn-south",
            object_type="region",
            cube_member_id="sales.region",
            cube_filter_value="华南",
            valid_from=date(2020, 1, 1),
            valid_to=None,
        ).model_dump(),
    )


def published_metric_reference() -> OntologySource:
    return OntologySource(
        kind="metric_reference",
        target_id="metric:net-revenue",
        version=1,
        payload=MetricReference(
            metric_id="metric:net-revenue",
            cube_member_id="sales.net_revenue",
            display_name="销售额",
            owner="sales-analytics",
            certification_status="certified",
            valid_from=date(2020, 1, 1),
            valid_to=None,
        ).model_dump(),
    )


async def always_exists(member: str) -> bool:
    return member in {"sales.region", "sales.product_category", "sales.net_revenue"}


class InMemoryChangeGateway:
    def __init__(
        self,
        source: OntologySource,
        *,
        references: tuple[OntologySource, ...] = (),
    ):
        self.source = source
        self.references = {
            (reference.kind, reference.target_id): reference for reference in references
        }
        self.requests: dict[str, OntologyChangeRequest] = {}
        self.publish_calls = 0

    async def get_source(self, target_kind, target_id, *, principal):
        if principal.tenant != "tenant-a":
            raise LookupError("ontology source was not found")
        if (target_kind, target_id) == (self.source.kind, self.source.target_id):
            return self.source
        try:
            return self.references[(target_kind, target_id)]
        except KeyError:
            raise LookupError("ontology source was not found") from None

    async def create_change(self, request, *, principal):
        self.requests[request.change_id] = request
        return request

    async def get_change(self, change_id, *, principal):
        request = self.requests.get(change_id)
        if request is None or principal.tenant != "tenant-a":
            raise LookupError("ontology change was not found")
        return request

    async def update_change(self, request, *, expected_version, principal):
        current = await self.get_change(request.change_id, principal=principal)
        if current.version != expected_version:
            raise StaleChangeVersionError("change version is stale")
        self.requests[request.change_id] = request
        return request

    async def publish_change(
        self,
        request,
        *,
        expected_request_version,
        expected_target_version,
        principal,
    ):
        self.publish_calls += 1
        current = await self.get_change(request.change_id, principal=principal)
        if current.version != expected_request_version:
            raise StaleChangeVersionError("change version is stale")
        if self.source.version != expected_target_version:
            raise StaleChangeVersionError("ontology source version is stale")
        self.source = self.source.model_copy(
            update={"payload": request.proposed_payload, "version": self.source.version + 1}
        )
        self.requests[request.change_id] = request
        return request


@pytest.mark.asyncio
async def test_author_cannot_approve_own_pending_change():
    gateway = InMemoryChangeGateway(published_region())
    service = OntologyChangeService(gateway, member_exists=always_exists)
    draft = await service.create_draft(region_name_change(), principal=editor())
    pending = await service.submit(draft.change_id, expected_version=1, principal=editor())

    with pytest.raises(SelfApprovalError):
        await service.approve(
            pending.change_id,
            expected_request_version=2,
            expected_target_version=1,
            principal=editor(scopes={"ontology:approve"}),
        )


@pytest.mark.asyncio
async def test_approved_change_replaces_published_payload_and_increments_version():
    gateway = InMemoryChangeGateway(published_region())
    service = OntologyChangeService(gateway, member_exists=always_exists)
    draft = await service.create_draft(region_name_change(), principal=editor())
    pending = await service.submit(draft.change_id, expected_version=1, principal=editor())

    approved = await service.approve(
        pending.change_id,
        expected_request_version=2,
        expected_target_version=1,
        principal=reviewer(),
    )

    assert approved.status == "approved"
    assert approved.reviewed_by_subject == "reviewer"
    assert gateway.source.payload["name"] == "华南大区"
    assert gateway.source.version == 2
    assert gateway.publish_calls == 1


@pytest.mark.asyncio
async def test_approve_rejects_advanced_published_target_even_when_caller_uses_its_version():
    gateway = InMemoryChangeGateway(published_region())
    service = OntologyChangeService(gateway, member_exists=always_exists)
    draft = await service.create_draft(region_name_change(), principal=editor())
    pending = await service.submit(draft.change_id, expected_version=1, principal=editor())
    gateway.source = gateway.source.model_copy(
        update={
            "version": 2,
            "payload": gateway.source.payload | {"name": "华南业务区"},
        }
    )

    with pytest.raises(StaleChangeVersionError, match="base version"):
        await service.approve(
            pending.change_id,
            expected_request_version=2,
            expected_target_version=2,
            principal=reviewer(),
        )

    assert gateway.publish_calls == 0
    assert gateway.source.payload["name"] == "华南业务区"
    assert gateway.source.version == 2


@pytest.mark.asyncio
async def test_create_draft_rejects_identity_mutation_before_persistence():
    gateway = InMemoryChangeGateway(published_region())
    service = OntologyChangeService(gateway, member_exists=always_exists)
    mutated = region_name_change().model_copy(
        update={
            "proposed_payload": RegionObject(
                object_type="region",
                object_id="region:cn-east",
                name="华南大区",
                valid_from=date(2020, 1, 1),
                valid_to=None,
            ).model_dump()
        }
    )

    with pytest.raises(ValueError, match="identity fields"):
        await service.create_draft(mutated, principal=editor())

    assert gateway.requests == {}


@pytest.mark.asyncio
async def test_submit_rejects_stale_request_version_and_invalid_transition():
    gateway = InMemoryChangeGateway(published_region())
    service = OntologyChangeService(gateway, member_exists=always_exists)
    draft = await service.create_draft(region_name_change(), principal=editor())

    with pytest.raises(StaleChangeVersionError):
        await service.submit(draft.change_id, expected_version=2, principal=editor())

    await service.submit(draft.change_id, expected_version=1, principal=editor())
    with pytest.raises(InvalidChangeTransitionError, match="cannot submit"):
        await service.submit(draft.change_id, expected_version=2, principal=editor())


@pytest.mark.asyncio
async def test_approve_rejects_stale_published_target_without_modifying_it():
    gateway = InMemoryChangeGateway(published_region())
    service = OntologyChangeService(gateway, member_exists=always_exists)
    draft = await service.create_draft(region_name_change(), principal=editor())
    pending = await service.submit(draft.change_id, expected_version=1, principal=editor())

    with pytest.raises(StaleChangeVersionError):
        await service.approve(
            pending.change_id,
            expected_request_version=2,
            expected_target_version=2,
            principal=reviewer(),
        )

    assert gateway.source.payload["name"] == "华南"
    assert gateway.source.version == 1


@pytest.mark.asyncio
async def test_submit_checks_current_cube_member_for_dimension_binding():
    gateway = InMemoryChangeGateway(
        published_binding(),
        references=(published_region(),),
    )

    async def missing_member(_: str) -> bool:
        return False

    service = OntologyChangeService(gateway, member_exists=missing_member)
    command = CreateOntologyChange(
        target_kind="binding",
        target_id="binding:cn-south",
        base_version=1,
        proposed_payload=published_binding().payload,
        reason="重新确认映射",
    )
    draft = await service.create_draft(command, principal=editor())

    with pytest.raises(ValueError, match="Cube member"):
        await service.submit(draft.change_id, expected_version=1, principal=editor())

    assert (await service.get(draft.change_id, principal=editor())).status == "draft"


@pytest.mark.asyncio
async def test_metric_member_validation_runs_only_when_submitting_draft():
    gateway = InMemoryChangeGateway(published_metric_reference())
    checked_members: list[str] = []

    async def recording_member_exists(member: str) -> bool:
        checked_members.append(member)
        return True

    service = OntologyChangeService(gateway, member_exists=recording_member_exists)
    command = CreateOntologyChange(
        target_kind="metric_reference",
        target_id="metric:net-revenue",
        base_version=1,
        proposed_payload=published_metric_reference().payload,
        reason="确认指标引用仍然有效",
    )

    draft = await service.create_draft(command, principal=editor())
    assert checked_members == []

    await service.submit(draft.change_id, expected_version=1, principal=editor())
    assert checked_members == ["sales.net_revenue"]


@pytest.mark.asyncio
async def test_reject_records_reviewer_and_prevents_approval_afterward():
    gateway = InMemoryChangeGateway(published_region())
    service = OntologyChangeService(gateway, member_exists=always_exists)
    draft = await service.create_draft(region_name_change(), principal=editor())
    pending = await service.submit(draft.change_id, expected_version=1, principal=editor())

    rejected = await service.reject(
        pending.change_id,
        expected_version=2,
        review_reason="需要补充影响说明",
        principal=reviewer(),
    )

    assert rejected.status == "rejected"
    assert rejected.reviewed_by_subject == "reviewer"
    with pytest.raises(InvalidChangeTransitionError, match="cannot approve"):
        await service.approve(
            rejected.change_id,
            expected_request_version=3,
            expected_target_version=1,
            principal=reviewer(),
        )


@pytest.mark.asyncio
async def test_reject_rejects_blank_review_reason_without_transitioning_request():
    gateway = InMemoryChangeGateway(published_region())
    service = OntologyChangeService(gateway, member_exists=always_exists)
    draft = await service.create_draft(region_name_change(), principal=editor())
    pending = await service.submit(draft.change_id, expected_version=1, principal=editor())

    with pytest.raises(ValidationError, match="at least 1 character"):
        await service.reject(
            pending.change_id,
            expected_version=2,
            review_reason="   ",
            principal=reviewer(),
        )

    assert (await service.get(pending.change_id, principal=editor())).status == "pending_review"


def test_change_contracts_forbid_unknown_fields_and_preserve_complete_payload():
    with pytest.raises(ValidationError, match="Extra inputs are not permitted"):
        CreateOntologyChange.model_validate(
            {
                **region_name_change().model_dump(),
                "secret": "must-not-leak",
            }
        )


@pytest.mark.asyncio
async def test_create_draft_preserves_every_validated_proposed_payload_field():
    gateway = InMemoryChangeGateway(published_region())
    service = OntologyChangeService(gateway, member_exists=always_exists)
    command = region_name_change()

    draft = await service.create_draft(command, principal=editor())

    assert draft.proposed_payload == command.proposed_payload


def published_campaign(*, valid_to: date | None = date(2026, 8, 31)) -> OntologySource:
    return OntologySource(
        kind="object",
        target_id="campaign:summer-2026",
        version=3,
        payload=CampaignObject(
            object_type="campaign",
            object_id="campaign:summer-2026",
            name="夏季活动",
            valid_from=date(2026, 6, 1),
            valid_to=valid_to,
        ).model_dump(),
    )


def published_link() -> OntologySource:
    return OntologySource(
        kind="link",
        target_id="link:summer-south",
        version=4,
        payload=OntologyLink(
            link_id="link:summer-south",
            link_type="campaign_active_in_region",
            source_object_id="campaign:summer-2026",
            target_object_id="region:cn-south",
            valid_from=date(2026, 6, 1),
            valid_to=date(2026, 8, 31),
        ).model_dump(),
    )


def published_event() -> OntologySource:
    return OntologySource(
        kind="event",
        target_id="event:summer-ended",
        version=5,
        payload=CampaignEndedEarlyEvent(
            event_type="campaign_ended_early",
            event_id="event:summer-ended",
            campaign_id="campaign:summer-2026",
            occurred_at=datetime(2026, 7, 20, 9, 0, tzinfo=timezone.utc),
            planned_end_on=date(2026, 8, 31),
            actual_end_on=date(2026, 7, 20),
            valid_from=date(2026, 6, 1),
            valid_to=date(2026, 8, 31),
        ).model_dump(),
    )


@pytest.mark.asyncio
async def test_submit_rejects_reference_hidden_from_author_before_pending_review():
    gateway = InMemoryChangeGateway(
        published_link(),
        references=(published_campaign(),),
    )
    service = OntologyChangeService(gateway, member_exists=always_exists)
    command = CreateOntologyChange(
        target_kind="link",
        target_id="link:summer-south",
        base_version=4,
        proposed_payload=published_link().payload
        | {"target_object_id": "region:cn-east"},
        reason="改为华东活动关系",
    )
    draft = await service.create_draft(command, principal=editor())

    with pytest.raises(LookupError, match="source"):
        await service.submit(draft.change_id, expected_version=1, principal=editor())

    assert (await service.get(draft.change_id, principal=editor())).status == "draft"


@pytest.mark.parametrize(
    ("source", "references", "payload"),
    [
        (
            published_link(),
            (published_campaign(), published_region()),
            published_link().payload | {"valid_from": date(2019, 1, 1)},
        ),
        (
            published_event(),
            (published_campaign(),),
            published_event().payload | {"valid_from": date(2026, 5, 1)},
        ),
        (
            published_binding(),
            (published_region(),),
            published_binding().payload | {"valid_from": date(2019, 1, 1)},
        ),
    ],
    ids=["link", "event", "binding"],
)
@pytest.mark.asyncio
async def test_submit_rejects_reference_temporal_interval_not_contained_by_visible_object(
    source,
    references,
    payload,
):
    gateway = InMemoryChangeGateway(source, references=references)
    service = OntologyChangeService(gateway, member_exists=always_exists)
    draft = await service.create_draft(
        CreateOntologyChange(
            target_kind=source.kind,
            target_id=source.target_id,
            base_version=source.version,
            proposed_payload=payload,
            reason="验证引用对象时态边界",
        ),
        principal=editor(),
    )

    with pytest.raises(ValueError, match="validity"):
        await service.submit(draft.change_id, expected_version=1, principal=editor())

    assert (await service.get(draft.change_id, principal=editor())).status == "draft"


@pytest.mark.asyncio
async def test_submit_returns_deterministic_impact_preview_before_pending_review():
    gateway = InMemoryChangeGateway(published_region())
    service = OntologyChangeService(gateway, member_exists=always_exists)
    draft = await service.create_draft(region_name_change(), principal=editor())

    pending = await service.submit(draft.change_id, expected_version=1, principal=editor())

    assert pending.status == "pending_review"
    assert pending.impact_preview.model_dump(mode="json") == {
        "changed_fields": ["name"],
        "referenced_object_ids": [],
        "valid_from": "2020-01-01",
        "valid_to": None,
    }


@pytest.mark.asyncio
async def test_get_rebuilds_reference_impact_preview_after_persistence():
    gateway = InMemoryChangeGateway(
        published_link(),
        references=(published_campaign(), published_region()),
    )
    service = OntologyChangeService(gateway, member_exists=always_exists)
    draft = await service.create_draft(
        CreateOntologyChange(
            target_kind="link",
            target_id="link:summer-south",
            base_version=4,
            proposed_payload=published_link().payload,
            reason="验证审核者重新加载确定性影响预览",
        ),
        principal=editor(),
    )
    pending = await service.submit(
        draft.change_id,
        expected_version=draft.version,
        principal=editor(),
    )
    gateway.requests[pending.change_id] = pending.model_copy(
        update={"impact_preview": None}
    )

    loaded = await service.get(pending.change_id, principal=reviewer())

    assert loaded.impact_preview is not None
    assert loaded.impact_preview.referenced_object_ids == (
        "campaign:summer-2026",
        "region:cn-south",
    )
