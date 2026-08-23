from __future__ import annotations

import re

from app.cube.contracts import TurnOperation


def classify_turn_operation(question: str, context: dict) -> TurnOperation:
    text = question.strip()
    if any(token in text for token in ("重置", "重新开始", "清空上下文")):
        return TurnOperation(kind="reset")
    if (
        re.search(r"\d{4}年\d{1,2}月", text)
        or re.search(r"最近\d+个?月", text)
        or re.search(r"近\d+天", text)
        or any(token in text for token in ("上个月", "本月", "本季度", "今年以来"))
        or re.fullmatch(r"Q[1-4]", text, re.IGNORECASE)
    ):
        return TurnOperation(kind="replace_time", values=[text])
    if any(token in text for token in ("为什么", "原因", "归因", "下降", "上涨")):
        return TurnOperation(kind="drilldown", intent="root_cause")
    for member, values in context.get("member_values", {}).items():
        if any(str(value) in text for value in values) and any(token in text for token in ("换成", "改成", "看看", "看")):
            return TurnOperation(kind="replace_filter", field=member.rsplit(".", 1)[-1], values=[str(value) for value in values if str(value) in text])
    for dimension, aliases in context.get("dimension_aliases", {}).items():
        if any(str(alias) in text for alias in aliases) and any(token in text for token in ("按", "拆分", "分组")):
            return TurnOperation(kind="drilldown", values=[dimension])
    if any(token in text for token in ("继续", "再查", "还是")) and context:
        return TurnOperation(kind="extend_filter")
    return TurnOperation(kind="new_query")
