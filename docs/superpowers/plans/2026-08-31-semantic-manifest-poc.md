# Semantic Manifest POC implementation plan

## Objective

Add a versioned, published Semantic Manifest to the existing AgentScope + Cube + PostgreSQL Local Ontology POC. Load the complete business model into Agent context while continuing to query business instances and Cube data on demand.

## Global constraints

- Keep AgentScope, Cube, PostgreSQL, Hybrid Evidence, Claim validation, Action Service, and the current governance workbench.
- Do not add a graph database, vector database, external Foundry dependency, retrieval layer, plugin platform, or self-publishing LLM behavior.
- The manifest is the shared source for Agent context, runtime validation, UI projections, and audit metadata.
- POC context contains definitions only; object instances, events, and Cube result rows remain tool-loaded.
- All new behavior is test-first. Preserve unrelated untracked files.
- No commit, push, merge, or deployment without a separate explicit request.

## Public POC contract

`GET /ontology/manifest` returns the current published manifest as JSON. The manifest contains:

- `manifest_id`, `version`, `status`, `name`, `owner`, `content_hash`
- `capabilities`
- `object_types`
- `relation_types`
- `event_types`
- `action_types`
- `cube_semantics`
- `bindings`
- `rules`
- `examples`

`GET /ontology/context` returns a compiled `OntologyContextEnvelope` containing the immutable manifest identity plus compact capability, business-model, Cube-semantic, action-policy, and rule sections. The compiled JSON must be at most 20,000 Unicode characters.

POC editing uses the existing change-request governance model. Published manifests are immutable. Agent turns pin one manifest version.

## Task 1: Manifest contracts, validation, storage, and read API

- Add strict Pydantic contracts for every manifest section.
- Validate unique IDs and all cross-references.
- Add a versioned PostgreSQL JSONB store and published-version read path.
- Add an immutable bundled v1 manifest fallback/seed for local POC startup.
- Add `GET /ontology/manifest` and relevant unit/integration tests.

## Task 2: Context compiler and AgentScope integration

- Compile the manifest into `OntologyContextEnvelope`.
- Enforce the 20,000-character limit.
- Cache the published compiled envelope and pin it for each turn.
- Inject it into the AgentScope system context before tool selection.
- Record manifest identity in turn state, trace, answer card, Evidence, and Hybrid Evidence.
- Ensure tool/runtime validators remain authoritative even if the model ignores prompt instructions.

## Task 3: Manifest-driven generic validation

- Add generic object, relation, event, binding, and action definition validation against the manifest.
- Retain current typed sales objects as a compatibility-free migration target only where a specialized action handler needs them.
- New relation definitions must not require editing Agent prompts.
- Ambiguous bindings and illegal relation endpoints fail fast.

## Task 4: POC semantic content

- Define four capabilities: sales lookup, driver analysis, campaign impact analysis, campaign review.
- Define region, product category, campaign, sales channel, and customer segment object types.
- Define at least eight relationships, four events, and two governed actions.
- Include current Cube sales members, constraints, and bindings.
- Include examples and rules separating facts, associations, hypotheses, and recommendations.

## Task 5: Capability workbench

- Add capability/business-graph view switching to `--ontology`.
- Show a capability list, capability semantics (`what it does` and `outcome`), execution graph, and outcome graph.
- Link capability dependencies to the existing business topology.
- Show published manifest version and content hash.
- Keep large collections searchable and bounded.
- Preserve current keyboard/focus and governance interactions.

## Task 6: Governance and editing

- Extend the current draft/review/publish workflow to manifest sections.
- Editor changes create a new draft version; reviewer publishes or rejects.
- Agent continues using the previous published version until publication succeeds.
- Record subject, tenant, reason, base version, and content hash.

## Task 7: Evidence and safety

- Add manifest ID/version/hash and capability ID to result audit metadata.
- Reject claims not allowed by the selected capability.
- Keep association-to-causation separation.
- Keep action confirmation, scope, idempotency, and precondition checks in code.
- Degrade to verified Cube facts when manifest or hybrid validation fails.

## Task 8: Verification and documentation

- Contract, compiler, store, runtime, evidence, action, and static UI tests.
- At least 20 fixed business questions covering lookup, decomposition, business context, and action boundaries.
- Full offline suite, local PostgreSQL/Cube vertical slice, and real browser multi-turn acceptance.
- Update README architecture, boundaries, capability view, business graph, and real conversation screenshots.
