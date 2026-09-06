# Review closure — 2026-09-06

User approved all findings in the preceding review. Work in the existing dirty
`codex/semantic-manifest-poc` checkout; preserve prior work. No commit, push,
destructive cleanup, new framework, or Foundry dependency. Baseline snapshot:
`/tmp/cube-optimization-nRtcxe` (source/tests only, no credentials).

## Work packages and acceptance

1. Query/runtime: supported-type default search; pre-execution Cube member guard
   and exact output guard; explicit structured analysis plan plus verified object
   bindings; small versioned object-reference conversation memory revalidated on use;
   live tool progress and verified hybrid claim chunks, not fake token streaming.
2. Manifest governance: no missing-table/empty bootstrap fallback at runtime;
   explicit initialization; validate manifest Cube members/types/critical constraints
   against current Cube metadata before publication; definition-only/runtime support
   status exposed honestly. Test fail-closed and publication-before-write boundaries.
3. Evidence: concrete query-row facts and event details, periods and numerical change,
   deterministic evidence-based wording, no causal inference from overlap; distinct
   period/source labels. Test independently calculated values and missing evidence.
4. UI: one capability node with grouped dependencies (not fake execution order),
   wrapped accessible nodes and usable small screens; structured definition editor
   for capabilities, objects, relations, events, actions, bindings and rules using
   existing draft/review/publication flow. Clearly mark definition-only types.
5. Evaluation: execute the fixed business question set (offline contract integration
   plus opt-in real model/data mode), fail instead of xfail on contract violations;
   test capability selection, constraints, evidence, arithmetic and action boundaries.
6. Integration: focused tests, full Python/JS suites, real local dependencies and UI
   when available, README reflecting current contracts and limitations. Never equate
   offline fixtures to live model/business accuracy.

## Integration contracts / decisions

| Packages | Shared boundary | Decision |
| --- | --- | --- |
| 1 / 2 | Manifest compiled context | Preserve existing catalog; expose supported definitions separately. |
| 1 / 3 | Hybrid rendering | Keep render_hybrid_answer(pack); add per-claim render support, root owns runtime integration. |
| 2 / 4 | Governance API | Keep full-document draft protocol; root integrates API changes if necessary. |
| 1 / 5 | Toolkit and Cube workflow | Explicit plan is optional, existing no-argument tool remains valid for inferred requests. |
| All | Source ownership | Separate files per worker; root coordinates shared changes and reviews diffs. |

This is continuation of approved in-place work, not a new worktree or architecture.
Definition editing does not install executable actions or manufacture instance data.

## Progress

| Package | Implementation / evidence | Status |
| --- | --- | --- |
| Query/runtime | Default supported-type search; full bundle pre-load member guard; exact result keys; pinned semantic-ID mapping; explicit plan + verified bindings; every comparison interval must fit binding validity; compact versioned references | Implemented; regression tests passed |
| Manifest governance | Read-only fail-closed reads; explicit initializer; live Cube contract validation before startup/publication; runtime support catalog | Implemented; real PostgreSQL and Cube checks passed |
| Evidence | Concrete rows/periods/comparisons/events; only matching query-event periods may be described as overlapping; verified claim-block output | Implemented; original independent-review reproductions now pass |
| UI | Structured definition editor; dependent selector refresh; collision-free IDs; single dependency root/group layout; 320–1266px checks; real screenshots | Implemented; browser and JS checks passed |
| Evaluation | 20 labelled cases: 17 Agent questions + 3 independent command boundaries; executable offline and live harness; failures not xfailed | Harness implemented; live autonomous acceptance NOT passed |
| Documentation | Current contracts, explicit initialization, streaming/memory boundaries, editable-definition limits and actual screenshots | Updated |

### Fresh verification

- Full offline Python: **492 passed, 74 skipped**. Skips include explicitly opt-in live dependencies.
- Actual local PostgreSQL/Cube/ASGI-SSE/action vertical slice: **123 passed**.
- Ruff, compileall, both JavaScript suites, JS syntax, lock check, Compose config and diff check passed.
- Browser: real July 2026 sales query returned **576,508 CNY**; chart/table agree; clicking the south-region row opens **151,528 CNY** and its date range/metric definition. No browser error logs in this test.
- Explicit initializer: first isolated deployment initializes, second does not overwrite. Original Docker volumes were not used or altered.
- Independent review: July-only binding now blocks prior-month query with **zero loads**; June-only evidence no longer claims to contain a July event.

### Live acceptance — still open

Latest real AgentScope + DeepSeek + Cube + PostgreSQL run: **9/17 Agent cases passed, 8 failed**. The other 3 dataset cases only check independent-command boundaries and are not live model/action execution successes.

Failed IDs: `sales-lookup-03`, `driver-analysis-01`, `driver-analysis-02`,
`campaign-impact-01` through `campaign-impact-05`. Some turns exhaust their
iteration budget; one completes with Cube evidence but without the required
validated hybrid evidence. Earlier run passed 10/17, so this is not a stable
accuracy claim or a verified improvement from model-visible progress.

The deterministic semantic-ID mismatch (`sales_region` vs `sales.region`) was
reproduced and fixed. A bounded follow-up added compact evidence progress, but
autonomous routing/finalization still did not meet the contract. Iteration
exhaustion now fails explicitly instead of summarizing or persisting unfinished
work. Do not increase limits, hide failures or reinstate fixed routing merely to
make the score pass. Further work needs a focused convergence design and repeat
acceptance, not additional architecture layers.

Raw per-case report (no credentials):
`/tmp/cube-optimization-nRtcxe/live-business-final-report.json`.

No commit, push, branch switch or original-container cleanup performed.
Temporary verification app and the isolated `cube-review-20260906` Compose services
were stopped at handoff; test volumes were retained. Port 8000 has no listener.

## Follow-up: requested all-pass acceptance

Reproduced and fixed three concrete defects without raising the business iteration
limit: explicit order-count/trend plans were overwritten by the recipe's revenue;
period comparison compiled only one period; a validated completion signal in the
last iteration had no reserved tool-free answer pass. Added five regression cases
using real workflow / AgentScope machinery, including streamed final output and
truthful comparison fallback. Empty current-period results never promote previous
numbers to current key values. Tool descriptions now state period/context semantics;
the Agent receives its remaining decision budget, without forced success.

The offline south-order question's labelled plan now uses metric_lookup as the
question requests, not period_comparison as a workaround for the old measure bug.
Live assertions additionally require the requested measures to exist in returned
evidence. Existing completion, hybrid, action and arithmetic checks remain intact.

Fresh offline result: **497 passed, 74 skipped**. With local dependencies enabled,
the full non-model suite is **537 passed, 34 live_llm items deselected**, without
skips. Both JS suites, Ruff, compileall, lock, Compose config and diff checks passed.
The real model run on the stronger
contract: **11/17 passed, 6 failed**; three command-boundary checks are separate.
This is not a like-for-like accuracy comparison with the earlier weaker assertions.

| Failed cases | Observed failure |
| --- | --- |
| driver-analysis-01, driver-analysis-04 | Final evidence lacks requested measures after multiple Cube calls |
| campaign-impact-01, campaign-impact-03, campaign-impact-05 | Hybrid validation failed; turn completed with degraded Cube-only evidence |
| campaign-impact-04 | Repeated object searches exhaust the business iteration limit |

Evidence: `/tmp/cube-live-closure-validated.json` and
`/tmp/cube-live-closure-validated.log`. The all-pass objective remains **open**.
Stopped repeated live attempts after two effective corrections still failed, as
requested by the workspace working rules; no assertion weakening or blind limit
increase. Independent review confirms that subsequent Cube calls overwrite the
previous evidence pack. Next correction needs immutable per-invocation evidence,
explicit final evidence selection, and actionable sanitized validation failures.
Do not naively merge date envelopes, filters or metric keys across unrelated
queries; every association must retain its actual scope and date provenance.

No commit or push authorized or performed in this follow-up.
The last empty-current-period regression was fixed after the live run and verified
in both offline and real-local suites; the live model was not retried afterwards.

## Resumed closure: per-query evidence and actionable validation

On the user's renewed fix request, implemented eight regression cases and these
bounded corrections:

- Keep independent Cube result snapshots with unique query IDs. Public results
  retain every successful query; dates, filters and semantic context stay scoped
  to their own queries, with no synthetic union period or unqualified total.
- Select one complete bundle with `cube_evidence_id` for hybrid validation; use
  only bindings observed in its filters/results, retaining all raw retrieved
  evidence separately and keeping the existing validators unchanged.
- Cache identical successful Ontology reads within a turn only. Action-proposal
  evidence freezing and retry-after-error checks still apply.
- Return safe period/scope errors. A diagnosed three-dimension query exceeded
  the configured two-dimension Skill limit; `SkillDimensionLimitError` now
  provides the exact field and counts without exposing raw exception text.
- Independent review reproduced an empty-row calculation-reference failure in
  multi-query AnswerCard assembly. Preserve the selected hybrid bundle's key
  and calculation sources with their original query context; regression passes.

The first full real-model run reached **16/17**, with driver-analysis-01 stuck
retrying the dimension violation. A wire-level diagnostic reproduced that exact
constraint error. After the typed-error correction, the second full real-model
run passed **17/17 Agent questions**; **3 separate command-boundary checks** also
passed. Existing completion, required-measure, hybrid, numeric and action checks
were retained; no iteration-limit increase or forced successful answer.

Evidence: `/tmp/cube-history-live-first.json`,
`/tmp/cube-history-diagnostic.json`, and `/tmp/cube-history-live-final.json`.
Final live runner: **1 pytest item passed, 21 deselected, 138.02 seconds**;
that single item actually runs the 17 Agent cases and 3 boundary checks.
Offline: **505 passed, 74 skipped**. Focused regressions: **113 passed**.
With real local PostgreSQL/Cube enabled, the complete non-model suite passed
**545 tests, 34 live_llm items deselected, no skips** in 6.28 seconds.
Both JS suites, Ruff, compileall, lock, Compose config and diff checks passed.

The fixed-dataset all-pass acceptance is met for this run, not a guarantee of
arbitrary-question accuracy, production readiness or repeated-model stability.
No fresh browser visual acceptance was performed in this backend correction.
No commit or push is authorized or performed.
The isolated `cube-review-20260906` services were stopped after verification;
their volumes and the user's original Compose services were not removed.
