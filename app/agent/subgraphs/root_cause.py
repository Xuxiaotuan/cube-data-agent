from langgraph.graph import END, START, StateGraph

from app.cube.contracts import AnalysisResult
from app.state import AgentState


def build_root_cause_subgraph():
    def analyze_root_cause(state: AgentState) -> AgentState:
        evidence = state.get("evidence_pack") or state.get("evidence", {})
        if hasattr(evidence, "model_dump"):
            evidence = evidence.model_dump()
        data = evidence.get("data", {}) if isinstance(evidence, dict) else {}
        facts = data if isinstance(data, list) else ([data] if data else [])
        return {"analysis_result": AnalysisResult(facts=facts, evidence=evidence)}

    builder = StateGraph(AgentState)
    builder.add_node("analyze_root_cause", analyze_root_cause)
    builder.add_edge(START, "analyze_root_cause")
    builder.add_edge("analyze_root_cause", END)
    return builder.compile()
