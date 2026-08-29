from __future__ import annotations

from concurrent.futures import ThreadPoolExecutor
from threading import Barrier

from agentscope.message import Msg
import pytest

from app.agent.agentscope_messages import UserTurn, user_turn_from_msg, user_turn_to_msg
from app.agent.session_store import SessionStore


def test_user_turn_round_trips_through_an_agentscope_user_message():
    turn = UserTurn(question="查询八月销售额", principal={"role": "analyst", "region": "east"})

    message = user_turn_to_msg(turn)

    assert isinstance(message, Msg)
    assert message.role == "user"
    assert message.content == "查询八月销售额"
    assert user_turn_from_msg(message) == turn


@pytest.mark.parametrize("metadata", [None, "not-a-dict"])
def test_user_turn_rejects_missing_or_invalid_metadata(metadata):
    message = Msg(name="user", content="八月数据", role="user")
    message.metadata = metadata

    with pytest.raises(ValueError, match="principal metadata"):
        user_turn_from_msg(message)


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


def test_session_store_creates_missing_database_parent_directory(tmp_path):
    path = tmp_path / "nested" / "sessions.sqlite"

    SessionStore(path).append_user_turn(
        "thread-1",
        UserTurn(question="八月数据", principal={"role": "analyst", "region": "east"}),
    )

    assert path.exists()


def test_session_store_merges_structured_updates_with_current_context(tmp_path):
    store = SessionStore(tmp_path / "sessions.sqlite")
    store.append_user_turn(
        "thread-1",
        UserTurn(question="八月数据", principal={"role": "analyst", "region": "east"}),
    )

    session = store.merge_structured(
        "thread-1",
        {"last_question": "八月数据", "last_skill": "cube_data"},
    )

    assert session.structured == {
        "request_principal": {"role": "analyst", "region": "east"},
        "last_question": "八月数据",
        "last_skill": "cube_data",
    }


def test_session_store_preserves_concurrent_user_turns_for_one_thread(tmp_path):
    store = SessionStore(tmp_path / "sessions.sqlite")
    questions = [f"问题 {index}" for index in range(8)]
    barrier = Barrier(len(questions))

    def append(question: str) -> None:
        barrier.wait()
        store.append_user_turn(
            "thread-1",
            UserTurn(question=question, principal={"role": "analyst", "region": "east"}),
        )

    with ThreadPoolExecutor(max_workers=len(questions)) as executor:
        list(executor.map(append, questions))

    assert sorted(store.load("thread-1").messages) == questions
