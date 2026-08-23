from app.agent.team_skills import TeamSkillRegistry


def test_team_catalog_declares_general_chat_without_cube_capability():
    skill = TeamSkillRegistry.from_file().get("general_chat")
    assert skill.runner == "general_chat"
    assert skill.capabilities == []
    assert skill.input_schema == "ChatRequest"
