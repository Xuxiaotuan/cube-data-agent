# Cube-Frozen L5 Vertical Slice

## Business question

The acceptance slice asks:

> Why did South China sales change in July 2026, is the change associated with a
> campaign ending early, and can the user request a campaign review that executes
> only after authorized confirmation?

## Slice contents

- Objects: `Region`, `ProductCategory`, and `Campaign`.
- Links: campaign active in region and campaign targets product category.
- Event: campaign ended early.
- Metric reference: `sales.net_revenue`, stored only as a Cube member pointer
  with ownership and certification metadata.
- Dimension bindings: Ontology object IDs to existing Cube filter values.
- Action: `campaign_review`.

All objects, links, events, metric references, and bindings have explicit
validity intervals. Hybrid composition fails closed for missing or overlapping
bindings, mismatched Cube filters, invalid time overlap, or unknown evidence
references.

## Execution path

```text
AgentScope
  -> Cube Capability -> Cube REST -> EvidencePack
  -> Ontology Capability -> PostgreSQL RLS -> object/link/event evidence
  -> Hybrid Evidence validator -> sourced Claims
  -> Action Proposal -> signed HTTP confirmation -> campaign_review
```

Cube remains frozen and authoritative for analytical values. The Local Ontology
is authoritative only for business context and actions. Confirmation is not an
Agent tool.

## Completion criteria

1. Existing Cube behavior and contracts remain unchanged.
2. Objects, links, events, and bindings come from real local PostgreSQL.
3. The Ontology role cannot read analytical tables or bypass RLS.
4. Hybrid Claims reference valid Cube and Ontology evidence.
5. Fact, association, hypothesis, and recommendation remain distinct.
6. Signed identity, authorization, optimistic versioning, and idempotency protect
   Action confirmation.
7. Deterministic HTTP/SSE produces exactly one persisted review after duplicate
   confirmation.
8. Real-model behavior is reported as a separate evidence level.

The slice is a POC acceptance case, not proof of a generic enterprise ontology,
complete causal reasoning, or production readiness.
