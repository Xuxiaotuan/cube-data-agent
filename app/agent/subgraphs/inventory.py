from langgraph.graph import END, START, StateGraph

from app.cube.contracts import AnalysisResult
from app.state import AgentState


def build_inventory_subgraph():
    def analyze_inventory(state: AgentState) -> AgentState:
        evidence = state.get("evidence_pack") or state.get("evidence", {})
        if hasattr(evidence, "model_dump"):
            evidence = evidence.model_dump()
        rows = evidence.get("data", []) if isinstance(evidence.get("data", []), list) else []
        return {"analysis_result": AnalysisResult(facts=rows, evidence=evidence)}

    builder = StateGraph(AgentState)
    builder.add_node("analyze_inventory", analyze_inventory)
    builder.add_edge(START, "analyze_inventory")
    builder.add_edge("analyze_inventory", END)
    return builder.compile()
