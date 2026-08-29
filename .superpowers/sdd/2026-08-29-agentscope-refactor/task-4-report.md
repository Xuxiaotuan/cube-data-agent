# Task 4 report: ordinary chat and Cube runners

## Delivered

- General chat now records the actual non-empty chunks produced by the existing
  DeepSeek/LangChain model adapter and returns them as `text_chunks` alongside
  the final `answer`. The runtime forwards those chunks unchanged; it does not
  split the assembled answer.
- The shared streaming helper accepts a synchronous chunk observer while
  preserving its existing LangChain custom-event dispatch, so the current API
  behavior remains intact until Task 5 replaces the transport.
- Added a project-owned `build_cube_runner()` that reads the runtime-injected
  `cube_query` capability, validates the request principal before any Cube
  access, and invokes the existing `CubeCapability` with the unchanged state
  and runtime config.
- Verified that the AgentScope runtime preserves the exact `EvidencePack`
  object plus `semantic_context`, `cube_query`, and `cube_queries` in the Cube
  completion payload and evidence event. Semantic resolution, validation,
  deterministic execution, and AnswerCard presentation code were not changed.

## Verification

- RED: `tests/test_general_chat.py` failed because the real runner did not
  return `text_chunks`; `tests/test_cube_capability.py` failed to import the
  not-yet-implemented Cube runner.
- Focused runner/runtime suite: 25 passed.
- Agent and Cube suite: 84 passed.
- Full suite: `conda run -n xxt pytest -q` — 115 passed.
- `conda run -n xxt ruff check .` — passed.
- `git diff --check` — passed.

Pytest still reports the pre-existing local `requests` dependency warning and
the short JWT fixture-key warning; neither affects the assertions.

## Remaining risks / follow-up

- `CubeCapability` still delegates to the existing LangGraph Cube graph and
  retains LangChain model/config annotations. This is the intentional staged
  boundary until Task 6 removes orchestration dependencies; Task 4 did not
  duplicate or migrate Cube business logic.
- AgentScope runtime events are emitted from the runner's returned original
  chunk list. Task 5 still owns replacing the API's LangGraph event transport
  with AgentScope runtime events.
- API wiring remains unchanged in this task, as required by the Task 4 scope.
