from __future__ import annotations

from datetime import date
from typing import Iterable

from app.ontology.contracts import DimensionBinding


class BindingResolutionError(ValueError):
    """A binding is missing or ambiguous for the requested time range."""


class DimensionBindingResolver:
    def __init__(self, bindings: Iterable[DimensionBinding]):
        self._bindings = tuple(bindings)
        self._validate_conflicts()

    def resolve(
        self,
        object_id: str,
        cube_member_id: str,
        valid_on: date,
    ) -> DimensionBinding:
        matches = [
            item
            for item in self._bindings
            if item.object_id == object_id
            and item.cube_member_id == cube_member_id
            and self._contains(item, valid_on)
        ]
        if not matches:
            raise BindingResolutionError(
                f"binding not found for {object_id} and {cube_member_id} on {valid_on.isoformat()}"
            )
        if len(matches) > 1:
            raise BindingResolutionError(
                f"overlapping bindings for {object_id} and {cube_member_id} on {valid_on.isoformat()}"
            )
        return matches[0]

    def resolve_period(
        self,
        object_id: str,
        cube_member_id: str,
        start_date: date,
        end_date: date,
    ) -> DimensionBinding:
        if end_date < start_date:
            raise BindingResolutionError("end_date must not precede start_date")
        matches = [
            item
            for item in self._bindings
            if item.object_id == object_id
            and item.cube_member_id == cube_member_id
            and item.valid_from <= start_date
            and (item.valid_to is None or item.valid_to >= end_date)
        ]
        if not matches:
            raise BindingResolutionError(
                "no binding covers requested period for "
                f"{object_id} and {cube_member_id}: "
                f"{start_date.isoformat()} to {end_date.isoformat()}"
            )
        if len(matches) > 1:
            raise BindingResolutionError(
                f"overlapping bindings cover requested period for {object_id} and {cube_member_id}"
            )
        return matches[0]

    def _validate_conflicts(self) -> None:
        binding_ids: set[str] = set()
        for binding in self._bindings:
            if binding.binding_id in binding_ids:
                raise BindingResolutionError(f"duplicate binding_id: {binding.binding_id}")
            binding_ids.add(binding.binding_id)

        for index, current in enumerate(self._bindings):
            for other in self._bindings[index + 1 :]:
                if current.cube_member_id != other.cube_member_id:
                    continue
                if not self._overlaps(current, other):
                    continue
                if current.object_id == other.object_id:
                    raise BindingResolutionError(
                        "overlapping bindings for "
                        f"{current.object_id} and {current.cube_member_id}: "
                        f"{current.binding_id}, {other.binding_id}"
                    )
                if current.cube_filter_value == other.cube_filter_value:
                    raise BindingResolutionError(
                        "Cube filter value conflict for "
                        f"{current.cube_member_id}={current.cube_filter_value}: "
                        f"{current.object_id}, {other.object_id}"
                    )

    @staticmethod
    def _contains(binding: DimensionBinding, valid_on: date) -> bool:
        return binding.valid_from <= valid_on and (
            binding.valid_to is None or valid_on <= binding.valid_to
        )

    @staticmethod
    def _overlaps(left: DimensionBinding, right: DimensionBinding) -> bool:
        left_end = left.valid_to or date.max
        right_end = right.valid_to or date.max
        return left.valid_from <= right_end and right.valid_from <= left_end
