from collections.abc import Callable
from urllib.parse import unquote
from uuid import uuid4

from app.actions.contracts import ActionCommandResult, ActionRecord, ActionStatus
from app.actions.store import ActionStore
from app.auth import Principal
from app.evidence.composer import compose_hybrid_evidence
from app.evidence.contracts import HybridEvidencePack
from app.evidence.rendering import render_claim
from app.ontology.contracts import CampaignEndedEarlyEvent
from app.ontology.gateway import (
    DefinitiveOntologyActionError,
    OntologyGateway,
    UncertainOntologyActionError,
)


class InvalidRecommendationError(ValueError):
    pass


class IdempotencyConflictError(ValueError):
    pass


class MissingSubjectError(ValueError):
    pass


class ActionAccessError(PermissionError):
    pass


class StaleActionVersionError(RuntimeError):
    pass


class InvalidActionTransitionError(RuntimeError):
    pass


class ActionService:
    def __init__(
        self,
        *,
        store: ActionStore,
        gateway: OntologyGateway,
        authorize: Callable[[Principal, ActionRecord], bool],
    ):
        self.store = store
        self.gateway = gateway
        self.authorize = authorize

    def propose(
        self,
        *,
        evidence_pack: HybridEvidencePack,
        recommendation_claim_id: str,
        principal: Principal,
        idempotency_key: str,
    ) -> ActionRecord:
        subject, tenant = self._identity(principal)
        self._revalidate_evidence(evidence_pack)
        recommendation = next(
            (
                claim
                for claim in evidence_pack.claims
                if claim.id == recommendation_claim_id and claim.type == "recommendation"
            ),
            None,
        )
        if recommendation is None:
            raise InvalidRecommendationError(
                "campaign_review requires a recommendation from validated hybrid evidence"
            )
        campaign_id = self._campaign_id_from_recommendation(
            evidence_pack,
            recommendation_claim_id=recommendation.id,
        )

        proposed = ActionRecord(
            action_id=uuid4().hex,
            status=ActionStatus.AWAITING_CONFIRMATION,
            campaign_id=campaign_id,
            recommendation_claim_id=recommendation.id,
            reason=render_claim(recommendation),
            owner_tenant=tenant,
            created_by_subject=subject,
            idempotency_key=idempotency_key,
            version=1,
        )
        persisted = self.store.create_or_get(proposed)
        if (
            persisted.campaign_id != proposed.campaign_id
            or persisted.recommendation_claim_id != proposed.recommendation_claim_id
            or persisted.reason != proposed.reason
            or persisted.owner_tenant != proposed.owner_tenant
            or persisted.created_by_subject != proposed.created_by_subject
        ):
            raise IdempotencyConflictError("idempotency key belongs to another proposal")
        return persisted

    async def confirm(
        self,
        action_id: str,
        *,
        principal: Principal,
        expected_version: int,
    ) -> ActionCommandResult:
        action = self._load_authorized(action_id, principal)
        subject = self._subject(principal)
        if action.version != expected_version:
            if action.confirmed_by == subject and action.confirmed_from_version == expected_version:
                return self._command_result(action)
            raise StaleActionVersionError("action version is stale")
        if action.status is not ActionStatus.AWAITING_CONFIRMATION:
            raise InvalidActionTransitionError(
                f"cannot confirm action in {action.status.value} state"
            )

        approved = action.model_copy(
            update={
                "status": ActionStatus.APPROVED,
                "confirmed_by": subject,
                "confirmed_from_version": action.version,
                "version": action.version + 1,
            }
        )
        if not self.store.replace(approved, expected_version=action.version):
            return self._concurrent_confirmation(action.action_id, subject, expected_version)

        executing = approved.model_copy(
            update={
                "status": ActionStatus.EXECUTING,
                "version": approved.version + 1,
            }
        )
        self._replace(executing, expected_version=approved.version)

        return await self._dispatch(executing, principal=principal)

    async def reconcile(
        self,
        action_id: str,
        *,
        principal: Principal,
        expected_version: int,
    ) -> ActionCommandResult:
        action = self._load_authorized(action_id, principal)
        if action.version != expected_version:
            raise StaleActionVersionError("action version is stale")
        if action.status not in {ActionStatus.APPROVED, ActionStatus.EXECUTING}:
            raise InvalidActionTransitionError(
                f"cannot reconcile action in {action.status.value} state"
            )

        try:
            remote = await self.gateway.get_campaign_review_result(
                idempotency_key=action.idempotency_key,
                principal=principal,
            )
        except DefinitiveOntologyActionError:
            return self._fail(action)
        except UncertainOntologyActionError:
            executing = self._mark_executing(action)
            return ActionCommandResult(
                outcome="reconciliation_required",
                action=executing,
            )

        if remote.status in {"not_found", "unknown"}:
            executing = self._mark_executing(action)
            return ActionCommandResult(
                outcome="reconciliation_required",
                action=executing,
            )

        if remote.status == "failed":
            return self._fail(action)
        return self._succeed(action, external_action_id=remote.external_action_id)

    def cancel(
        self,
        action_id: str,
        *,
        principal: Principal,
        expected_version: int,
    ) -> ActionRecord:
        action = self._load_authorized(action_id, principal)
        subject = self._subject(principal)
        if action.version != expected_version:
            if (
                action.cancelled_by == subject
                and action.cancelled_from_version == expected_version
                and action.status is ActionStatus.CANCELLED
            ):
                return action
            raise StaleActionVersionError("action version is stale")
        if action.status is not ActionStatus.AWAITING_CONFIRMATION:
            raise InvalidActionTransitionError(
                f"cannot cancel action in {action.status.value} state"
            )
        cancelled = action.model_copy(
            update={
                "status": ActionStatus.CANCELLED,
                "cancelled_by": subject,
                "cancelled_from_version": action.version,
                "version": action.version + 1,
            }
        )
        self._replace(cancelled, expected_version=action.version)
        return cancelled

    def get(self, action_id: str, *, principal: Principal) -> ActionRecord:
        return self._load_authorized(action_id, principal)

    @staticmethod
    def _revalidate_evidence(evidence_pack: HybridEvidencePack) -> None:
        compose_hybrid_evidence(
            cube_evidence=evidence_pack.cube_evidence,
            ontology_objects=evidence_pack.ontology_objects,
            ontology_links=evidence_pack.ontology_links,
            ontology_events=evidence_pack.ontology_events,
            dimension_bindings=evidence_pack.dimension_bindings,
            claims=evidence_pack.claims,
        )

    @staticmethod
    def _campaign_id_from_recommendation(
        evidence_pack: HybridEvidencePack,
        *,
        recommendation_claim_id: str,
    ) -> str:
        claims_by_id = {claim.id: claim for claim in evidence_pack.claims}
        recommendation = claims_by_id[recommendation_claim_id]
        ancestors = []
        pending = list(recommendation.depends_on_claim_ids)
        visited: set[str] = set()
        while pending:
            claim_id = pending.pop()
            if claim_id in visited:
                continue
            visited.add(claim_id)
            claim = claims_by_id.get(claim_id)
            if claim is None:
                continue
            ancestors.append(claim)
            pending.extend(claim.depends_on_claim_ids)

        event_ids = {
            unquote(evidence_ref.removeprefix("ontology:event:"))
            for claim in ancestors
            if claim.type == "association"
            for evidence_ref in claim.evidence_refs
            if evidence_ref.startswith("ontology:event:")
        }
        events_by_id = {
            event.event_id: event
            for event in evidence_pack.ontology_events
            if isinstance(event, CampaignEndedEarlyEvent)
        }
        events = [events_by_id[event_id] for event_id in event_ids if event_id in events_by_id]
        if len(events) != 1:
            raise InvalidRecommendationError(
                "campaign_review recommendation must depend on exactly one campaign event"
            )
        return events[0].campaign_id

    def _load_authorized(self, action_id: str, principal: Principal) -> ActionRecord:
        subject, tenant = self._identity(principal)
        action = self.store.get(action_id)
        if (
            action is None
            or action.owner_tenant != tenant
            or action.created_by_subject != subject
            or not self.authorize(principal, action)
        ):
            raise ActionAccessError("action unavailable")
        return action

    @staticmethod
    def _subject(principal: Principal) -> str:
        return ActionService._identity(principal)[0]

    @staticmethod
    def _identity(principal: Principal) -> tuple[str, str]:
        subject = principal.subject
        tenant = principal.tenant
        if not subject or subject != subject.strip() or not tenant or tenant != tenant.strip():
            raise MissingSubjectError("stable principal subject and tenant are required")
        return subject, tenant

    def _concurrent_confirmation(
        self, action_id: str, subject: str, expected_version: int
    ) -> ActionCommandResult:
        current = self.store.get(action_id)
        if (
            current is not None
            and current.confirmed_by == subject
            and current.confirmed_from_version == expected_version
        ):
            return self._command_result(current)
        raise StaleActionVersionError("action version is stale")

    async def _dispatch(
        self,
        action: ActionRecord,
        *,
        principal: Principal,
    ) -> ActionCommandResult:
        try:
            external_action_id = await self.gateway.execute_campaign_review(
                campaign_id=action.campaign_id,
                reason=action.reason,
                idempotency_key=action.idempotency_key,
                principal=principal,
            )
        except DefinitiveOntologyActionError:
            return self._fail(action)
        except UncertainOntologyActionError:
            return ActionCommandResult(
                outcome="reconciliation_required",
                action=action,
            )
        return self._succeed(action, external_action_id=external_action_id)

    def _mark_executing(self, action: ActionRecord) -> ActionRecord:
        if action.status is ActionStatus.EXECUTING:
            return action
        executing = action.model_copy(
            update={
                "status": ActionStatus.EXECUTING,
                "version": action.version + 1,
            }
        )
        self._replace(executing, expected_version=action.version)
        return executing

    def _succeed(
        self,
        action: ActionRecord,
        *,
        external_action_id: str | None,
    ) -> ActionCommandResult:
        succeeded = action.model_copy(
            update={
                "status": ActionStatus.SUCCEEDED,
                "external_action_id": external_action_id,
                "failure_code": None,
                "version": action.version + 1,
            }
        )
        self._replace(succeeded, expected_version=action.version)
        return ActionCommandResult(outcome="succeeded", action=succeeded)

    def _fail(self, action: ActionRecord) -> ActionCommandResult:
        failed = action.model_copy(
            update={
                "status": ActionStatus.FAILED,
                "external_action_id": None,
                "failure_code": "ontology_action_failed",
                "version": action.version + 1,
            }
        )
        self._replace(failed, expected_version=action.version)
        return ActionCommandResult(outcome="failed", action=failed)

    @staticmethod
    def _command_result(action: ActionRecord) -> ActionCommandResult:
        outcome = {
            ActionStatus.SUCCEEDED: "succeeded",
            ActionStatus.FAILED: "failed",
            ActionStatus.APPROVED: "reconciliation_required",
            ActionStatus.EXECUTING: "reconciliation_required",
        }.get(action.status)
        if outcome is None:
            raise InvalidActionTransitionError(
                f"action in {action.status.value} state has no command result"
            )
        return ActionCommandResult(outcome=outcome, action=action)

    def _replace(self, action: ActionRecord, *, expected_version: int) -> None:
        if not self.store.replace(action, expected_version=expected_version):
            raise StaleActionVersionError("action version is stale")
