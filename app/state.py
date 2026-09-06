from typing import Any, TypedDict

from app.cube.contracts import AnalysisPlan, AnalysisResult, EvidencePack, ResolvedPlan, SemanticFrame, TurnOperation, TurnPatch


class AgentState(TypedDict, total=False):
    question: str
    request_principal: dict[str, str | None]
    semantic_context: dict[str, Any]
    requested_analysis_plan: dict[str, Any]
    allowed_cube_members: list[str] | None
    verified_business_filters: list[dict[str, Any]]
    verified_binding_validity: list[dict[str, str | None]]
    semantic_frame: SemanticFrame | None
    turn_operation: TurnOperation
    turn_patch: TurnPatch
    analysis_plan: AnalysisPlan
    selected_skill: str
    skill_definition: dict[str, Any]
    resolved_plan: ResolvedPlan
    cube_query: dict[str, Any]
    cube_queries: list[dict[str, Any]]
    query_specs: list[dict[str, Any]]
    cube_result: dict[str, Any]
    cube_results: dict[str, dict[str, Any]]
    analysis_result: AnalysisResult
    evidence_pack: EvidencePack
    answer: str
    evidence: dict[str, Any]
    error: dict[str, str]
    needs_clarification: bool
    answer_card: dict[str, Any]
