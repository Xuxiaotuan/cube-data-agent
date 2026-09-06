"""Capability member checks shared by query execution and evidence ingestion."""
from collections.abc import Mapping
from typing import Any

GRANULARITIES = frozenset({"second", "minute", "hour", "day", "week", "month", "quarter", "year"})


def query_members(query: Mapping[str, Any]) -> set[str]:
    members = set(query.get("measures", ())) | set(query.get("dimensions", ()))
    members.update(query.get("segments", ()))

    def filters(items):
        for item in items:
            if not isinstance(item, Mapping):
                raise ValueError("invalid capability query filter")
            if "member" in item:
                members.add(item["member"])
            filters(item.get("and", ()))
            filters(item.get("or", ()))

    filters(query.get("filters", ()))
    members.update(item["dimension"] for item in query.get("timeDimensions", ()))
    order = query.get("order", ())
    members.update(order if isinstance(order, Mapping) else (item[0] for item in order))
    return members


def validate_query_members(query: Mapping[str, Any], allowed: set[str] | None) -> None:
    if allowed is not None:
        require_members(query_members(query), allowed)


def require_members(members: set[str], allowed: set[str]) -> None:
    disallowed = members - allowed
    if disallowed:
        raise ValueError("Cube members exceed selected capability: " + ", ".join(sorted(disallowed)))


def result_members_for_query(query: Mapping[str, Any]) -> set[str]:
    members = set(query.get("measures", ())) | set(query.get("dimensions", ()))
    for time in query.get("timeDimensions", ()):
        member, granularity = time["dimension"], time.get("granularity")
        members.add(member)
        if granularity in GRANULARITIES:
            members.add(f"{member}.{granularity}")
    return members
