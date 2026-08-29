# Task 3 report: AgentScope runtime and routing

## Delivered

- Replaced the runtime stub with `AgentScopeRuntime.run_turn()`, backed by an
  AgentScope `AgentBase`/`Msg` routing boundary and the existing
  `SkillRouter`/`TeamSkillRegistry` contracts.
- Added explicit Team Skill dispatch through `SkillExecutionContext` and
  `skill_runners`. Capability resolution is performed only for the selected
  Skill, so ordinary chat does not resolve `cube_query` while the Cube Skill
  receives it when a `CapabilityRegistry` is supplied.
- Added ordered `text_delta` forwarding, structured result preservation in the
  terminal `completed` event, `evidence_pack` forwarding, route/runner
  `status` and `trace` events, and terminal `failed` events.
- Integrated `SessionStore` so user questions and reusable
  `semantic_context` survive turns while assistant answers and evidence do
  not enter conversation memory.
- Removed the direct LangChain `RunnableConfig` type dependency from
  `app/agent/capabilities.py` without changing `CapabilityRegistry.resolve()`
  behavior.
- Extended runtime tests for capability isolation, event ordering, failure
  handling, and isolated SQLite session state.
- Review follow-up: runner lookup, result validation, structured-session
  writes, text-chunk validation, and evidence/completed payload preparation
  now all remain inside the runner trace boundary. Any failure in those steps
  emits `runner: failed` and never emits `runner: completed` first.

## Verification

- Red phase: `conda run -n xxt pytest -q tests/test_agentscope_runtime.py`
  failed in the four expected runtime cases while the implementation was
  still the explicit stub.
- Focused regression: runtime, messages, capabilities, router, Team Skill
  registry, and legacy orchestrator tests — 23 passed.
- Full suite: `conda run -n xxt pytest -q` — 104 passed.
- `conda run -n xxt ruff check .` — passed.
- `git diff --check` — passed.

The full suite emitted only pre-existing environment warnings about the local
`requests` dependency mix and the deliberately short JWT test key.

## Remaining risks / follow-up

- Task 4 still needs to adapt the real general-chat and Cube runners to return
  the runtime streaming/result fields. This task intentionally did not modify
  either capability.
- Task 5 still needs to wire `AgentScopeRuntime` into FastAPI/SSE; the API
  continues to invoke the LangGraph orchestrator until then.
- `CapabilityRegistry` is optional only to preserve the Task 1 fake-runner
  contract. Production construction must inject it for Cube capabilities.
- `AgentState` and the remaining LangGraph imports are intentionally left for
  Task 6; this task removes only the requested `RunnableConfig` coupling.
