# AgentScope ReAct Tool Architecture

## Goal

Replace the explicit LLM Skill Router with one AgentScope `ReActAgent`. The agent answers ordinary questions directly and calls governed tools for external capabilities. Cube remains inaccessible except through the `query_cube_data` tool.

## Runtime

```text
User -> FastAPI/SSE -> ReActAgent
                         |-- direct text -> ordinary answer
                         `-- query_cube_data -> Cube workflow -> EvidencePack
```

The public SSE contract remains `status`, `trace`, `text_delta`, `evidence`, `visualization`, `completed`, and `failed`. Internal AgentScope thinking and tool protocol blocks are not exposed.

## Agent and tools

- A request-scoped `Toolkit` registers `query_cube_data`.
- The tool closure captures the request principal, thread semantic context, and text/result collectors.
- The agent may answer without a tool. A Cube result is authoritative: the final response must be grounded only in the returned EvidencePack.
- Future simple team capabilities register additional tool functions. Complex capabilities may wrap a specialist Agent and be exposed as a tool/handoff.
- There is no `general_chat` Skill and no route decision schema.

## Memory

Persist only user and final assistant messages plus reusable structured semantic context. Do not persist AgentScope thinking, tool protocol messages, raw EvidencePack, or chart payloads. A reset command clears both conversation messages and semantic context before any model or Cube call.

## Cube boundary

The existing Cube workflow, semantic catalog, validator, Python executors, EvidencePack, authorization token, and query limits remain unchanged. The main agent decides whether to call the tool; it cannot construct SQL or bypass Cube.

## Deletions

Remove the explicit router, routing agent wrapper, Team Skill catalog/runtime registry, `general_chat` runner, and their obsolete tests/configuration. No compatibility layer remains.

## Acceptance

1. Ordinary questions produce streamed text without invoking Cube.
2. Data questions invoke `query_cube_data` and return Query/Evidence/Visualization artifacts.
3. Ordinary follow-ups receive both prior user and assistant messages.
4. Reset clears all persisted conversation and semantic context without model/Cube invocation.
5. Runtime code and dependencies contain no LangGraph compatibility and no explicit Skill Router.
6. Existing Cube workflow, governance, presentation, API contract, and frontend tests remain green.
