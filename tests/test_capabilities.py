import pytest

from app.agent.capabilities import CapabilityRegistry, SkillExecutionContext


def test_capability_registry_resolves_declared_capabilities_only():
    cube = object()
    registry = CapabilityRegistry({"cube_query": cube})

    assert registry.resolve(["cube_query"]) == {"cube_query": cube}


def test_capability_registry_rejects_unknown_capability():
    with pytest.raises(ValueError, match="unknown capabilities: web_search"):
        CapabilityRegistry({"cube_query": object()}).resolve(["web_search"])


def test_execution_context_exposes_state_config_and_capabilities():
    context = SkillExecutionContext(state={"question": "q"}, config={}, capabilities={"cube_query": "cube"})

    assert context.state["question"] == "q"
    assert context.capabilities["cube_query"] == "cube"
