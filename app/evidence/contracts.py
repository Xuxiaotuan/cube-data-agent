from __future__ import annotations

from typing import Annotated, Any, Literal

from pydantic import BaseModel, ConfigDict, Field, field_validator, model_validator

from app.cube.contracts import EvidencePack, ResultEvidence
from app.ontology.contracts import (
    CampaignEndedEarlyEvent,
    CampaignObject,
    DimensionBinding,
    OntologyLink,
    ProductCategoryObject,
    RegionObject,
)

ClaimType = Literal["fact", "association", "hypothesis", "recommendation"]
FactKind = Literal["cube_observation", "ontology_observation"]
RelationshipKind = Literal[
    "temporal_association",
    "dimension_association",
    "temporal_dimension_association",
]


class FrozenDict(dict[str, Any]):
    """A JSON-serializable dict that rejects in-place mutation."""

    @staticmethod
    def _immutable(*args: object, **kwargs: object) -> None:
        raise TypeError("frozen mapping cannot be mutated")

    __setitem__ = _immutable
    __delitem__ = _immutable
    clear = _immutable
    pop = _immutable
    popitem = _immutable
    setdefault = _immutable
    update = _immutable
    __ior__ = _immutable


def _freeze_json(value: Any) -> Any:
    if isinstance(value, dict):
        return FrozenDict({str(key): _freeze_json(item) for key, item in value.items()})
    if isinstance(value, (list, tuple)):
        return tuple(_freeze_json(item) for item in value)
    return value


class FrozenResultEvidence(ResultEvidence):
    model_config = ConfigDict(extra="forbid", frozen=True, validate_default=True)

    columns: tuple[str, ...] = ()
    rows: tuple[dict[str, Any], ...] = ()

    @field_validator("rows", mode="after")
    @classmethod
    def freeze_rows(cls, value: tuple[dict[str, Any], ...]) -> tuple[dict[str, Any], ...]:
        return tuple(_freeze_json(row) for row in value)


class FrozenEvidencePack(EvidencePack):
    model_config = ConfigDict(extra="forbid", frozen=True, validate_default=True)

    query_summary: dict[str, Any] = Field(default_factory=dict)
    result_sets: tuple[FrozenResultEvidence, ...] = ()
    key_values: dict[str, Any] = Field(default_factory=dict)
    calculations: dict[str, Any] = Field(default_factory=dict)
    time_range: tuple[str, ...] = ()
    semantic_context: dict[str, Any] = Field(default_factory=dict)
    warnings: tuple[str, ...] = ()

    @field_validator("result_sets", mode="before")
    @classmethod
    def copy_result_sets(cls, value: object) -> object:
        if not isinstance(value, (list, tuple)):
            return value
        return tuple(
            FrozenResultEvidence.model_validate(
                item.model_dump() if isinstance(item, BaseModel) else item
            )
            for item in value
        )

    @field_validator(
        "query_summary",
        "key_values",
        "calculations",
        "semantic_context",
        mode="after",
    )
    @classmethod
    def freeze_mapping(cls, value: dict[str, Any]) -> dict[str, Any]:
        return _freeze_json(value)


class FrozenRegionObject(RegionObject):
    model_config = ConfigDict(extra="forbid", frozen=True)


class FrozenProductCategoryObject(ProductCategoryObject):
    model_config = ConfigDict(extra="forbid", frozen=True)


class FrozenCampaignObject(CampaignObject):
    model_config = ConfigDict(extra="forbid", frozen=True)


FrozenBusinessObject = Annotated[
    FrozenRegionObject | FrozenProductCategoryObject | FrozenCampaignObject,
    Field(discriminator="object_type"),
]


class FrozenOntologyLink(OntologyLink):
    model_config = ConfigDict(extra="forbid", frozen=True)


class FrozenCampaignEndedEarlyEvent(CampaignEndedEarlyEvent):
    model_config = ConfigDict(extra="forbid", frozen=True)


class FrozenDimensionBinding(DimensionBinding):
    model_config = ConfigDict(extra="forbid", frozen=True)


class Claim(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)

    id: str = Field(min_length=1)
    type: ClaimType
    evidence_refs: tuple[str, ...] = ()
    depends_on_claim_ids: tuple[str, ...] = ()
    requires_confirmation: bool = False
    fact_kind: FactKind | None = None
    relationship_kind: RelationshipKind | None = None
    statement: str | None = Field(default=None, min_length=1)

    @model_validator(mode="after")
    def validate_claim_shape(self) -> Claim:
        if self.statement is not None and not self.statement.strip():
            raise ValueError("statement must not be blank")
        if self.statement is not None and self.statement.splitlines() != [self.statement]:
            raise ValueError("statement must be single-line")
        if self.type == "fact":
            if self.fact_kind is None:
                raise ValueError("fact requires a structured fact_kind")
            if self.relationship_kind is not None or self.statement is not None:
                raise ValueError("fact accepts only fact_kind semantics")
        elif self.type == "association":
            if self.relationship_kind is None:
                raise ValueError("association requires a structured relationship_kind")
            if self.fact_kind is not None or self.statement is not None:
                raise ValueError("association accepts only relationship_kind semantics")
        else:
            if self.statement is None:
                raise ValueError(f"{self.type} requires a statement")
            if self.fact_kind is not None or self.relationship_kind is not None:
                raise ValueError(f"{self.type} cannot declare fact or relationship semantics")
        return self


class SemanticAuditContext(BaseModel):
    """Immutable identity of the governed semantic model used for one analysis."""

    model_config = ConfigDict(extra="forbid", frozen=True)

    manifest_id: str = Field(min_length=1)
    manifest_version: int = Field(gt=0)
    manifest_hash: str = Field(pattern=r"^[0-9a-f]{64}$")
    capability_id: str = Field(min_length=1)


def _model_payloads(value: object) -> object:
    if not isinstance(value, (list, tuple)):
        return value
    return tuple(item.model_dump() if isinstance(item, BaseModel) else item for item in value)


class HybridEvidencePack(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True, validate_default=True)

    cube_evidence: FrozenEvidencePack
    semantic_audit: SemanticAuditContext | None = None
    ontology_objects: tuple[FrozenBusinessObject, ...] = ()
    ontology_links: tuple[FrozenOntologyLink, ...] = ()
    ontology_events: tuple[FrozenCampaignEndedEarlyEvent, ...] = ()
    dimension_bindings: tuple[FrozenDimensionBinding, ...] = ()
    claims: tuple[Claim, ...] = ()
    warnings: tuple[str, ...] = ()

    @field_validator("cube_evidence", mode="before")
    @classmethod
    def copy_cube_evidence(cls, value: object) -> object:
        if isinstance(value, BaseModel):
            return value.model_dump()
        return value

    @field_validator(
        "ontology_objects",
        "ontology_links",
        "ontology_events",
        "dimension_bindings",
        "claims",
        mode="before",
    )
    @classmethod
    def copy_nested_models(cls, value: object) -> object:
        return _model_payloads(value)

    @model_validator(mode="after")
    def validate_cross_fields(self) -> HybridEvidencePack:
        from app.evidence.validation import validate_hybrid_evidence

        validate_hybrid_evidence(self)
        return self
