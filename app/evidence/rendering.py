from __future__ import annotations

from app.evidence.contracts import Claim, HybridEvidencePack


_FACT_TEXT = {
    "cube_observation": "事实：已验证 Cube 数字证据。",
    "ontology_observation": "事实：已验证 Ontology 业务证据。",
}
_RELATIONSHIP_TEXT = {
    "temporal_association": (
        "关联：Cube 数字与 Ontology 业务证据在时间范围内重合；该关联不证明因果。"
    ),
    "dimension_association": (
        "关联：Cube 数字与 Ontology 业务证据在业务维度上匹配；该关联不证明因果。"
    ),
    "temporal_dimension_association": (
        "关联：Cube 数字与 Ontology 业务证据在时间和业务维度上重合；该关联不证明因果。"
    ),
}


def render_claim(claim: Claim) -> str:
    if claim.type == "fact":
        return _FACT_TEXT[claim.fact_kind]
    if claim.type == "association":
        return _RELATIONSHIP_TEXT[claim.relationship_kind]
    if claim.type == "hypothesis":
        return f"待确认假设：{claim.statement}"
    return f"建议：{claim.statement}"


def render_hybrid_answer(pack: HybridEvidencePack) -> str:
    return "\n".join(render_claim(claim) for claim in pack.claims)
