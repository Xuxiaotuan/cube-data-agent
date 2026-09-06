from __future__ import annotations

from datetime import date
from typing import Literal, Protocol, Self, runtime_checkable

from pydantic import BaseModel, ConfigDict, model_validator

from app.auth import Principal
from app.ontology.change_contracts import (
    OntologyChangeRequest,
    OntologySource,
    OntologyTargetKind,
)
from app.ontology.contracts import (
    BusinessObject,
    DimensionBinding,
    MetricReference,
    OntologyEvent,
    OntologyLink,
    ObjectType,
)
from app.ontology.manifest import SemanticManifest


class DefinitiveOntologyActionError(RuntimeError):
    """The action was rejected before, or definitively by, the remote system."""


class UncertainOntologyActionError(RuntimeError):
    """The remote action outcome is unknown and must be reconciled."""


class CampaignReviewResult(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)

    status: Literal["succeeded", "failed", "unknown", "not_found"]
    external_action_id: str | None = None

    @model_validator(mode="after")
    def validate_external_action_id(self) -> Self:
        if self.status == "succeeded" and not self.external_action_id:
            raise ValueError("external_action_id is required for succeeded review")
        if self.status != "succeeded" and self.external_action_id is not None:
            raise ValueError("external_action_id is allowed only for succeeded review")
        return self


@runtime_checkable
class OntologyGateway(Protocol):
    async def get_published_manifest(self) -> SemanticManifest: ...

    async def list_sources(
        self,
        target_kind: OntologyTargetKind | None = None,
        *,
        principal: Principal,
    ) -> list[OntologySource]: ...

    async def get_source(
        self,
        target_kind: OntologyTargetKind,
        target_id: str,
        *,
        principal: Principal,
    ) -> OntologySource: ...

    async def create_change(
        self,
        request: OntologyChangeRequest,
        *,
        principal: Principal,
    ) -> OntologyChangeRequest: ...

    async def get_change(
        self,
        change_id: str,
        *,
        principal: Principal,
    ) -> OntologyChangeRequest: ...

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

    async def search_objects(
        self,
        query: str,
        *,
        object_types: set[ObjectType] | None = None,
        principal: Principal,
    ) -> list[BusinessObject]: ...

    async def get_object(self, object_id: str, *, principal: Principal) -> BusinessObject: ...

    async def list_links(
        self,
        object_id: str,
        *,
        valid_on: date | None = None,
        principal: Principal,
    ) -> list[OntologyLink]: ...

    async def list_events(
        self,
        object_id: str,
        *,
        start_date: date,
        end_date: date,
        principal: Principal,
    ) -> list[OntologyEvent]: ...

    async def get_dimension_bindings(
        self,
        object_ids: set[str],
        *,
        principal: Principal,
    ) -> list[DimensionBinding]: ...

    async def get_metric_reference(
        self,
        cube_member_id: str,
        *,
        principal: Principal,
    ) -> MetricReference: ...

    async def execute_campaign_review(
        self,
        campaign_id: str,
        reason: str,
        idempotency_key: str,
        principal: Principal,
    ) -> str: ...

    async def get_campaign_review_result(
        self,
        idempotency_key: str,
        principal: Principal,
    ) -> CampaignReviewResult: ...
