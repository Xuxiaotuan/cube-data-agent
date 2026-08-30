from enum import StrEnum
from typing import Annotated, Literal, Self

from pydantic import BaseModel, ConfigDict, Field, StringConstraints, model_validator


NonEmptyStr = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1)]


class ActionStatus(StrEnum):
    AWAITING_CONFIRMATION = "awaiting_confirmation"
    APPROVED = "approved"
    EXECUTING = "executing"
    SUCCEEDED = "succeeded"
    FAILED = "failed"
    CANCELLED = "cancelled"


class ActionRecord(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True, revalidate_instances="always")

    action_id: NonEmptyStr
    action_type: Literal["campaign_review"] = "campaign_review"
    status: ActionStatus
    campaign_id: NonEmptyStr
    recommendation_claim_id: NonEmptyStr
    reason: NonEmptyStr
    owner_tenant: NonEmptyStr
    created_by_subject: NonEmptyStr
    confirmed_by: NonEmptyStr | None = None
    confirmed_from_version: int | None = Field(default=None, gt=0)
    cancelled_by: NonEmptyStr | None = None
    cancelled_from_version: int | None = Field(default=None, gt=0)
    idempotency_key: NonEmptyStr
    external_action_id: NonEmptyStr | None = None
    failure_code: NonEmptyStr | None = None
    version: int = Field(gt=0)

    @model_validator(mode="after")
    def validate_state_fields(self) -> Self:
        has_confirmation = self.confirmed_by is not None and self.confirmed_from_version is not None
        has_no_confirmation = self.confirmed_by is None and self.confirmed_from_version is None
        has_cancellation = self.cancelled_by is not None and self.cancelled_from_version is not None
        has_no_cancellation = self.cancelled_by is None and self.cancelled_from_version is None
        has_no_terminal_result = self.external_action_id is None and self.failure_code is None

        valid = False
        if self.status is ActionStatus.AWAITING_CONFIRMATION:
            valid = has_no_confirmation and has_no_cancellation and has_no_terminal_result
        elif self.status is ActionStatus.CANCELLED:
            valid = has_no_confirmation and has_cancellation and has_no_terminal_result
        elif self.status in {ActionStatus.APPROVED, ActionStatus.EXECUTING}:
            valid = has_confirmation and has_no_cancellation and has_no_terminal_result
        elif self.status is ActionStatus.SUCCEEDED:
            valid = (
                has_confirmation
                and has_no_cancellation
                and self.external_action_id is not None
                and self.failure_code is None
            )
        elif self.status is ActionStatus.FAILED:
            valid = (
                has_confirmation
                and has_no_cancellation
                and self.failure_code is not None
                and self.external_action_id is None
            )
        if not valid:
            raise ValueError("action state fields are inconsistent")
        return self


class ActionCommandResult(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)

    outcome: Literal["succeeded", "failed", "reconciliation_required"]
    action: ActionRecord

    @model_validator(mode="after")
    def validate_outcome(self) -> Self:
        expected_outcome = {
            ActionStatus.SUCCEEDED: "succeeded",
            ActionStatus.FAILED: "failed",
            ActionStatus.APPROVED: "reconciliation_required",
            ActionStatus.EXECUTING: "reconciliation_required",
        }.get(self.action.status)
        if self.outcome != expected_outcome:
            raise ValueError("outcome must match action status")
        return self
