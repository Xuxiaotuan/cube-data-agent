import asyncio

import pytest
from agentscope.formatter import OpenAIChatFormatter
from agentscope.memory import InMemoryMemory
from agentscope.message import Msg
from agentscope.model import ChatResponse
from agentscope.tool import Toolkit

from app.agent.agentscope_runtime import _CompletionSignal, _PublicFinalReActAgent
from app.cube.workflow import build_cube_data_workflow
from test_cube_workflow import sales_catalog


@pytest.mark.asyncio
@pytest.mark.parametrize("intent", ["metric_lookup", "trend"])
async def test_explicit_order_count_is_not_replaced_by_recipe_revenue(intent):
    class Cube:
        async def load(self, query):
            assert query["measures"] == ["sales.order_count"]
            return {"data": [{"sales.order_count": "248"}]}

    workflow = build_cube_data_workflow(llm=None, cube_client=Cube(), catalog=sales_catalog())
    result = await workflow({"question": "7月订单数", "requested_analysis_plan": {
        "intent": intent, "metric_concept": "sales.order_count",
        "date_range": ["2026-07-01", "2026-07-31"],
    }})
    assert result["evidence_pack"].key_values == {"sales.order_count": "248"}
    assert result["evidence_pack"].semantic_context["measure"] == "sales.order_count"


@pytest.mark.asyncio
async def test_period_comparison_returns_both_periods_in_one_evidence_pack():
    calls = []
    class Cube:
        async def load(self, query):
            calls.append(query)
            assert query["measures"] == ["sales.order_count"]
            period = query["timeDimensions"][0]["dateRange"]
            return {"data": [{"sales.order_count": "248" if period[0] == "2026-07-01" else "240"}]}

    workflow = build_cube_data_workflow(llm=None, cube_client=Cube(), catalog=sales_catalog())
    result = await workflow({"question": "对比6月和7月订单数", "requested_analysis_plan": {
        "intent": "period_comparison", "metric_concept": "sales.order_count",
        "date_range": ["2026-07-01", "2026-07-31"],
    }})
    assert [q["timeDimensions"][0]["dateRange"] for q in calls] == [
        ["2026-07-01", "2026-07-31"], ["2026-06-01", "2026-06-30"],
    ]
    pack = result["evidence_pack"]
    assert "没有数据" not in result["answer"]
    assert [(r.query_id, r.rows) for r in pack.result_sets] == [
        ("current", [{"sales.order_count": "248"}]),
        ("previous", [{"sales.order_count": "240"}]),
    ]


@pytest.mark.asyncio
async def test_empty_current_period_never_promotes_previous_numbers_to_current():
    class Cube:
        async def load(self, query):
            if query["timeDimensions"][0]["dateRange"][0] == "2026-07-01":
                return {"data": []}
            return {"data": [{"sales.order_count": "240"}]}

    workflow = build_cube_data_workflow(llm=None, cube_client=Cube(), catalog=sales_catalog())
    result = await workflow({"question": "对比订单数", "requested_analysis_plan": {
        "intent": "period_comparison", "metric_concept": "sales.order_count",
        "date_range": ["2026-07-01", "2026-07-31"],
    }})
    pack = result["evidence_pack"]
    assert pack.key_values == {}
    assert pack.row_count == 1
    assert pack.result_sets[1].rows == [{"sales.order_count": "240"}]
    assert "本期返回 0 行" in result["answer"]
    assert "上期返回 1 行" in result["answer"]


@pytest.mark.asyncio
async def test_last_iteration_completion_still_gets_tool_free_streamed_answer():
    choices = []
    class Model:
        stream = True

        async def __call__(self, messages, *, tools, tool_choice):
            choices.append(tool_choice)
            async def chunks():
                if tool_choice == "required":
                    yield ChatResponse(content=[{"type": "tool_use", "id": "done", "name": "generate_response", "input": {"ready": True}}])
                else:
                    yield ChatResponse(content=[{"type": "text", "text": "已完成"}])
            return chunks()

    agent = _PublicFinalReActAgent(name="assistant", sys_prompt="Answer", model=Model(),
        formatter=OpenAIChatFormatter(), toolkit=Toolkit(), memory=InMemoryMemory(),
        enable_meta_tool=False, max_iters=1)
    agent.set_console_output_enabled(False)
    queue = asyncio.Queue()
    agent.set_msg_queue_enabled(True, queue)
    result = await agent(Msg("user", "你好", "user"), structured_model=_CompletionSignal)
    assert choices == ["required", "none"]
    assert result.get_text_content() == "已完成"
    streamed = []
    while not queue.empty():
        message, *_ = queue.get_nowait()
        if (message.metadata or {}).get("public_final"):
            streamed.append(message.get_text_content())
    assert "已完成" in streamed
