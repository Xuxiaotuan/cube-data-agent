from __future__ import annotations

import time
import json
from dataclasses import dataclass
from typing import Any


@dataclass(frozen=True)
class Member:
    name: str
    kind: str
    member_type: str | None
    description: str | None
    meta: dict[str, Any]
    cardinality: str = "low"


class SemanticIndex:
    """Deterministic aliases derived from Cube member and view metadata."""

    def __init__(self, member_aliases: dict[tuple[str, str], dict[str, str]], view_aliases: dict[str, str]):
        self.member_aliases = member_aliases
        self.view_aliases = view_aliases

    @staticmethod
    def _context_values(meta: dict[str, Any]) -> list[str]:
        context = meta.get("ai_context", meta.get("meta", meta))
        if isinstance(context, dict) and "ai_context" in context:
            context = context["ai_context"]
        if not isinstance(context, dict):
            return []
        values: list[str] = []
        for key in ("aliases", "use_when", "synonyms", "related_concepts"):
            value = context.get(key, [])
            values.extend(value if isinstance(value, list) else [value])
        return [str(item) for item in values if item]

    @classmethod
    def from_catalog(
        cls,
        views: dict[str, dict[str, Member]],
        view_meta: dict[str, dict[str, Any]],
    ) -> "SemanticIndex":
        member_aliases: dict[tuple[str, str], dict[str, str]] = {}
        for view, members in views.items():
            for member in members.values():
                aliases = {member.name, member.name.rsplit(".", 1)[-1], *cls._context_values(member.meta)}
                bucket = member_aliases.setdefault((view, member.kind), {})
                for alias in aliases:
                    normalized = alias.casefold()
                    existing = bucket.get(normalized)
                    if existing is not None and existing != member.name:
                        raise ValueError(
                            f"ambiguous semantic alias: {alias} maps to both "
                            f"{existing} and {member.name}"
                        )
                    bucket[normalized] = member.name
        view_aliases: dict[str, str] = {}
        for view, meta in view_meta.items():
            aliases = {view, *cls._context_values(meta)}
            for alias in aliases:
                view_aliases[alias.casefold()] = view
        return cls(member_aliases, view_aliases)

    def resolve(self, view: str, concept: str, kind: str) -> str | None:
        return self.member_aliases.get((view, kind), {}).get(concept.casefold())

    def resolve_view(self, concept: str) -> str | None:
        return self.view_aliases.get(concept.casefold())


class SemanticCatalog:
    def __init__(
        self,
        views: dict[str, dict[str, Member]],
        model_version: str | None = None,
        view_meta: dict[str, dict[str, Any]] | None = None,
    ):
        self.views = views
        self.model_version = model_version
        self.view_meta = view_meta or {}
        self.semantic_index = SemanticIndex.from_catalog(self.views, self.view_meta)

    @classmethod
    def from_meta(cls, payload: dict[str, Any]) -> "SemanticCatalog":
        views: dict[str, dict[str, Member]] = {}
        view_meta: dict[str, dict[str, Any]] = {}
        for cube in payload.get("cubes", []):
            if cube.get("type") != "view":
                continue
            view_meta[cube["name"]] = {
                "description": cube.get("description"),
                "meta": cube.get("meta") or {},
            }
            members: dict[str, Member] = {}
            for kind, key in (("measure", "measures"), ("dimension", "dimensions")):
                for item in cube.get(key, []):
                    members[item["name"]] = Member(
                        name=item["name"],
                        kind=kind,
                        member_type=item.get("type"),
                        description=item.get("description"),
                        meta=item.get("meta") or {},
                        cardinality=(item.get("meta") or {}).get(
                            "cardinality",
                            "high" if item["name"].endswith((".product_name", ".customer_id", ".order_id")) else "low",
                        ),
                    )
            views[cube["name"]] = members
        return cls(views=views, model_version=payload.get("version"), view_meta=view_meta)

    def has_view(self, view: str) -> bool:
        return view in self.views

    def resolve_view(self, concept: str) -> str:
        if concept in self.views:
            return concept
        resolved = self.semantic_index.resolve_view(concept)
        if resolved:
            return resolved
        raise KeyError(f"unknown view: {concept}")

    def has_member(self, view: str, member: str, kind: str | None = None) -> bool:
        item = self.views.get(view, {}).get(member)
        return item is not None and (kind is None or item.kind == kind)

    def member(self, view: str, member: str) -> Member | None:
        return self.views.get(view, {}).get(member)

    def build_prompt_context(self, allowed_views: set[str] | None = None) -> str:
        selected = allowed_views or set(self.views)
        payload: dict[str, Any] = {"model_version": self.model_version, "views": {}}
        for view in sorted(selected & set(self.views)):
            members = self.views[view]
            payload["views"][view] = {
                **self.view_meta.get(view, {}),
                "members": [
                    {
                        "name": member.name,
                        "kind": member.kind,
                        "type": member.member_type,
                        "description": member.description,
                        "meta": member.meta,
                    }
                    for member in members.values()
                ],
            }
        return json.dumps(payload, ensure_ascii=False, separators=(",", ":"))

    def resolve_concept(self, view: str, concept: str, kind: str) -> str:
        """Resolve an exact member, Cube ai_context alias, or compatibility synonym."""
        candidate = concept if "." in concept else f"{view}.{concept}"
        if self.has_member(view, candidate, kind):
            return candidate
        indexed = self.semantic_index.resolve(view, concept, kind)
        if indexed:
            return indexed
        synonyms = {
            "销售额": "net_revenue",
            "收入": "net_revenue",
            "净销售额": "net_revenue",
            "订单量": "order_count",
            "订单数": "order_count",
            "客单价": "average_order_value",
            "区域": "region",
            "地区": "region",
            "渠道": "channel",
            "类目": "product_category",
            "商品类目": "product_category",
            "产品类别": "product_category",
            "商品": "product_name",
            "日期": "order_date",
            "订单日期": "order_date",
            "销售日期": "order_date",
            "库存": "stock_available",
            "可用库存": "stock_available",
            "库存量": "stock_on_hand",
            "预留库存": "stock_reserved",
            "库存日期": "snapshot_date",
            "快照日期": "snapshot_date",
            "库存快照日期": "snapshot_date",
            "可售库存": "stock_available",
        }
        if concept == "日期":
            canonical = "order_date" if view == "sales" else "snapshot_date"
        else:
            canonical = synonyms.get(concept, concept)
        candidate = concept if "." in concept else f"{view}.{canonical}"
        if not self.has_member(view, candidate, kind):
            raise KeyError(f"unknown {kind} member: {concept}")
        return candidate


class MetaCatalogCache:
    def __init__(self, ttl_seconds: float = 600.0):
        self.ttl_seconds = ttl_seconds
        self._entry: tuple[float, SemanticCatalog] | None = None

    def get(self) -> SemanticCatalog | None:
        if self._entry is None or time.monotonic() - self._entry[0] > self.ttl_seconds:
            return None
        return self._entry[1]

    def put(self, catalog: SemanticCatalog) -> SemanticCatalog:
        self._entry = (time.monotonic(), catalog)
        return catalog

    def clear(self) -> None:
        self._entry = None
