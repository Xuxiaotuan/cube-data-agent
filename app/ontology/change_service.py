from __future__ import annotations

from collections.abc import Awaitable, Callable
from datetime import date, datetime, timezone
from typing import Protocol
from uuid import uuid4

from pydantic import TypeAdapter

from app.auth import Principal
from app.ontology.change_contracts import (
    CreateOntologyChange,
    OntologyChangeRequest,
    OntologyImpactPreview,
    OntologySource,
    OntologyTargetKind,
    ReviewOntologyChange,
)
from app.ontology.contracts import (
    BusinessObject,
    DimensionBinding,
    MetricReference,
    OntologyEvent,
    OntologyLink,
)


class ChangeAccessError(PermissionError):
    pass


class MissingChangeIdentityError(ValueError):
    pass


class SelfApprovalError(PermissionError):
    pass


class StaleChangeVersionError(RuntimeError):
    pass


class InvalidChangeTransitionError(RuntimeError):
    pass


class OntologyChangeGateway(Protocol):
    async def get_source(
        self, target_kind: OntologyTargetKind, target_id: str, *, principal: Principal
    ) -> OntologySource: ...

    async def create_change(
        self, request: OntologyChangeRequest, *, principal: Principal
    ) -> OntologyChangeRequest: ...

    async def get_change(self, change_id: str, *, principal: Principal) -> OntologyChangeRequest: ...

    async def update_change(
        self,
        request: OntologyChangeRequest,
        *,
        expected_version: int,
        principal: Principal,
    ) -> OntologyChangeRequest: ...

    async def publish_change(
        self,
        request: OntologyChangeRequest,
        *,
        expected_request_version: int,
        expected_target_version: int,
        principal: Principal,
    ) -> OntologyChangeRequest: ...


_PAYLOAD_ADAPTERS = {
    "object": TypeAdapter(BusinessObject),
    "link": TypeAdapter(OntologyLink),
    "event": TypeAdapter(OntologyEvent),
    "binding": TypeAdapter(DimensionBinding),
    "metric_reference": TypeAdapter(MetricReference),
}
_IDENTITY_FIELDS = {
    "object": ("object_id", "object_type"),
    "link": ("link_id",),
    "event": ("event_id", "event_type"),
    "binding": ("binding_id",),
    "metric_reference": ("metric_id",),
}
_TARGET_ID_FIELDS = {
    "object": "object_id",
    "link": "link_id",
    "event": "event_id",
    "binding": "binding_id",
    "metric_reference": "metric_id",
}
_REFERENCE_OBJECT_FIELDS = {
    "link": ("source_object_id", "target_object_id"),
    "event": ("campaign_id",),
    "binding": ("object_id",),
}


class OntologyChangeService:
    def __init__(
        self,
        gateway: OntologyChangeGateway,
        *,
        member_exists: Callable[[str], Awaitable[bool]],
    ):
        self.gateway = gateway
        self.member_exists = member_exists

    async def create_draft(
        self, command: CreateOntologyChange, *, principal: Principal
    ) -> OntologyChangeRequest:
        subject, tenant = self._identity(principal)
        self._require_scope(principal, "ontology:edit")
        source = await self.gateway.get_source(
            command.target_kind, command.target_id, principal=principal
        )
        if source.kind != command.target_kind or source.version != command.base_version:
            raise StaleChangeVersionError("ontology source version is stale")
        proposed_payload = self._validate_payload(command.target_kind, command.proposed_payload)
        self._validate_source_identity(source, proposed_payload)
        request = OntologyChangeRequest(
            **(command.model_dump() | {"proposed_payload": proposed_payload}),
            change_id=uuid4().hex,
            tenant_id=tenant,
            created_by_subject=subject,
        )
        return await self.gateway.create_change(request, principal=principal)

    async def get(self, change_id: str, *, principal: Principal) -> OntologyChangeRequest:
        self._identity(principal)
        self._require_scope(principal, "ontology:read")
        request = await self.gateway.get_change(change_id, principal=principal)
        self._assert_tenant(request, principal)
        if request.status == "pending_review" and request.impact_preview is None:
            source = await self.gateway.get_source(
                request.target_kind,
                request.target_id,
                principal=principal,
            )
            payload = self._validate_payload(request.target_kind, request.proposed_payload)
            request = request.model_copy(
                update={
                    "impact_preview": self._impact_preview(source, payload),
                }
            )
        return request

    async def submit(
        self,
        change_id: str,
        *,
        expected_version: int,
        principal: Principal,
    ) -> OntologyChangeRequest:
        request = await self._load_author_request(change_id, principal)
        if request.version != expected_version:
            raise StaleChangeVersionError("change version is stale")
        if request.status != "draft":
            raise InvalidChangeTransitionError(f"cannot submit change in {request.status} state")
        payload = self._validate_payload(request.target_kind, request.proposed_payload)
        source = await self.gateway.get_source(
            request.target_kind,
            request.target_id,
            principal=principal,
        )
        if source.version != request.base_version:
            raise StaleChangeVersionError("ontology source version is stale")
        self._validate_source_identity(source, payload)
        referenced_object_ids = await self._preflight_references(
            request.target_kind,
            payload,
            principal=principal,
        )
        if request.target_kind in {"binding", "metric_reference"}:
            if not await self.member_exists(payload["cube_member_id"]):
                raise ValueError("Cube member is not available")
        now = _now()
        pending = request.model_copy(
            update={
                "status": "pending_review",
                "proposed_payload": payload,
                "impact_preview": self._impact_preview(
                    source,
                    payload,
                    referenced_object_ids=referenced_object_ids,
                ),
                "submitted_at": now,
                "updated_at": now,
                "version": request.version + 1,
            }
        )
        return await self.gateway.update_change(
            pending, expected_version=expected_version, principal=principal
        )

    async def approve(
        self,
        change_id: str,
        *,
        expected_request_version: int,
        expected_target_version: int,
        principal: Principal,
    ) -> OntologyChangeRequest:
        subject, _ = self._identity(principal)
        self._require_scope(principal, "ontology:approve")
        request = await self._load_request(change_id, principal)
        if request.version != expected_request_version:
            raise StaleChangeVersionError("change version is stale")
        if expected_target_version != request.base_version:
            raise StaleChangeVersionError("ontology source base version is stale")
        if request.status != "pending_review":
            raise InvalidChangeTransitionError(f"cannot approve change in {request.status} state")
        if request.created_by_subject == subject:
            raise SelfApprovalError("authors cannot approve their own changes")
        now = _now()
        approved = request.model_copy(
            update={
                "status": "approved",
                "reviewed_by_subject": subject,
                "reviewed_at": now,
                "updated_at": now,
                "version": request.version + 1,
            }
        )
        return await self.gateway.publish_change(
            approved,
            expected_request_version=expected_request_version,
            expected_target_version=expected_target_version,
            principal=principal,
        )

    async def reject(
        self,
        change_id: str,
        *,
        expected_version: int,
        review_reason: str,
        principal: Principal,
    ) -> OntologyChangeRequest:
        subject, _ = self._identity(principal)
        self._require_scope(principal, "ontology:approve")
        review = ReviewOntologyChange(
            change_id=change_id,
            expected_version=expected_version,
            review_reason=review_reason,
        )
        request = await self._load_request(change_id, principal)
        if request.version != expected_version:
            raise StaleChangeVersionError("change version is stale")
        if request.status != "pending_review":
            raise InvalidChangeTransitionError(f"cannot reject change in {request.status} state")
        if request.created_by_subject == subject:
            raise SelfApprovalError("authors cannot reject their own changes")
        now = _now()
        rejected = request.model_copy(
            update={
                "status": "rejected",
                "reviewed_by_subject": subject,
                "review_reason": review.review_reason,
                "reviewed_at": now,
                "updated_at": now,
                "version": request.version + 1,
            }
        )
        return await self.gateway.update_change(
            rejected, expected_version=expected_version, principal=principal
        )

    async def _load_author_request(
        self, change_id: str, principal: Principal
    ) -> OntologyChangeRequest:
        subject, _ = self._identity(principal)
        self._require_scope(principal, "ontology:edit")
        request = await self._load_request(change_id, principal)
        if request.created_by_subject != subject:
            raise ChangeAccessError("ontology change is unavailable")
        return request

    async def _load_request(self, change_id: str, principal: Principal) -> OntologyChangeRequest:
        request = await self.gateway.get_change(change_id, principal=principal)
        self._assert_tenant(request, principal)
        return request

    @staticmethod
    def _validate_payload(target_kind: OntologyTargetKind, payload: dict) -> dict:
        return _PAYLOAD_ADAPTERS[target_kind].validate_python(payload).model_dump()

    @staticmethod
    def _validate_source_identity(source: OntologySource, payload: dict) -> None:
        target_id_field = _TARGET_ID_FIELDS[source.kind]
        if payload[target_id_field] != source.target_id:
            raise ValueError("proposed payload identity fields must equal the published payload")
        for field in _IDENTITY_FIELDS[source.kind]:
            if payload[field] != source.payload.get(field):
                raise ValueError("proposed payload identity fields must equal the published payload")

    async def _preflight_references(
        self,
        target_kind: OntologyTargetKind,
        payload: dict,
        *,
        principal: Principal,
    ) -> tuple[str, ...]:
        reference_ids: tuple[str, ...]
        if target_kind == "link":
            reference_ids = (payload["source_object_id"], payload["target_object_id"])
        elif target_kind == "event":
            reference_ids = (payload["campaign_id"],)
        elif target_kind == "binding":
            reference_ids = (payload["object_id"],)
        else:
            return ()

        references = {}
        for object_id in sorted(set(reference_ids)):
            source = await self.gateway.get_source("object", object_id, principal=principal)
            references[object_id] = _PAYLOAD_ADAPTERS["object"].validate_python(
                source.payload
            ).model_dump()

        if target_kind == "link":
            source_object = references[payload["source_object_id"]]
            target_object = references[payload["target_object_id"]]
            expected_target_type = {
                "campaign_active_in_region": "region",
                "campaign_targets_product_category": "product_category",
            }[payload["link_type"]]
            if (
                source_object["object_type"] != "campaign"
                or target_object["object_type"] != expected_target_type
            ):
                raise ValueError("Ontology link references do not match its link type")
            self._validate_temporal_containment(payload, source_object)
            self._validate_temporal_containment(payload, target_object)
        elif target_kind == "event":
            campaign = references[payload["campaign_id"]]
            if campaign["object_type"] != "campaign":
                raise ValueError("Ontology event must reference a campaign")
            self._validate_temporal_containment(payload, campaign)
        else:
            bound_object = references[payload["object_id"]]
            if bound_object["object_type"] != payload["object_type"]:
                raise ValueError("Ontology binding object type does not match its reference")
            self._validate_temporal_containment(payload, bound_object)
        return tuple(sorted(set(reference_ids)))

    @staticmethod
    def _validate_temporal_containment(payload: dict, referenced_payload: dict) -> None:
        payload_valid_to = payload["valid_to"] or date.max
        reference_valid_to = referenced_payload["valid_to"] or date.max
        if (
            payload["valid_from"] < referenced_payload["valid_from"]
            or payload_valid_to > reference_valid_to
        ):
            raise ValueError("Ontology reference validity does not contain the proposed interval")

    @staticmethod
    def _impact_preview(
        source: OntologySource,
        payload: dict,
        *,
        referenced_object_ids: tuple[str, ...] | None = None,
    ) -> OntologyImpactPreview:
        source_payload = _PAYLOAD_ADAPTERS[source.kind].validate_python(source.payload).model_dump()
        if referenced_object_ids is None:
            referenced_object_ids = tuple(
                payload[field] for field in _REFERENCE_OBJECT_FIELDS.get(source.kind, ())
            )
        return OntologyImpactPreview(
            changed_fields=tuple(
                sorted(
                    field
                    for field, value in payload.items()
                    if source_payload.get(field) != value
                )
            ),
            referenced_object_ids=tuple(sorted(referenced_object_ids)),
            valid_from=payload["valid_from"],
            valid_to=payload["valid_to"],
        )

    @staticmethod
    def _assert_tenant(request: OntologyChangeRequest, principal: Principal) -> None:
        _, tenant = OntologyChangeService._identity(principal)
        if request.tenant_id != tenant:
            raise ChangeAccessError("ontology change is unavailable")

    @staticmethod
    def _identity(principal: Principal) -> tuple[str, str]:
        subject = principal.subject
        tenant = principal.tenant
        if not subject or subject != subject.strip() or not tenant or tenant != tenant.strip():
            raise MissingChangeIdentityError("stable principal subject and tenant are required")
        return subject, tenant

    @staticmethod
    def _require_scope(principal: Principal, scope: str) -> None:
        if scope not in principal.scopes:
            raise ChangeAccessError("ontology change is unavailable")


def _now() -> datetime:
    return datetime.now(timezone.utc)
