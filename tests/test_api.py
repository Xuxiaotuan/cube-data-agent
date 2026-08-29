from app.api import _event_output, _native_sse_payload, _text_delta_for_event, sse
from app.agent.agentscope_runtime import RuntimeEvent


def test_sse_event_is_valid_and_keeps_chinese_text():
    payload = sse("completed", {"answer": "查询完成"})
    assert payload.startswith("event: completed\n")
    assert "查询完成" in payload
    assert payload.endswith("\n\n")


def test_sse_event_can_carry_graph_trace_metadata():
    payload = sse("langgraph", {"run_id": "run-1", "event": "on_chain_start", "name": "understand_question"})
    assert '"run_id": "run-1"' in payload
    assert '"name": "understand_question"' in payload


def test_native_langgraph_event_is_transported_without_manual_node_mapping():
    native = {
        "event": "on_chain_start",
        "name": "understand_question",
        "run_id": "native-1",
        "parent_ids": [],
        "tags": [],
        "metadata": {"langgraph_node": "understand_question"},
        "data": {"input": {"question": "查询销售额"}},
    }
    payload = _native_sse_payload(native, run_id="run-1", thread_id="thread-1")
    assert payload["event"] == "on_chain_start"
    assert payload["name"] == "understand_question"
    assert payload["metadata"]["langgraph_node"] == "understand_question"
    assert _event_output({"data": {"output": {"answer": "ok"}}}) == {"answer": "ok"}


def test_custom_text_event_is_converted_to_text_delta():
    assert _text_delta_for_event({
        "event": "on_custom_event",
        "name": "text_delta",
        "data": {"text": "片段"},
    }) == "片段"
    assert _text_delta_for_event({"event": "on_chain_end", "name": "text_delta", "data": {"text": "x"}}) is None


def test_runtime_event_can_be_adapted_to_frontend_sse_shape():
    event = RuntimeEvent(kind="text_delta", payload={"text": "片段"})
    payload = sse(event.kind, {"run_id": "run-1", "thread_id": "thread-1", **event.payload})
    assert payload.startswith("event: text_delta\n")
    assert '"text": "片段"' in payload
