from __future__ import annotations

import hashlib
import json
from pathlib import Path
from typing import (
    TYPE_CHECKING,
    Annotated,
    Literal,
    Protocol,
    Self,
    get_args,
    runtime_checkable,
)

from pydantic import BaseModel, ConfigDict, Field, StringConstraints, model_validator

from app.ontology.contracts import CampaignEndedEarlyEvent, LinkType, ObjectType

if TYPE_CHECKING:
    from app.cube.catalog import SemanticCatalog


ManifestStr = Annotated[
    str,
    StringConstraints(strict=True, strip_whitespace=True, min_length=1),
]
ManifestId = Annotated[
    str,
    StringConstraints(
        strict=True,
        strip_whitespace=True,
        min_length=1,
        pattern=r"^[a-z][a-z0-9_-]*$",
    ),
]
ContentHash = Annotated[
    str,
    StringConstraints(strict=True, pattern=r"^[0-9a-f]{64}$"),
]

BUNDLED_SEMANTIC_MANIFEST_PATH = Path(__file__).with_name(
    "default_semantic_manifest.json"
)
MAX_ONTOLOGY_CONTEXT_CHARACTERS = 20_000
RUNTIME_SUPPORTED_OBJECT_TYPE_IDS = tuple(sorted(get_args(ObjectType)))
RUNTIME_SUPPORTED_RELATION_TYPE_IDS = tuple(sorted(get_args(LinkType)))
RUNTIME_SUPPORTED_EVENT_TYPE_IDS = tuple(
    sorted(get_args(CampaignEndedEarlyEvent.model_fields["event_type"].annotation))
)
RUNTIME_SUPPORTED_ACTION_TYPE_IDS = ("campaign_review_proposal",)


class ManifestContract(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)


class PropertyDefinition(ManifestContract):
    property_id: ManifestId
    name: ManifestStr
    description: ManifestStr
    data_type: Literal["string", "integer", "number", "boolean", "date", "datetime"]
    required: bool


class CapabilityDefinition(ManifestContract):
    capability_id: ManifestId
    name: ManifestStr
    description: ManifestStr
    outcome: ManifestStr
    object_type_ids: tuple[ManifestId, ...]
    relation_type_ids: tuple[ManifestId, ...]
    event_type_ids: tuple[ManifestId, ...]
    action_type_ids: tuple[ManifestId, ...]
    cube_semantic_ids: tuple[ManifestId, ...]
    rule_ids: tuple[ManifestId, ...]
    depends_on_capability_ids: tuple[ManifestId, ...]


class ObjectTypeDefinition(ManifestContract):
    object_type_id: ManifestId
    name: ManifestStr
    description: ManifestStr
    key_property: ManifestId
    properties: tuple[PropertyDefinition, ...]


class RelationTypeDefinition(ManifestContract):
    relation_type_id: ManifestId
    name: ManifestStr
    description: ManifestStr
    source_object_type_id: ManifestId
    target_object_type_id: ManifestId
    cardinality: Literal["one_to_one", "one_to_many", "many_to_one", "many_to_many"]
    properties: tuple[PropertyDefinition, ...] = ()


class EventTypeDefinition(ManifestContract):
    event_type_id: ManifestId
    name: ManifestStr
    description: ManifestStr
    subject_object_type_id: ManifestId
    properties: tuple[PropertyDefinition, ...]


class ActionTypeDefinition(ManifestContract):
    action_type_id: ManifestId
    name: ManifestStr
    description: ManifestStr
    target_object_type_id: ManifestId
    required_scope: ManifestStr
    confirmation_required: bool
    rule_ids: tuple[ManifestId, ...]


class CubeMeasureDefinition(ManifestContract):
    semantic_id: ManifestId
    cube_member_id: ManifestStr
    name: ManifestStr
    description: ManifestStr
    data_type: Literal["integer", "number"] | None = None
    aggregation: ManifestStr | None = None
    currency: ManifestStr | None = None
    required_filter: ManifestStr | None = None
    caveats: tuple[ManifestStr, ...] = ()


class CubeDimensionDefinition(ManifestContract):
    semantic_id: ManifestId
    cube_member_id: ManifestStr
    name: ManifestStr
    description: ManifestStr
    data_type: Literal["string", "integer", "number", "boolean", "date", "datetime"] | None = None
    usage: ManifestStr | None = None


class CubeQueryConstraints(ManifestContract):
    required_time_range: bool
    default_measure: ManifestStr
    default_time_dimension: ManifestStr
    allowed_granularities: tuple[Literal["day", "week", "month", "quarter", "year"], ...]
    preferred_dimensions: tuple[ManifestStr, ...]
    forbidden_dimensions: tuple[ManifestStr, ...]
    max_measures: int = Field(gt=0, strict=True)
    max_dimensions: int = Field(gt=0, strict=True)
    max_rows: int = Field(gt=0, strict=True)
    timezone: ManifestStr
    supported_intents: tuple[ManifestId, ...]


class CubeSemanticCatalog(ManifestContract):
    view: ManifestId
    authority: ManifestStr
    measures: tuple[CubeMeasureDefinition, ...]
    dimensions: tuple[CubeDimensionDefinition, ...]
    constraints: CubeQueryConstraints


class SemanticBindingDefinition(ManifestContract):
    binding_id: ManifestId
    object_type_id: ManifestId
    property_id: ManifestId
    cube_semantic_id: ManifestId


class SemanticRuleDefinition(ManifestContract):
    rule_id: ManifestId
    name: ManifestStr
    description: ManifestStr
    claim_type: Literal["fact", "association", "hypothesis", "recommendation", "action"]


class SemanticExampleDefinition(ManifestContract):
    example_id: ManifestId
    question: ManifestStr
    capability_id: ManifestId
    expected_behavior: ManifestStr


class SemanticManifest(ManifestContract):
    manifest_id: ManifestId
    version: int = Field(gt=0, strict=True)
    status: Literal["draft", "published", "rejected"]
    name: ManifestStr
    owner: ManifestStr
    content_hash: ContentHash
    capabilities: tuple[CapabilityDefinition, ...]
    object_types: tuple[ObjectTypeDefinition, ...]
    relation_types: tuple[RelationTypeDefinition, ...]
    event_types: tuple[EventTypeDefinition, ...]
    action_types: tuple[ActionTypeDefinition, ...]
    cube_semantics: CubeSemanticCatalog
    bindings: tuple[SemanticBindingDefinition, ...]
    rules: tuple[SemanticRuleDefinition, ...]
    examples: tuple[SemanticExampleDefinition, ...]

    @model_validator(mode="before")
    @classmethod
    def validate_declared_content_hash(cls, value):
        if isinstance(value, dict):
            declared_hash = value.get("content_hash")
            if declared_hash != semantic_manifest_content_hash(value):
                raise ValueError("content_hash does not match the semantic manifest content")
        return value

    @model_validator(mode="after")
    def validate_manifest(self) -> Self:
        capabilities = _unique_index(self.capabilities, "capability_id")
        object_types = _unique_index(self.object_types, "object_type_id")
        relation_types = _unique_index(self.relation_types, "relation_type_id")
        event_types = _unique_index(self.event_types, "event_type_id")
        action_types = _unique_index(self.action_types, "action_type_id")
        measure_semantics = _unique_index(self.cube_semantics.measures, "semantic_id")
        dimension_semantics = _unique_index(self.cube_semantics.dimensions, "semantic_id")
        cube_semantics = measure_semantics | dimension_semantics
        if len(cube_semantics) != len(measure_semantics) + len(dimension_semantics):
            raise ValueError("duplicate semantic_id across Cube measures and dimensions")
        measure_members = _unique_values(
            self.cube_semantics.measures, "cube_member_id", "Cube measure member"
        )
        dimension_members = _unique_values(
            self.cube_semantics.dimensions, "cube_member_id", "Cube dimension member"
        )
        constraints = self.cube_semantics.constraints
        _require_reference(
            constraints.default_measure,
            measure_members,
            "Cube constraints default_measure",
        )
        _require_reference(
            constraints.default_time_dimension,
            dimension_members,
            "Cube constraints default_time_dimension",
        )
        _require_references(
            constraints.preferred_dimensions,
            dimension_members,
            "Cube constraints preferred_dimensions",
        )
        _require_references(
            constraints.forbidden_dimensions,
            dimension_members,
            "Cube constraints forbidden_dimensions",
        )
        rules = _unique_index(self.rules, "rule_id")
        _unique_index(self.bindings, "binding_id")
        binding_targets: set[tuple[str, str]] = set()
        for binding in self.bindings:
            target = (binding.object_type_id, binding.property_id)
            if target in binding_targets:
                raise ValueError(
                    "ambiguous binding for object property "
                    f"{binding.object_type_id}.{binding.property_id}"
                )
            binding_targets.add(target)
        _unique_index(self.examples, "example_id")

        property_ids: dict[str, set[str]] = {}
        for object_type in self.object_types:
            properties = _unique_index(object_type.properties, "property_id")
            property_ids[object_type.object_type_id] = set(properties)
            _require_reference(
                object_type.key_property,
                properties,
                f"object type {object_type.object_type_id} key_property",
            )
        for relation in self.relation_types:
            _unique_index(relation.properties, "property_id")
            _require_reference(
                relation.source_object_type_id,
                object_types,
                f"relation {relation.relation_type_id} source_object_type_id",
            )
            _require_reference(
                relation.target_object_type_id,
                object_types,
                f"relation {relation.relation_type_id} target_object_type_id",
            )
        for event in self.event_types:
            _unique_index(event.properties, "property_id")
            _require_reference(
                event.subject_object_type_id,
                object_types,
                f"event {event.event_type_id} subject_object_type_id",
            )
        for action in self.action_types:
            _require_reference(
                action.target_object_type_id,
                object_types,
                f"action {action.action_type_id} target_object_type_id",
            )
            _require_references(
                action.rule_ids,
                rules,
                f"action {action.action_type_id} rule_ids",
            )
        for binding in self.bindings:
            _require_reference(
                binding.object_type_id,
                object_types,
                f"binding {binding.binding_id} object_type_id",
            )
            _require_reference(
                binding.property_id,
                property_ids[binding.object_type_id],
                f"binding {binding.binding_id} property_id",
            )
            _require_reference(
                binding.cube_semantic_id,
                cube_semantics,
                f"binding {binding.binding_id} cube_semantic_id",
            )
        for capability in self.capabilities:
            label = f"capability {capability.capability_id}"
            _require_references(capability.object_type_ids, object_types, f"{label} object_type_ids")
            _require_references(
                capability.relation_type_ids, relation_types, f"{label} relation_type_ids"
            )
            _require_references(capability.event_type_ids, event_types, f"{label} event_type_ids")
            _require_references(
                capability.action_type_ids, action_types, f"{label} action_type_ids"
            )
            _require_references(
                capability.cube_semantic_ids,
                cube_semantics,
                f"{label} cube_semantic_ids",
            )
            _require_references(capability.rule_ids, rules, f"{label} rule_ids")
            _require_references(
                capability.depends_on_capability_ids,
                capabilities,
                f"{label} depends_on_capability_ids",
            )
            if capability.capability_id in capability.depends_on_capability_ids:
                raise ValueError(f"{label} must not depend on itself")
        for example in self.examples:
            _require_reference(
                example.capability_id,
                capabilities,
                f"example {example.example_id} capability_id",
            )

        return self


class ManifestIdentity(ManifestContract):
    manifest_id: ManifestId
    version: int = Field(gt=0, strict=True)
    content_hash: ContentHash


class BusinessModelContext(ManifestContract):
    object_types: tuple[ObjectTypeDefinition, ...]
    relation_types: tuple[RelationTypeDefinition, ...]
    event_types: tuple[EventTypeDefinition, ...]


class CubeSemanticsContext(ManifestContract):
    catalog: CubeSemanticCatalog
    bindings: tuple[SemanticBindingDefinition, ...]


class RuntimeSupportContext(ManifestContract):
    object_type_ids: tuple[ManifestId, ...]
    relation_type_ids: tuple[ManifestId, ...]
    event_type_ids: tuple[ManifestId, ...]
    action_type_ids: tuple[ManifestId, ...]


class OntologyContextEnvelope(ManifestContract):
    identity: ManifestIdentity
    capabilities: tuple[CapabilityDefinition, ...]
    business_model: BusinessModelContext
    cube_semantics: CubeSemanticsContext
    action_policies: tuple[ActionTypeDefinition, ...]
    rules: tuple[SemanticRuleDefinition, ...]
    runtime_support: RuntimeSupportContext


class OntologyContextLimitError(ValueError):
    pass


@runtime_checkable
class PublishedManifestProvider(Protocol):
    async def get_published_manifest(self) -> SemanticManifest: ...


def semantic_manifest_content_hash(manifest: SemanticManifest | dict) -> str:
    if isinstance(manifest, SemanticManifest):
        payload = manifest.model_dump(
            mode="json",
            exclude={"content_hash"},
            exclude_unset=True,
        )
    else:
        payload = {key: value for key, value in manifest.items() if key != "content_hash"}
    canonical = json.dumps(
        payload,
        ensure_ascii=False,
        sort_keys=True,
        separators=(",", ":"),
    )
    return hashlib.sha256(canonical.encode("utf-8")).hexdigest()


def semantic_manifest_document(manifest: SemanticManifest) -> dict:
    return manifest.model_dump(mode="json", exclude_unset=True)


def load_bundled_semantic_manifest(
    path: Path = BUNDLED_SEMANTIC_MANIFEST_PATH,
) -> SemanticManifest:
    payload = json.loads(path.read_text(encoding="utf-8"))
    manifest = SemanticManifest.model_validate(payload)
    if manifest.status != "published":
        raise ValueError("bundled semantic manifest must be published")
    return manifest


def compile_ontology_context(
    manifest: SemanticManifest,
    *,
    max_characters: int = MAX_ONTOLOGY_CONTEXT_CHARACTERS,
) -> OntologyContextEnvelope:
    if max_characters <= 0:
        raise ValueError("max_characters must be positive")
    envelope = OntologyContextEnvelope(
        identity=ManifestIdentity(
            manifest_id=manifest.manifest_id,
            version=manifest.version,
            content_hash=manifest.content_hash,
        ),
        capabilities=manifest.capabilities,
        business_model=BusinessModelContext(
            object_types=manifest.object_types,
            relation_types=manifest.relation_types,
            event_types=manifest.event_types,
        ),
        cube_semantics=CubeSemanticsContext(
            catalog=manifest.cube_semantics,
            bindings=manifest.bindings,
        ),
        action_policies=manifest.action_types,
        rules=manifest.rules,
        runtime_support=RuntimeSupportContext(
            object_type_ids=RUNTIME_SUPPORTED_OBJECT_TYPE_IDS,
            relation_type_ids=RUNTIME_SUPPORTED_RELATION_TYPE_IDS,
            event_type_ids=RUNTIME_SUPPORTED_EVENT_TYPE_IDS,
            action_type_ids=RUNTIME_SUPPORTED_ACTION_TYPE_IDS,
        ),
    )
    character_count = len(envelope.model_dump_json())
    if character_count > max_characters:
        raise OntologyContextLimitError(
            f"compiled ontology context has {character_count} Unicode characters; "
            f"limit is {max_characters}"
        )
    return envelope


def validate_manifest_cube_contract(
    manifest: SemanticManifest,
    catalog: "SemanticCatalog",
) -> None:
    cube = manifest.cube_semantics
    if not catalog.has_view(cube.view):
        raise ValueError(f"unknown Cube view: {cube.view}")

    for definition in cube.measures:
        member = catalog.member(cube.view, definition.cube_member_id)
        if member is None:
            raise ValueError(f"unknown Cube measure: {definition.cube_member_id}")
        if member.kind != "measure":
            raise ValueError(f"Cube measure has wrong kind: {definition.cube_member_id}")
        if definition.data_type is None:
            raise ValueError(
                f"Cube measure data type is required: {definition.cube_member_id}"
            )
        if definition.data_type != member.member_type:
            raise ValueError(
                f"Cube measure data type mismatch: {definition.cube_member_id}"
            )
        ai_context = catalog.member_ai_context(cube.view, definition.cube_member_id)
        actual_aggregation = (ai_context.get("constraints") or {}).get("aggregation")
        if actual_aggregation is not None and definition.aggregation is None:
            raise ValueError(
                f"Cube measure aggregation is required: {definition.cube_member_id}"
            )
        if definition.aggregation is not None and definition.aggregation != actual_aggregation:
            raise ValueError(
                f"Cube measure aggregation mismatch: {definition.cube_member_id}"
            )
        actual_measure_constraints = ai_context.get("constraints") or {}
        for field in ("required_filter", "currency"):
            expected = getattr(definition, field)
            actual = actual_measure_constraints.get(field)
            if actual is not None and expected is None:
                raise ValueError(
                    f"Cube measure {field} is required: {definition.cube_member_id}"
                )
            if expected is not None and expected != actual:
                raise ValueError(
                    f"Cube measure {field} mismatch: {definition.cube_member_id}"
                )

    for definition in cube.dimensions:
        member = catalog.member(cube.view, definition.cube_member_id)
        if member is None:
            raise ValueError(f"unknown Cube dimension: {definition.cube_member_id}")
        if member.kind != "dimension":
            raise ValueError(f"Cube dimension has wrong kind: {definition.cube_member_id}")
        if definition.data_type is None:
            raise ValueError(f"Cube dimension type is required: {definition.cube_member_id}")
        compatible_types = (
            {"date", "datetime"} if member.member_type == "time" else {member.member_type}
        )
        if definition.data_type not in compatible_types:
            raise ValueError(f"Cube dimension type mismatch: {definition.cube_member_id}")

    constraints = cube.constraints
    default_time_dimension = catalog.member(cube.view, constraints.default_time_dimension)
    if (
        default_time_dimension is None
        or default_time_dimension.kind != "dimension"
        or default_time_dimension.member_type != "time"
    ):
        raise ValueError("default_time_dimension must be a Cube time dimension")

    actual_constraints = catalog.view_ai_context(cube.view)
    for field in (
        "required_time_range",
        "default_measure",
        "default_time_dimension",
        "allowed_granularities",
        "preferred_dimensions",
        "forbidden_dimensions",
        "supported_intents",
    ):
        if field not in actual_constraints:
            raise ValueError(f"Cube metadata is missing constraint: {field}")
        expected = getattr(constraints, field)
        actual = actual_constraints[field]
        if isinstance(expected, tuple):
            actual = tuple(actual) if isinstance(actual, list) else actual
        if expected != actual:
            raise ValueError(f"Cube constraint mismatch: {field}")

    default_measure_context = catalog.member_ai_context(
        cube.view,
        constraints.default_measure,
    )
    cube_timezone = (default_measure_context.get("constraints") or {}).get("timezone")
    if cube_timezone is not None and constraints.timezone != cube_timezone:
        raise ValueError("Cube constraint mismatch: timezone")


def _unique_index(values: tuple[ManifestContract, ...], field: str) -> dict[str, ManifestContract]:
    index: dict[str, ManifestContract] = {}
    for value in values:
        identifier = getattr(value, field)
        if identifier in index:
            raise ValueError(f"duplicate {field}: {identifier}")
        index[identifier] = value
    return index


def _require_reference(identifier: str, index, label: str) -> None:
    if identifier not in index:
        raise ValueError(f"{label} references unknown id: {identifier}")


def _require_references(identifiers: tuple[str, ...], index, label: str) -> None:
    for identifier in identifiers:
        _require_reference(identifier, index, label)


def _unique_values(values: tuple[ManifestContract, ...], field: str, label: str) -> set[str]:
    result: set[str] = set()
    for value in values:
        item = getattr(value, field)
        if item in result:
            raise ValueError(f"duplicate {label}: {item}")
        result.add(item)
    return result


__all__ = [
    "BUNDLED_SEMANTIC_MANIFEST_PATH",
    "MAX_ONTOLOGY_CONTEXT_CHARACTERS",
    "ActionTypeDefinition",
    "BusinessModelContext",
    "CapabilityDefinition",
    "CubeDimensionDefinition",
    "CubeMeasureDefinition",
    "CubeQueryConstraints",
    "CubeSemanticCatalog",
    "CubeSemanticsContext",
    "EventTypeDefinition",
    "ManifestIdentity",
    "ObjectTypeDefinition",
    "OntologyContextEnvelope",
    "OntologyContextLimitError",
    "PropertyDefinition",
    "PublishedManifestProvider",
    "RUNTIME_SUPPORTED_ACTION_TYPE_IDS",
    "RUNTIME_SUPPORTED_EVENT_TYPE_IDS",
    "RUNTIME_SUPPORTED_OBJECT_TYPE_IDS",
    "RUNTIME_SUPPORTED_RELATION_TYPE_IDS",
    "RelationTypeDefinition",
    "RuntimeSupportContext",
    "SemanticBindingDefinition",
    "SemanticExampleDefinition",
    "SemanticManifest",
    "SemanticRuleDefinition",
    "compile_ontology_context",
    "load_bundled_semantic_manifest",
    "semantic_manifest_content_hash",
    "semantic_manifest_document",
    "validate_manifest_cube_contract",
]
