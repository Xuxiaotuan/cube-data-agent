from __future__ import annotations

from app.cube.contracts import TurnOperation


REGION_NAMES = ("华南", "华东", "华北", "西部")


def classify_turn_operation(question: str, context: dict) -> TurnOperation:
    text = question.strip()
    if any(token in text for token in ("重置", "重新开始", "清空上下文")):
        return TurnOperation(kind="reset")
    if any(token in text for token in ("为什么", "原因", "归因", "下降", "上涨")):
        return TurnOperation(kind="drilldown", intent="root_cause")
    for region in REGION_NAMES:
        if region in text and any(token in text for token in ("换成", "改成", "看看", "看")):
            return TurnOperation(kind="replace_filter", field="region", values=[region])
    for dimension in ("渠道", "品类", "区域"):
        if dimension in text and any(token in text for token in ("按", "拆分", "分组")):
            return TurnOperation(kind="drilldown", values=[dimension])
    if any(token in text for token in ("继续", "再查", "还是")) and context:
        return TurnOperation(kind="extend_filter")
    return TurnOperation(kind="new_query")
