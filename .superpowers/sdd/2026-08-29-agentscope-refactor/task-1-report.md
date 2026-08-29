# Task 1 report: AgentScope runtime contract

## Scope

Added contract tests for the target `RuntimeEvent(kind, payload)` shape and
`AgentScopeRuntime.run_turn(question, thread_id, principal)` async iterator.
The tests cover ordinary-chat routing without Cube, Cube routing with a
structured query, user-only session memory, and multiple `text_delta` events.
API and orchestrator tests also assert compatibility with the frontend event
names (`completed`/`failed`) and SSE shape. Ordinary-chat streaming is
contracted through explicit runner-provided `text_chunks`, preserving chunk
order without requiring the runtime to split a completed answer.

## Verification

Command:

```text
conda run -n xxt pytest -q tests/test_agentscope_runtime.py tests/test_api.py tests/test_orchestrator.py
```

Result: 13 passed, 3 failed. The three failures are the expected contract
failures because the runtime implementation does not exist yet; the initial
focused run also confirmed the expected import failure before the minimal
runtime type stub was added.

## Risks / follow-up

- `app/agent/agentscope_runtime.py` currently contains only the public event
  type and an explicit not-implemented runtime stub. Task 3 must implement the
  behavior asserted here.
- The tests use small fake router/registry/runner objects to freeze the
  boundary without coupling the contract to AgentScope internals.
