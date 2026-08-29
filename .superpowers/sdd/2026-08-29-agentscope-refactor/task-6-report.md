# Task 6 report: remove LangGraph state and dependencies

## Delivered

- Added `app/cube/workflow.py` with a pure async `CubeDataWorkflow`. It keeps
  the governed Cube sequence: turn classification, question understanding,
  turn patching, Skill selection, clarification or member resolution, query
  compilation and validation, bounded concurrent execution, deterministic
  analysis/EvidencePack creation, and answer composition.
- Switched `CubeCapability` and the CLI smoke path to the awaitable workflow.
  Request-local text emission still uses the existing `ContextVar`, so
  overlapping requests do not share emitters.
- Replaced the LangChain chat model with a thin AgentScope OpenAI-compatible
  adapter. Structured planner/router results are Pydantic-validated, and
  AgentScope cumulative model text is converted to true incremental chunks.
- Changed `app/streaming.py` to consume only the model's `astream` output and
  the explicit text callback. It no longer dispatches graph-native custom
  events.
- Removed the SQLite graph checkpoint lifecycle. Durable conversational state
  remains in the AgentScope `SessionStore`; `app/state.py` now contains only
  the per-turn `AgentState` type.
- Deleted `app/agent/graph.py`, `app/agent/orchestrator.py`, and
  `app/agent/subgraphs/`, plus their compatibility tests. Renamed the remaining
  Cube workflow/turn-operation tests and routing fixture to runtime-neutral
  names.
- Removed `langgraph`, `langgraph-checkpoint-sqlite`, `langchain-core`, and
  `langchain-openai` from `pyproject.toml`. Direct `agentscope` and `openai`
  dependencies remain.

## TDD and behavior evidence

- RED: the new workflow contract produced nine expected failures while
  `build_cube_data_workflow` was unimplemented. GREEN: the migrated workflow
  suite passed with the same query, semantic-frame, root-cause, EvidencePack,
  answer, and early text-emission assertions.
- RED: four Cube capability tests failed because the old graph builder and
  invocation contract were still present. GREEN: the capability now lazily
  constructs and awaits the new workflow while preserving token and emitter
  scoping.
- RED: two model-adapter tests failed against the prior LangChain model, and
  async-router tests failed while runtime routing still called the synchronous
  boundary. GREEN: AgentScope structured output, streaming deltas, async route
  dispatch, and existing synchronous injected routers all pass.
- The bounded-concurrency regression test was mutation-checked: replacing
  `asyncio.gather` with sequential awaits changed observed peak concurrency
  from 2 to 1 and failed the test; restoring concurrent execution passed.
- A Cube execution failure test confirms the workflow propagates the original
  failure before answer composition, allowing `AgentScopeRuntime` to retain
  its established public `failed` event semantics.
- Reset follow-up RED: all three documented reset phrases ended in the
  runtime's `failed` event because the planner was still called with the old
  semantic context. GREEN: reset now short-circuits immediately after turn
  classification, returns an explicit cleared-context response without an
  `analysis_plan` or Cube query, and persists an empty `semantic_context` in
  the real SQLite `SessionStore` integration test.

## Verification

- `rg -n "langgraph|langchain|StateGraph|RunnableConfig|astream_events" app tests pyproject.toml`
  — no matches.
- `conda run -n xxt pytest -q` — passed; 119 tests collected, zero failures.
- `conda run -n xxt ruff check .` — passed.
- `node --check app/static/app.js` — passed.
- `git diff --check` — passed.

Pytest still emits the pre-existing local `requests` dependency warning and
the short JWT fixture-key warning; neither changes assertion results.

## Commits and remaining risk

- `5f0a3cd refactor: replace Cube graph with Python workflow`
- `d8764b1 refactor: replace LangChain model adapters`
- `34b1c93 refactor: remove LangGraph orchestration`
- The reset short-circuit regression fix and this report update are included
  in the subsequent Task 6 fix commit.

`evidence_incomplete`: verification used fakes and in-process API tests; it did
not call a live DeepSeek endpoint, Cube API, or PostgreSQL instance. The model
adapter request shape and Cube business behavior are covered at their local
boundaries, while dependency-backed smoke verification remains Task 7 work.
