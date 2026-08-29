# Task 5 report: AgentScope API and SSE transport

## Delivered

- Added `app/agent/agentscope_events.py` as the public event boundary. It
  serializes only the supported frontend fields for `status`, `trace`,
  `text_delta`, `evidence`, `visualization`, `completed`, and `failed`, and
  always uses the API-generated `run_id` and request `thread_id`.
- Replaced `graph.astream_events(version="v2")` consumption in `app/api.py`
  with `AgentScopeRuntime.run_turn()`; no LangGraph-native event metadata is
  sent by this API path.
- The API lifespan now constructs `AgentScopeRuntime` with the existing
  `SkillRouter`, `TeamSkillRegistry`, `CapabilityRegistry`, `CubeCapability`,
  `build_cube_runner()`, and `build_general_chat_runner()` boundaries.
- Preserved AnswerCard construction, structured evidence and visualization
  events, source/chart de-duplication, fallback answer text streaming, run and
  thread identifiers, and success/failure audit records.
- Runtime failures remain terminal `failed` events. Unexpected API/runtime
  iterator exceptions are converted to a fixed public message and do not
  expose the original exception text.

## TDD evidence

- RED: `conda run -n xxt pytest -q tests/test_api.py` failed at collection
  because the new `app.agent.agentscope_events` boundary did not exist.
- First GREEN attempt exposed a partial-presentation edge: an `EvidencePack`
  runtime event does not yet contain the Cube query needed for a replayable
  source. Review added an SSE source-query assertion and confirmed that an
  early empty-query reference would suppress the complete reference during
  de-duplication. The API now emits the structured source/chart events from
  the complete state, immediately before the terminal event.
- GREEN: `conda run -n xxt pytest -q tests/test_api.py` — 5 passed.
- Focused AgentScope/runtime/API suite — 25 passed.

## Verification

- `conda run -n xxt pytest -q` — 116 passed.
- `conda run -n xxt ruff check .` — passed.
- `node --check app/static/app.js` — passed.
- `git diff --check` — passed.
- Targeted reference scan found no `astream_events`, `app.state.graph`,
  `_native_sse_payload`, or `event: langgraph` in the Task 5 API/adapter/tests.

Pytest still reports the pre-existing local `requests` dependency warning and
the short JWT fixture-key warning; neither changes assertion results.

## Remaining risks / follow-up

- Verification used an in-process ASGI client with a fake runtime, so token
  order, public payloads, terminal events, audit arguments, structured
  artifacts, and error redaction are covered without requiring a live Cube or
  external model. A real dependency-backed API smoke test remains Task 7
  integration work.
- `CubeCapability` still retains its staged LangGraph internals and SQLite
  checkpointer. Task 5 deliberately keeps that domain boundary intact; Task 6
  owns dependency and obsolete orchestration removal.
