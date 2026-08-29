from __future__ import annotations

from datetime import date

from app.cube.catalog import SemanticCatalog
from app.cube.contracts import CubeQuery, ResolvedPlan


class QueryValidationError(ValueError):
    def __init__(self, code: str, message: str):
        super().__init__(message)
        self.code = code


class CubeQueryCompiler:
    def compile(self, plan: ResolvedPlan) -> CubeQuery:
        granularity = {
            "年": "year", "季度": "quarter", "月": "month", "周": "week",
            "日": "day", "小时": "hour", "year": "year", "quarter": "quarter",
            "month": "month", "week": "week", "day": "day", "hour": "hour",
        }.get(plan.granularity or "")
        time_dimensions = []
        if plan.time_dimension and plan.date_range:
            time_dimensions.append({
                "dimension": plan.time_dimension,
                "dateRange": [plan.date_range[0].isoformat(), plan.date_range[1].isoformat()],
                **({"granularity": granularity} if granularity else {}),
            })
        return CubeQuery(
            measures=plan.measures,
            dimensions=plan.dimensions,
            filters=plan.filters,
            timeDimensions=time_dimensions,
            order=plan.order,
            limit=plan.limit,
            timezone=plan.timezone,
        )


class CubeQueryValidator:
    def __init__(self, catalog: SemanticCatalog, allowed_views: set[str], max_rows: int = 500):
        self.catalog = catalog
        self.allowed_views = allowed_views
        self.max_rows = max_rows

    def validate(self, query: CubeQuery) -> None:
        if query.limit < 1 or query.limit > self.max_rows:
            raise QueryValidationError("LIMIT_EXCEEDED", f"limit must be between 1 and {self.max_rows}")
        if not query.measures:
            raise QueryValidationError("MEASURE_REQUIRED", "at least one measure is required")
        if len(query.measures) > 5:
            raise QueryValidationError("MEASURE_LIMIT_EXCEEDED", "at most 5 measures are allowed")
        if len(query.dimensions) > 3:
            raise QueryValidationError("DIMENSION_LIMIT_EXCEEDED", "at most 3 dimensions are allowed")
        members = (
            query.measures
            + query.dimensions
            + [f.member for f in query.filters]
            + [item.dimension for item in query.time_dimensions]
            + [member for member, _ in query.order]
        )
        views = {member.split(".", 1)[0] for member in members if "." in member}
        if not views or not views.issubset(self.allowed_views):
            raise QueryValidationError("VIEW_NOT_ALLOWED", "query references a non-allowed view")
        for member in members:
            view = member.split(".", 1)[0]
            if not self.catalog.has_member(view, member):
                raise QueryValidationError("MEMBER_NOT_FOUND", f"member does not exist: {member}")
            member_policy = self.catalog.member_ai_context(view, member).get(
                "agent_policy",
                {},
            )
            if isinstance(member_policy, dict) and member_policy.get("selectable") is False:
                raise QueryValidationError(
                    "MEMBER_NOT_SELECTABLE",
                    f"member is not selectable: {member}",
        )
        for view in views:
            context = self.catalog.view_ai_context(view)
            view_time_dimensions = [
                item
                for item in query.time_dimensions
                if item.dimension.startswith(f"{view}.")
            ]
            if context.get("required_time_range") is True and not view_time_dimensions:
                raise QueryValidationError(
                    "TIME_RANGE_REQUIRED",
                    f"time range is required for view: {view}",
                )
            allowed_granularities = set(context.get("allowed_granularities", []))
            for item in view_time_dimensions:
                if (
                    item.granularity
                    and allowed_granularities
                    and item.granularity not in allowed_granularities
                ):
                    raise QueryValidationError(
                        "GRANULARITY_NOT_ALLOWED",
                        f"granularity is not allowed for view: {view}",
                    )
        for member in query.dimensions:
            view = member.split(".", 1)[0]
            catalog_member = self.catalog.member(view, member)
            if catalog_member and catalog_member.cardinality == "high":
                raise QueryValidationError("HIGH_CARDINALITY_DIMENSION", f"dimension is too high-cardinality: {member}")
            if self._is_forbidden_dimension(view, member):
                raise QueryValidationError("FORBIDDEN_DIMENSION", f"forbidden dimension: {member}")
        for item in query.filters:
            if item.operator not in {"set", "notSet"} and not item.values:
                raise QueryValidationError("FILTER_VALUES_REQUIRED", f"values required for {item.operator}")
        for item in query.time_dimensions:
            try:
                start, end = (date.fromisoformat(value[:10]) for value in item.date_range)
            except ValueError as exc:
                raise QueryValidationError("INVALID_DATE_RANGE", "date range must use ISO dates") from exc
            if end < start:
                raise QueryValidationError("INVALID_DATE_RANGE", "end date precedes start date")
            if (end - start).days > 731:
                raise QueryValidationError("DATE_RANGE_EXCEEDED", "date range exceeds 2 years")

    def _is_forbidden_dimension(self, view: str, member: str) -> bool:
        metadata = self.catalog.view_meta.get(view, {})
        context = metadata.get("meta", {}).get("ai_context", {})
        if isinstance(context, str):
            context = {}
        forbidden = set(context.get("forbidden_dimensions", []))
        policy = context.get("agent_policy", {})
        forbidden.update(policy.get("forbidden_dimensions", []))
        if member in forbidden:
            return True
        catalog_member = self.catalog.member(view, member)
        member_context = (catalog_member.meta if catalog_member else {}).get("ai_context", {})
        member_policy = member_context.get("agent_policy", {}) if isinstance(member_context, dict) else {}
        return member_policy.get("selectable") is False

    def validate_and_dump(self, query: CubeQuery) -> dict:
        self.validate(query)
        return query.model_dump(by_alias=True, exclude_none=True)
