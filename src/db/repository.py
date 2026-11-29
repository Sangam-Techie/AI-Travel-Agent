"""
Database access for conversations. Keeping the SQL here means server.py only reads like
the story of a request, and these functions can be tested on their own.
"""
import uuid
from typing import Any

from sqlalchemy import delete, func, select
from sqlalchemy.ext.asyncio import AsyncSession

from src.db.models import AgentTrace, Conversation, Message


def _message_to_dict(m: Message) -> dict[str, Any]:
    """Rebuild the exact dict shape the LLM API expects from a stored row."""
    data: dict[str, Any] = {"role": m.role, "content": m.content}
    if m.tool_calls:
        data["tool_calls"] = m.tool_calls
    if m.tool_call_id:
        data["tool_call_id"] = m.tool_call_id
    if m.name:
        data["name"] = m.name
    return data


def _dict_to_message(conversation_id: uuid.UUID, data: dict[str, Any]) -> Message:
    return Message(
        conversation_id=conversation_id,
        role=data["role"],
        content=data.get("content"),
        tool_calls=data.get("tool_calls"),
        tool_call_id=data.get("tool_call_id"),
        name=data.get("name"),
    )


def _trace_to_row(conversation_id: uuid.UUID, entry: dict[str, Any]) -> AgentTrace:
    return AgentTrace(
        conversation_id=conversation_id,
        # the assistant-step entries have no "event" key, so give them a name
        event=entry.get("event", "assistant_message"),
        tool=entry.get("tool"),
        latency_ms=entry.get("latency_ms"),
        payload=entry,
    )


async def create_conversation(db: AsyncSession, user_id: uuid.UUID, title: str) -> Conversation:
    conversation = Conversation(user_id=user_id, title=title[:200])
    db.add(conversation)
    await db.flush()  # assigns the id without ending the transaction
    return conversation


async def get_owned_conversation(
    db: AsyncSession, user_id: uuid.UUID, conversation_id: uuid.UUID
) -> Conversation | None:
    """
    Fetch a conversation ONLY if it belongs to this user.

    The ownership check lives in the query itself (not in a separate `if`), so no code path
    can load somebody else's conversation by forgetting to compare ids.
    """
    return await db.scalar(
        select(Conversation).where(
            Conversation.id == conversation_id, Conversation.user_id == user_id
        )
    )


async def load_history(db: AsyncSession, conversation_id: uuid.UUID) -> list[dict[str, Any]]:
    rows = await db.scalars(
        select(Message).where(Message.conversation_id == conversation_id).order_by(Message.id)
    )
    return [_message_to_dict(m) for m in rows]


async def load_traces(db: AsyncSession, conversation_id: uuid.UUID) -> list[dict[str, Any]]:
    rows = await db.scalars(
        select(AgentTrace)
        .where(AgentTrace.conversation_id == conversation_id)
        .order_by(AgentTrace.id)
    )
    return [t.payload for t in rows]


async def save_turn(
    db: AsyncSession,
    conversation: Conversation,
    new_messages: list[dict[str, Any]],
    traces: list[dict[str, Any]],
) -> None:
    """Append the messages and traces produced by one agent run, and bump updated_at."""
    db.add_all(_dict_to_message(conversation.id, m) for m in new_messages)
    db.add_all(_trace_to_row(conversation.id, t) for t in traces)
    conversation.updated_at = func.now()
    await db.commit()


async def clear_conversation(db: AsyncSession, conversation_id: uuid.UUID) -> None:
    """Forget the messages and traces but keep the conversation itself."""
    await db.execute(delete(Message).where(Message.conversation_id == conversation_id))
    await db.execute(delete(AgentTrace).where(AgentTrace.conversation_id == conversation_id))
    await db.commit()


async def list_conversations(
    db: AsyncSession, user_id: uuid.UUID
) -> list[tuple[Conversation, int]]:
    """The user's conversations, newest first, each with its number of stored messages."""
    message_count = (
        select(func.count(Message.id))
        .where(Message.conversation_id == Conversation.id)
        .correlate(Conversation)
        .scalar_subquery()
    )
    rows = await db.execute(
        select(Conversation, message_count)
        .where(Conversation.user_id == user_id)
        .order_by(Conversation.updated_at.desc())
    )
    return [(c, n) for c, n in rows.all()]
