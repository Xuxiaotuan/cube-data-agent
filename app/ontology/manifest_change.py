from __future__ import annotations

from datetime import datetime, timezone
from collections.abc import Awaitable, Callable
from typing import Literal, Protocol, Self
from uuid import uuid4

from pydantic import Field, model_validator

from app.auth import Principal
from app.cube.catalog import SemanticCatalog
from app.ontology.change_service import (
    ChangeAccessError,
    InvalidChangeTransitionError,
    MissingChangeIdentityError,
    SelfApprovalError,
    StaleChangeVersionError,
)
from app.ontology.contracts import NonEmptyStr, StrictContract
from app.ontology.manifest import (
    SemanticManifest,
    compile_ontology_context,
    semantic_manifest_content_hash,
    semantic_manifest_document,
    validate_manifest_cube_contract,
)


ManifestChangeStatus = Literal["draft", "pending_review", "published", "rejected"]


class CreateManifestChange(StrictContract):
    reason: NonEmptyStr
    base_version: int = Field(gt=0, strict=True)
    document: SemanticManifest

    @model_validator(mode="after")
    def validate_draft(self) -> Self:
        if self.document.status != "draft":
            raise ValueError("manifest change document must be a draft")
        if self.document.version != self.base_version + 1:
            raise ValueError("manifest change document must be the next version")
        return self


class ManifestChangeRequest(CreateManifestChange):
    change_id: NonEmptyStr
    tenant_id: NonEmptyStr
    content_hash: NonEmptyStr
    status: ManifestChangeStatus = "draft"
    created_by_subject: NonEmptyStr
    reviewed_by_subject: NonEmptyStr | None = None
    review_reason: NonEmptyStr | None = None
    created_at: datetime = Field(default_factory=lambda: datetime.now(timezone.utc))
    updated_at: datetime = Field(default_factory=lambda: datetime.now(timezone.utc))
    submitted_at: datetime | None = None
    reviewed_at: datetime | None = None
    version: int = Field(default=1, gt=0, strict=True)

    @model_validator(mode="after")
    def validate_content_hash(self) -> Self:
        if self.content_hash != self.document.content_hash:
            raise ValueError("manifest change content_hash must match its document")
        return self


class ManifestChangeGateway(Protocol):
    async def get_published_manifest(self) -> SemanticManifest: ...

    async def create_manifest_change(
        self,
        request: ManifestChangeRequest,
        *,
        principal: Principal,
    ) -> ManifestChangeRequest: ...

    async def get_manifest_change(
        self,
        change_id: str,
        *,
        principal: Principal,
    ) -> ManifestChangeRequest: ...

    async def update_manifest_change(
        self,
        request: ManifestChangeRequest,
        *,
        expected_version: int,
        principal: Principal,
    ) -> ManifestChangeRequest: ...

    async def publish_manifest_change(
        self,
        request: ManifestChangeRequest,
        published_manifest: SemanticManifest,
        *,
        expected_request_version: int,
        expected_manifest_version: int,
        principal: Principal,
    ) -> ManifestChangeRequest: ...


class ManifestChangeService:
    def __init__(
        self,
        gateway: ManifestChangeGateway,
        *,
        catalog_provider: Callable[[], Awaitable[SemanticCatalog]],
    ):
        self.gateway = gateway
        self.catalog_provider = catalog_provider

    async def create_draft(
        self,
        command: CreateManifestChange,
        *,
        principal: Principal,
    ) -> ManifestChangeRequest:
        subject, tenant = self._identity(principal)
        self._require_scope(principal, "ontology:edit")
        published = await self.gateway.get_published_manifest()
        if (
            published.version != command.base_version
            or published.manifest_id != command.document.manifest_id
        ):
            raise StaleChangeVersionError("manifest version is stale")
        request = ManifestChangeRequest(
            reason=command.reason,
            base_version=command.base_version,
            document=command.document,
            change_id=uuid4().hex,
            tenant_id=tenant,
            content_hash=command.document.content_hash,
            created_by_subject=subject,
        )
        return await self.gateway.create_manifest_change(request, principal=principal)

    async def get(
        self,
        change_id: str,
        *,
        principal: Principal,
    ) -> ManifestChangeRequest:
        self._identity(principal)
        self._require_scope(principal, "ontology:read")
        return await self._load(change_id, principal)

    async def submit(
        self,
        change_id: str,
        *,
        expected_version: int,
        principal: Principal,
    ) -> ManifestChangeRequest:
        subject, _ = self._identity(principal)
        self._require_scope(principal, "ontology:edit")
        request = await self._load(change_id, principal)
        if request.created_by_subject != subject:
            raise ChangeAccessError("manifest change is unavailable")
        self._require_version(request, expected_version)
        if request.status != "draft":
            raise InvalidChangeTransitionError(
                f"cannot submit manifest change in {request.status} state"
            )
        now = _now()
        pending = request.model_copy(
            update={
                "status": "pending_review",
                "submitted_at": now,
                "updated_at": now,
                "version": request.version + 1,
            }
        )
        return await self.gateway.update_manifest_change(
            pending,
            expected_version=expected_version,
            principal=principal,
        )

    async def approve(
        self,
        change_id: str,
        *,
        expected_request_version: int,
        expected_manifest_version: int,
        principal: Principal,
    ) -> ManifestChangeRequest:
        subject, _ = self._identity(principal)
        self._require_scope(principal, "ontology:approve")
        request = await self._load(change_id, principal)
        self._require_version(request, expected_request_version)
        if expected_manifest_version != request.base_version:
            raise StaleChangeVersionError("manifest version is stale")
        if request.status != "pending_review":
            raise InvalidChangeTransitionError(
                f"cannot approve manifest change in {request.status} state"
            )
        if request.created_by_subject == subject:
            raise SelfApprovalError("authors cannot approve their own manifest changes")

        now = _now()
        published_document = publish_manifest_document(request.document)
        compile_ontology_context(published_document)
        catalog = await self.catalog_provider()
        validate_manifest_cube_contract(published_document, catalog)
        approved = request.model_copy(
            update={
                "status": "published",
                "reviewed_by_subject": subject,
                "reviewed_at": now,
                "updated_at": now,
                "version": request.version + 1,
            }
        )
        return await self.gateway.publish_manifest_change(
            approved,
            published_document,
            expected_request_version=expected_request_version,
            expected_manifest_version=expected_manifest_version,
            principal=principal,
        )

    async def reject(
        self,
        change_id: str,
        *,
        expected_version: int,
        reason: str,
        principal: Principal,
    ) -> ManifestChangeRequest:
        subject, _ = self._identity(principal)
        self._require_scope(principal, "ontology:approve")
        normalized_reason = reason.strip() if isinstance(reason, str) else ""
        if not normalized_reason:
            raise ValueError("manifest rejection reason is required")
        request = await self._load(change_id, principal)
        self._require_version(request, expected_version)
        if request.status != "pending_review":
            raise InvalidChangeTransitionError(
                f"cannot reject manifest change in {request.status} state"
            )
        if request.created_by_subject == subject:
            raise SelfApprovalError("authors cannot reject their own manifest changes")
        now = _now()
        rejected = request.model_copy(
            update={
                "status": "rejected",
                "reviewed_by_subject": subject,
                "review_reason": normalized_reason,
                "reviewed_at": now,
                "updated_at": now,
                "version": request.version + 1,
            }
        )
        return await self.gateway.update_manifest_change(
            rejected,
            expected_version=expected_version,
            principal=principal,
        )

    async def _load(
        self,
        change_id: str,
        principal: Principal,
    ) -> ManifestChangeRequest:
        request = await self.gateway.get_manifest_change(change_id, principal=principal)
        if request.tenant_id != principal.tenant:
            raise ChangeAccessError("manifest change is unavailable")
        return request

    @staticmethod
    def _require_version(request: ManifestChangeRequest, expected_version: int) -> None:
        if request.version != expected_version:
            raise StaleChangeVersionError("manifest change version is stale")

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
            raise ChangeAccessError("manifest change is unavailable")


def publish_manifest_document(document: SemanticManifest) -> SemanticManifest:
    payload = semantic_manifest_document(document)
    payload["status"] = "published"
    payload["content_hash"] = semantic_manifest_content_hash(payload)
    return SemanticManifest.model_validate(payload)


def _now() -> datetime:
    return datetime.now(timezone.utc)


__all__ = [
    "CreateManifestChange",
    "ManifestChangeGateway",
    "ManifestChangeRequest",
    "ManifestChangeService",
    "ManifestChangeStatus",
    "publish_manifest_document",
]
