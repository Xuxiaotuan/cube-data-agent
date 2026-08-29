from types import SimpleNamespace

from pydantic import BaseModel
import pytest

import app.llm as llm_module


class StructuredReply(BaseModel):
    answer: str


class FakeAsyncClient:
    def __init__(self):
        self.closed = False

    async def close(self):
        self.closed = True


class FakeAgentScopeModel:
    instances = []

    def __init__(self, **kwargs):
        self.init_kwargs = kwargs
        self.calls = []
        self.client = FakeAsyncClient()
        self.instances.append(self)

    async def __call__(
        self,
        messages,
        *,
        structured_model=None,
        tools=None,
        tool_choice=None,
    ):
        self.calls.append((messages, structured_model, tools, tool_choice))
        if structured_model is not None:
            return SimpleNamespace(metadata={"answer": "结构化结果"})
        if tools is not None:
            return SimpleNamespace(content=[{
                "type": "tool_use",
                "name": tool_choice,
                "input": {"answer": "结构化结果"},
            }])

        async def stream():
            yield SimpleNamespace(content=[{"type": "text", "text": "你"}])
            yield SimpleNamespace(content=[{"type": "text", "text": "你好"}])

        return stream()


def settings():
    return SimpleNamespace(
        deepseek_model="deepseek-test",
        deepseek_api_key="test-key",
        deepseek_base_url="https://deepseek.invalid",
        deepseek_thinking_mode="disabled",
    )


@pytest.mark.asyncio
async def test_chat_model_closes_agentscope_http_client(monkeypatch):
    FakeAgentScopeModel.instances.clear()
    monkeypatch.setattr(
        llm_module,
        "agentscope_model",
        SimpleNamespace(OpenAIChatModel=FakeAgentScopeModel),
        raising=False,
    )
    model = llm_module.build_chat_model(settings())

    await model.aclose()

    assert FakeAgentScopeModel.instances[0].client.closed is True


@pytest.mark.asyncio
async def test_chat_model_converts_agentscope_cumulative_text_to_deltas(monkeypatch):
    FakeAgentScopeModel.instances.clear()
    monkeypatch.setattr(
        llm_module,
        "agentscope_model",
        SimpleNamespace(OpenAIChatModel=FakeAgentScopeModel),
        raising=False,
    )

    model = llm_module.build_chat_model(settings())

    assert hasattr(model, "ainvoke_structured")
    assert [chunk async for chunk in model.astream([("human", "你好")])] == [
        "你",
        "好",
    ]
    backend = FakeAgentScopeModel.instances[0]
    assert backend.init_kwargs == {
        "model_name": "deepseek-test",
        "api_key": "test-key",
        "stream": True,
        "client_kwargs": {"base_url": "https://deepseek.invalid"},
        "generate_kwargs": {
            "temperature": 0,
            "extra_body": {"thinking": {"type": "disabled"}},
        },
    }
    assert backend.calls[0][0] == [{"role": "user", "content": "你好"}]


@pytest.mark.asyncio
async def test_chat_model_validates_agentscope_structured_metadata(monkeypatch):
    FakeAgentScopeModel.instances.clear()
    monkeypatch.setattr(
        llm_module,
        "agentscope_model",
        SimpleNamespace(OpenAIChatModel=FakeAgentScopeModel),
        raising=False,
    )

    model = llm_module.build_chat_model(settings())

    assert hasattr(model, "ainvoke_structured")
    result = await model.ainvoke_structured(
        StructuredReply,
        [("system", "只返回结构化结果"), ("human", "回答")],
    )
    assert result == StructuredReply(answer="结构化结果")
    backend = FakeAgentScopeModel.instances[0]
    messages, structured_model, tools, tool_choice = backend.calls[0]
    assert messages == [
        {"role": "system", "content": "只返回结构化结果"},
        {"role": "user", "content": "回答"},
    ]
    assert structured_model is None
    assert tool_choice == "generate_structured_output"
    assert tools == [{
        "type": "function",
        "function": {
            "name": "generate_structured_output",
            "description": "Return data matching the required schema.",
            "parameters": StructuredReply.model_json_schema(),
        },
    }]


@pytest.mark.asyncio
async def test_chat_model_reads_structured_tool_use_from_stream(monkeypatch):
    class StreamingStructuredModel(FakeAgentScopeModel):
        async def __call__(
            self,
            messages,
            *,
            structured_model=None,
            tools=None,
            tool_choice=None,
        ):
            async def stream():
                yield SimpleNamespace(content=[{"type": "thinking", "thinking": "..."}])
                yield SimpleNamespace(
                    content=[
                        {
                            "type": "tool_use",
                            "name": "generate_structured_output",
                            "input": {"answer": "流式结构化结果"},
                        }
                    ]
                )

            return stream()

    monkeypatch.setattr(
        llm_module,
        "agentscope_model",
        SimpleNamespace(OpenAIChatModel=StreamingStructuredModel),
        raising=False,
    )
    model = llm_module.build_chat_model(settings())

    result = await model.ainvoke_structured(StructuredReply, [("human", "回答")])

    assert result == StructuredReply(answer="流式结构化结果")
