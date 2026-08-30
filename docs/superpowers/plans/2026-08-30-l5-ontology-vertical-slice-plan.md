# L5 Vertical Slice Verification Plan

**Goal:** Reproduce the South China July 2026 campaign-analysis and controlled
review scenario through the public application boundary.

## Required path

1. Start PostgreSQL, Cube, and the standard FastAPI lifespan.
2. Query South China July sales only through Cube REST.
3. Read the campaign, region binding, link, and early-end event through Local
   Ontology under a tenant-scoped principal.
4. Compose Hybrid Evidence and reject any unsupported or causal Claim.
5. Produce a `campaign_review` proposal without executing it.
6. Confirm through signed JWT and the public Action API with current version.
7. Repeat confirmation and prove one PostgreSQL review row.
8. Prove the complete Action audit sequence and resource shutdown.

## Required evidence

- Cube query ID and source row.
- Ontology object, link, event, and binding IDs.
- Claim IDs with resolvable evidence references.
- Proposal ID and public status transitions.
- PostgreSQL operation ID and one-row idempotency assertion.
- Audit state sequence.
- Separate live-model routing result.

## Exclusions

This plan does not authorize changes to `cube/**`, `app/cube/**`, `skills/**`, or
`data/init.sql`. It does not claim complete causal inference, production identity,
distributed persistence, or high availability.
