from __future__ import annotations

from app.cube.contracts import EvidencePack
from app.evidence.contracts import Claim, HybridEvidencePack, SemanticAuditContext
from app.ontology.contracts import (
    BusinessObject,
    DimensionBinding,
    OntologyEvent,
    OntologyLink,
)


def compose_hybrid_evidence(
    *,
    cube_evidence: EvidencePack,
    ontology_objects: list[BusinessObject],
    ontology_links: list[OntologyLink],
    ontology_events: list[OntologyEvent],
    dimension_bindings: list[DimensionBinding],
    claims: list[Claim],
    semantic_audit: SemanticAuditContext | None = None,
) -> HybridEvidencePack:
    return HybridEvidencePack(
        cube_evidence=cube_evidence,
        semantic_audit=semantic_audit,
        ontology_objects=ontology_objects,
        ontology_links=ontology_links,
        ontology_events=ontology_events,
        dimension_bindings=dimension_bindings,
        claims=claims,
    )
