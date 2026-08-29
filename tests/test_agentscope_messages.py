from __future__ import annotations

from agentscope.message import Msg

from app.agent.agentscope_messages import UserTurn, user_turn_from_msg, user_turn_to_msg
from app.agent.session_store import SessionStore


def test_user_turn_round_trips_through_an_agentscope_user_message():
    turn = UserTurn(question="查询八月销售额", principal={"role": "analyst", "region": "east"})

    message = user_turn_to_msg(turn)

    assert isinstance(message, Msg)
    assert message.role == "user"
    assert message.content == "查询八月销售额"
    assert user_turn_from_msg(message) == turn


def test_session_store_persists_user_turns_and_request_context_only(tmp_path):
    path = tmp_path / "sessions.sqlite"
    store = SessionStore(path)

    session = store.append_user_turn(
        "thread-1",
        UserTurn(question="八月数据", principal={"role": "analyst", "region": "east"}),
    )

    assert session.messages == ["八月数据"]
    assert session.structured == {"request_principal": {"role": "analyst", "region": "east"}}

    restored = SessionStore(path).load("thread-1")
    assert restored.messages == ["八月数据"]
    assert restored.structured == {"request_principal": {"role": "analyst", "region": "east"}}
    assert "这是 AI 的回答" not in restored.messages
    assert "EvidencePack" not in restored.messages
