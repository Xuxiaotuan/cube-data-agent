from datetime import date

import pytest
from pydantic import ValidationError

from app.ontology.bindings import BindingResolutionError, DimensionBindingResolver
from app.ontology.contracts import DimensionBinding


def binding(
    binding_id: str,
    object_id: str,
    cube_filter_value: str,
    valid_from: date,
    valid_to: date | None,
    *,
    object_type: str = "region",
    cube_member_id: str = "sales.region",
) -> DimensionBinding:
    return DimensionBinding(
        binding_id=binding_id,
        object_id=object_id,
        object_type=object_type,
        cube_member_id=cube_member_id,
        cube_filter_value=cube_filter_value,
        valid_from=valid_from,
        valid_to=valid_to,
    )


def test_binding_rejects_reversed_validity():
    with pytest.raises(ValidationError, match="valid_to must not precede valid_from"):
        binding(
            "binding:bad",
            "region:cn-south",
            "华南",
            date(2026, 7, 31),
            date(2026, 7, 1),
        )


@pytest.mark.parametrize(
    ("object_type", "cube_member_id"),
    [
        ("region", "sales.product_category"),
        ("product_category", "sales.region"),
        ("campaign", "sales.region"),
        ("region", "inventory.warehouse"),
    ],
)
def test_binding_rejects_objects_or_members_outside_the_explicit_mapping(
    object_type, cube_member_id
):
    with pytest.raises(ValidationError):
        binding(
            "binding:invalid",
            "object:invalid",
            "value",
            date(2026, 1, 1),
            None,
            object_type=object_type,
            cube_member_id=cube_member_id,
        )


def test_binding_trims_stable_identifiers_and_filter_value():
    result = binding(
        "  binding:south  ",
        "  region:cn-south  ",
        "  华南  ",
        date(2026, 1, 1),
        None,
        cube_member_id="  sales.region  ",
    )

    assert result.binding_id == "binding:south"
    assert result.object_id == "region:cn-south"
    assert result.cube_member_id == "sales.region"
    assert result.cube_filter_value == "华南"


def test_resolver_rejects_overlapping_bindings_for_same_object_and_member():
    bindings = [
        binding(
            "binding:old",
            "region:cn-south",
            "华南",
            date(2020, 1, 1),
            date(2026, 7, 15),
        ),
        binding(
            "binding:new",
            "region:cn-south",
            "南区",
            date(2026, 7, 15),
            None,
        ),
    ]

    with pytest.raises(BindingResolutionError, match="overlapping bindings"):
        DimensionBindingResolver(bindings)


def test_resolver_rejects_same_cube_value_for_different_objects_during_overlap():
    bindings = [
        binding(
            "binding:south",
            "region:cn-south",
            "华南",
            date(2020, 1, 1),
            None,
        ),
        binding(
            "binding:east",
            "region:cn-east",
            "华南",
            date(2026, 1, 1),
            None,
        ),
    ]

    with pytest.raises(BindingResolutionError, match="Cube filter value conflict"):
        DimensionBindingResolver(bindings)


def test_resolver_rejects_duplicate_binding_ids_even_without_time_overlap():
    bindings = [
        binding(
            "binding:duplicate",
            "region:cn-south",
            "南区",
            date(2020, 1, 1),
            date(2025, 12, 31),
        ),
        binding(
            "binding:duplicate",
            "region:cn-south",
            "华南",
            date(2026, 1, 1),
            None,
        ),
    ]

    with pytest.raises(BindingResolutionError, match="duplicate binding_id"):
        DimensionBindingResolver(bindings)


def test_resolver_allows_historical_bindings_and_resolves_requested_date():
    resolver = DimensionBindingResolver(
        [
            binding(
                "binding:historical",
                "region:cn-south",
                "南区",
                date(2020, 1, 1),
                date(2025, 12, 31),
            ),
            binding(
                "binding:current",
                "region:cn-south",
                "华南",
                date(2026, 1, 1),
                None,
            ),
        ]
    )

    resolved = resolver.resolve("region:cn-south", "sales.region", date(2025, 7, 1))

    assert resolved.binding_id == "binding:historical"
    assert resolved.cube_filter_value == "南区"


def test_resolver_requires_one_binding_for_entire_requested_period():
    resolver = DimensionBindingResolver(
        [
            binding(
                "binding:historical",
                "region:cn-south",
                "南区",
                date(2020, 1, 1),
                date(2025, 12, 31),
            ),
            binding(
                "binding:current",
                "region:cn-south",
                "华南",
                date(2026, 1, 1),
                None,
            ),
        ]
    )

    with pytest.raises(BindingResolutionError, match="no binding covers requested period"):
        resolver.resolve_period(
            "region:cn-south",
            "sales.region",
            date(2025, 12, 1),
            date(2026, 1, 31),
        )


def test_resolver_fails_closed_when_binding_is_missing():
    resolver = DimensionBindingResolver([])

    with pytest.raises(BindingResolutionError, match="binding not found"):
        resolver.resolve("region:missing", "sales.region", date(2026, 7, 1))
