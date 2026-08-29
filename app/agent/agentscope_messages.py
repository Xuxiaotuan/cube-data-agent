"""Project message types and AgentScope conversions."""

from dataclasses import dataclass

from agentscope.message import Msg


@dataclass(frozen=True)
class UserTurn:
    question: str
    principal: dict[str, str | None]


@dataclass
class SessionContext:
    messages: list[str]
    structured: dict[str, object]


def user_turn_to_msg(turn: UserTurn) -> Msg:
    """Represent a user turn as an AgentScope user message."""
    return Msg(
        name="user",
        content=turn.question,
        role="user",
        metadata={"principal": turn.principal},
    )


def user_turn_from_msg(message: Msg) -> UserTurn:
    """Recover a user turn from an AgentScope user message."""
    if message.role != "user" or not isinstance(message.content, str):
        raise ValueError("Expected a text user message")

    if not isinstance(message.metadata, dict):
        raise ValueError("Expected principal metadata")

    principal = message.metadata.get("principal", {})
    if not isinstance(principal, dict):
        raise ValueError("Expected principal metadata")

    return UserTurn(question=message.content, principal=principal)
