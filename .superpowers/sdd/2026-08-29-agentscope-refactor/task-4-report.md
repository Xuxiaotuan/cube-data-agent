# Task 4 report: ordinary chat and Cube runners

## Delivered

- General chat now forwards each actual non-empty chunk produced by the
  existing DeepSeek/LangChain model adapter through the runtime's async text
  emitter as it arrives, while still returning `text_chunks` and the final
  `answer`. The runtime does not split or wait to replay the assembled answer.
- The shared streaming helper accepts an asynchronous chunk observer while
  preserving its existing LangChain custom-event dispatch, so the current API
  behavior remains intact until Task 5 replaces the transport.
- The runtime executes a runner concurrently with its text-event queue. It
  yields each `text_delta` immediately, suppresses duplicate replay from the
  runner's final `text_chunks`, and only emits runner-completed trace and the
  terminal `completed` event after the runner returns.
- Added a project-owned `build_cube_runner()` that reads the runtime-injected
  `cube_query` capability, validates the request principal before any Cube
  access, and invokes the existing `CubeCapability` with the unchanged state
  and runtime config.
- Review follow-up: the Cube runner now forwards the runtime text emitter into
  `CubeCapability.invoke()`. The capability stores it in a request-local
  `ContextVar`, and the cached Cube graph's `compose_answer` passes each model
  chunk to that dynamic emitter. This keeps concurrent requests isolated and
  does not restore LangGraph SSE consumption.
- Verified that the AgentScope runtime preserves the exact `EvidencePack`
  object plus `semantic_context`, `cube_query`, and `cube_queries` in the Cube
  completion payload and evidence event. Semantic resolution, validation,
  deterministic execution, and AnswerCard presentation code were not changed.

## Verification

- RED: `tests/test_general_chat.py` failed because the real runner did not
  return `text_chunks`; `tests/test_cube_capability.py` failed to import the
  not-yet-implemented Cube runner.
- Review RED: a blocking fake model yielded its first chunk and then waited,
  while the runtime timed out without exposing a `text_delta`; this proved the
  original runner await buffered the whole answer.
- Review GREEN: the blocking model test observes the first `text_delta` before
  model completion, then verifies both chunks precede runner completion and
  the terminal `completed` event.
- Cube streaming RED: a blocking Cube answerer exposed no runtime
  `text_delta`, and the graph rejected the missing `text_emitter` interface.
- Cube streaming GREEN: both the real `compose_answer` boundary and the full
  runtime → Cube runner → capability path expose the first chunk before model
  completion and emit each chunk exactly once.
- Focused graph/Cube/runtime/API suite after review fixes: 33 passed.
- Agent and Cube suite: 84 passed.
- Full suite: `conda run -n xxt pytest -q` — 118 passed.
- `conda run -n xxt ruff check .` — passed.
- `git diff --check` — passed.

Pytest still reports the pre-existing local `requests` dependency warning and
the short JWT fixture-key warning; neither affects the assertions.

## Remaining risks / follow-up

- `CubeCapability` still delegates to the existing LangGraph Cube graph and
  retains LangChain model/config annotations. This is the intentional staged
  boundary until Task 6 removes orchestration dependencies; Task 4 did not
  duplicate or migrate Cube business logic.
- Task 5 still owns replacing the API's LangGraph event transport with these
  now-live AgentScope runtime events.
- API wiring remains unchanged in this task, as required by the Task 4 scope.
