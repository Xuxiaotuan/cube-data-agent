from app.api import sse


def test_sse_event_is_valid_and_keeps_chinese_text():
    payload = sse("completed", {"answer": "查询完成"})
    assert payload.startswith("event: completed\n")
    assert "查询完成" in payload
    assert payload.endswith("\n\n")
