from __future__ import annotations

from datetime import date, datetime
from typing import Any

from app.ontology.manifest import PropertyDefinition, SemanticManifest


class ManifestRuntimeValidator:
    """Validate generic business payloads against one pinned manifest version."""

    def __init__(self, manifest: SemanticManifest):
        self.manifest = manifest
        self.object_types = {
            item.object_type_id: item for item in manifest.object_types
        }
        self.relation_types = {
            item.relation_type_id: item for item in manifest.relation_types
        }
        self.event_types = {item.event_type_id: item for item in manifest.event_types}
        self.action_types = {
            item.action_type_id: item for item in manifest.action_types
        }
        self.capabilities = {
            item.capability_id: item for item in manifest.capabilities
        }

    def validate_object(
        self,
        object_type_id: str,
        properties: dict[str, Any],
    ) -> dict[str, Any]:
        definition = self._get(self.object_types, object_type_id, "object type")
        self._validate_properties(definition.properties, properties)
        return dict(properties)

    def validate_relation(
        self,
        relation_type_id: str,
        *,
        source_object_type_id: str,
        target_object_type_id: str,
        properties: dict[str, Any],
    ) -> dict[str, Any]:
        definition = self._get(self.relation_types, relation_type_id, "relation type")
        if (
            definition.source_object_type_id != source_object_type_id
            or definition.target_object_type_id != target_object_type_id
        ):
            raise ValueError("relation endpoints do not match the semantic manifest")
        self._validate_properties(definition.properties, properties)
        return dict(properties)

    def validate_event(
        self,
        event_type_id: str,
        *,
        subject_object_type_id: str,
        properties: dict[str, Any],
    ) -> dict[str, Any]:
        definition = self._get(self.event_types, event_type_id, "event type")
        if definition.subject_object_type_id != subject_object_type_id:
            raise ValueError("event subject does not match the semantic manifest")
        self._validate_properties(definition.properties, properties)
        return dict(properties)

    def require_action(self, capability_id: str, action_type_id: str) -> None:
        self._get(self.action_types, action_type_id, "action type")
        selected = self._get(self.capabilities, capability_id, "capability")
        pending = [selected]
        visited: set[str] = set()
        allowed: set[str] = set()
        while pending:
            capability = pending.pop()
            if capability.capability_id in visited:
                continue
            visited.add(capability.capability_id)
            allowed.update(capability.action_type_ids)
            pending.extend(
                self.capabilities[dependency]
                for dependency in capability.depends_on_capability_ids
            )
        if action_type_id not in allowed:
            raise ValueError(
                f"semantic capability {capability_id} does not allow action {action_type_id}"
            )

    @staticmethod
    def _get(index: dict[str, Any], item_id: str, label: str) -> Any:
        try:
            return index[item_id]
        except KeyError:
            raise ValueError(f"unknown {label}: {item_id}") from None

    @classmethod
    def _validate_properties(
        cls,
        definitions: tuple[PropertyDefinition, ...],
        properties: dict[str, Any],
    ) -> None:
        by_id = {item.property_id: item for item in definitions}
        unknown = set(properties) - set(by_id)
        if unknown:
            raise ValueError("unknown properties: " + ", ".join(sorted(unknown)))
        missing = {
            item.property_id
            for item in definitions
            if item.required and item.property_id not in properties
        }
        if missing:
            raise ValueError("missing required properties: " + ", ".join(sorted(missing)))
        for property_id, value in properties.items():
            cls._validate_value(by_id[property_id], value)

    @staticmethod
    def _validate_value(definition: PropertyDefinition, value: Any) -> None:
        data_type = definition.data_type
        valid = False
        if data_type == "string":
            valid = isinstance(value, str)
        elif data_type == "integer":
            valid = isinstance(value, int) and not isinstance(value, bool)
        elif data_type == "number":
            valid = isinstance(value, (int, float)) and not isinstance(value, bool)
        elif data_type == "boolean":
            valid = isinstance(value, bool)
        elif data_type == "date":
            try:
                valid = isinstance(value, date) or (
                    isinstance(value, str) and bool(date.fromisoformat(value))
                )
            except ValueError:
                valid = False
        elif data_type == "datetime":
            try:
                valid = isinstance(value, datetime) or (
                    isinstance(value, str) and bool(datetime.fromisoformat(value))
                )
            except ValueError:
                valid = False
        if not valid:
            raise ValueError(
                f"property {definition.property_id} must have type {definition.data_type}"
            )
