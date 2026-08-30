from __future__ import annotations

from datetime import date
from typing import Annotated, Literal, Self
from zoneinfo import ZoneInfo

from pydantic import (
    AwareDatetime,
    BaseModel,
    ConfigDict,
    Field,
    StringConstraints,
    field_validator,
    model_validator,
)

ObjectType = Literal["region", "product_category", "campaign"]
BindableObjectType = Literal["region", "product_category"]
LinkType = Literal["campaign_active_in_region", "campaign_targets_product_category"]
CertificationStatus = Literal["draft", "certified", "deprecated"]
NonEmptyStr = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1)]
_BUSINESS_TIME_ZONE = ZoneInfo("Asia/Shanghai")


class StrictContract(BaseModel):
    model_config = ConfigDict(extra="forbid")


class ValidityContract(StrictContract):
    valid_from: date
    valid_to: date | None

    @model_validator(mode="after")
    def validate_validity(self) -> Self:
        if self.valid_to is not None and self.valid_to < self.valid_from:
            raise ValueError("valid_to must not precede valid_from")
        return self


class RegionObject(ValidityContract):
    object_type: Literal["region"]
    object_id: NonEmptyStr
    name: NonEmptyStr


class ProductCategoryObject(ValidityContract):
    object_type: Literal["product_category"]
    object_id: NonEmptyStr
    name: NonEmptyStr


class CampaignObject(ValidityContract):
    object_type: Literal["campaign"]
    object_id: NonEmptyStr
    name: NonEmptyStr


BusinessObject = Annotated[
    RegionObject | ProductCategoryObject | CampaignObject,
    Field(discriminator="object_type"),
]


class OntologyLink(ValidityContract):
    link_id: NonEmptyStr
    link_type: LinkType
    source_object_id: NonEmptyStr
    target_object_id: NonEmptyStr


class CampaignEndedEarlyEvent(ValidityContract):
    event_type: Literal["campaign_ended_early"]
    event_id: NonEmptyStr
    campaign_id: NonEmptyStr
    occurred_at: AwareDatetime
    planned_end_on: date
    actual_end_on: date

    @model_validator(mode="after")
    def validate_early_end(self) -> Self:
        if self.actual_end_on >= self.planned_end_on:
            raise ValueError("actual_end_on must precede planned_end_on")
        occurred_on = self.occurred_at.astimezone(_BUSINESS_TIME_ZONE).date()
        if occurred_on != self.actual_end_on:
            raise ValueError("occurred_at date must equal actual_end_on")
        valid_to = self.valid_to or date.max
        if not self.valid_from <= occurred_on <= valid_to:
            raise ValueError("occurred_at must fall within validity interval")
        return self


OntologyEvent = Annotated[CampaignEndedEarlyEvent, Field(discriminator="event_type")]


class MetricReference(ValidityContract):
    metric_id: NonEmptyStr
    cube_member_id: Literal["sales.net_revenue"]
    display_name: NonEmptyStr
    owner: NonEmptyStr
    certification_status: CertificationStatus

    @field_validator("cube_member_id", mode="before")
    @classmethod
    def normalize_cube_member_id(cls, value: object) -> object:
        return value.strip() if isinstance(value, str) else value


class DimensionBinding(ValidityContract):
    binding_id: NonEmptyStr
    object_id: NonEmptyStr
    object_type: BindableObjectType
    cube_member_id: Literal["sales.region", "sales.product_category"]
    cube_filter_value: NonEmptyStr

    @field_validator("cube_member_id", mode="before")
    @classmethod
    def normalize_cube_member_id(cls, value: object) -> object:
        return value.strip() if isinstance(value, str) else value

    @model_validator(mode="after")
    def validate_explicit_mapping(self) -> Self:
        allowed_member = {
            "region": "sales.region",
            "product_category": "sales.product_category",
        }[self.object_type]
        if self.cube_member_id != allowed_member:
            raise ValueError(
                "dimension binding must map region to sales.region or "
                "product_category to sales.product_category"
            )
        return self
