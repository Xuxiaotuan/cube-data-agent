from __future__ import annotations

from decimal import Decimal, InvalidOperation
from typing import Iterable


def decimal(value: object) -> Decimal:
    try:
        return Decimal(str(value))
    except (InvalidOperation, ValueError, TypeError) as exc:
        raise ValueError(f"not a numeric value: {value!r}") from exc


def percent_change(current: object, previous: object) -> Decimal | None:
    current_value = decimal(current)
    previous_value = decimal(previous)
    if previous_value == 0:
        return None
    return (current_value - previous_value) / previous_value * Decimal("100")


def contribution(delta: object, total_delta: object) -> Decimal | None:
    delta_value = decimal(delta)
    total_value = decimal(total_delta)
    if total_value == 0:
        return None
    return delta_value / total_value


def top_contributors(rows: Iterable[dict], delta_key: str, total_delta: object, limit: int = 5) -> list[dict]:
    result = []
    for row in rows:
        item = dict(row)
        item["contribution"] = contribution(item[delta_key], total_delta)
        result.append(item)
    return sorted(
        result,
        key=lambda row: abs(row["contribution"] or Decimal("0")),
        reverse=True,
    )[:limit]
