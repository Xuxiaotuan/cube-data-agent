from __future__ import annotations

from datetime import date, datetime, timezone
from typing import Any, Literal

from pydantic import Field

from app.ontology.contracts import NonEmptyStr, StrictContract

OntologyTargetKind = Literal["object", "link", "event", "binding", "metric_reference"]
OntologyChangeStatus = Literal["draft", "pending_review", "approved", "rejected"]


class OntologySource(StrictContract):
    kind: OntologyTargetKind
    target_id: NonEmptyStr
    version: int = Field(gt=0)
    payload: dict[str, Any]


class OntologySourceContext(StrictContract):
    objects: list[OntologySource] = Field(default_factory=list)
    links: list[OntologySource] = Field(default_factory=list)
    events: list[OntologySource] = Field(default_factory=list)
    bindings: list[OntologySource] = Field(default_factory=list)


class OntologySourceDetail(OntologySource):
    context: OntologySourceContext = Field(default_factory=OntologySourceContext)


class OntologyImpactPreview(StrictContract):
    changed_fields: tuple[NonEmptyStr, ...]
    referenced_object_ids: tuple[NonEmptyStr, ...] = ()
    valid_from: date
    valid_to: date | None


class CreateOntologyChange(StrictContract):
    target_kind: OntologyTargetKind
    target_id: NonEmptyStr
    base_version: int = Field(gt=0)
    proposed_payload: dict[str, Any]
    reason: NonEmptyStr
    source_run_id: str | None = None
    source_evidence_id: str | None = None


class ReviewOntologyChange(StrictContract):
    change_id: NonEmptyStr
    expected_version: int = Field(gt=0)
    review_reason: NonEmptyStr


class OntologyChangeRequest(CreateOntologyChange):
    change_id: NonEmptyStr
    status: OntologyChangeStatus = "draft"
    tenant_id: NonEmptyStr
    created_by_subject: NonEmptyStr
    reviewed_by_subject: NonEmptyStr | None = None
    review_reason: NonEmptyStr | None = None
    created_at: datetime = Field(default_factory=lambda: datetime.now(timezone.utc))
    updated_at: datetime = Field(default_factory=lambda: datetime.now(timezone.utc))
    submitted_at: datetime | None = None
    reviewed_at: datetime | None = None
    impact_preview: OntologyImpactPreview | None = None
    version: int = Field(default=1, gt=0)
