import pytest
from sqlalchemy import select

from src.db.models import AgentTrace, Conversation, Message, User
from src.db.session import SessionLocal, build_engine_args


@pytest.mark.parametrize(
    ("raw", "expected_url", "expected_connect_args"),
    [
        # Render / Heroku style URLs
        ("postgres://u:p@host/db", "postgresql+asyncpg://u:p@host/db", {}),
        ("postgresql://u:p@host/db", "postgresql+asyncpg://u:p@host/db", {}),
        # Neon / Supabase style: libpq-only options must be stripped for asyncpg
        (
            "postgresql://u:p@host/db?sslmode=require&channel_binding=require",
            "postgresql+asyncpg://u:p@host/db",
            {"ssl": "require"},
        ),
        ("postgresql+asyncpg://u:p@host/db?sslmode=disable", "postgresql+asyncpg://u:p@host/db", {}),
        # other drivers are left alone
        ("sqlite+aiosqlite:///x.db", "sqlite+aiosqlite:///x.db", {}),
    ],
)
def test_build_engine_args(raw, expected_url, expected_connect_args):
    url, connect_args = build_engine_args(raw)

    assert url == expected_url
    assert connect_args == expected_connect_args


async def test_messages_come_back_in_insertion_order_and_cascade_on_delete(db_tables):
    async with SessionLocal() as db:
        user = User(email="a@example.com", password_hash="x")
        conversation = Conversation(user=user, title="Trip")
        conversation.messages = [
            Message(role="user", content="first"),
            Message(role="assistant", content=None, tool_calls=[{"id": "c1"}]),
            Message(role="tool", content="{}", tool_call_id="c1", name="get_weather"),
        ]
        conversation.traces = [AgentTrace(event="tool_start", tool="get_weather", payload={"a": 1})]
        db.add(user)
        await db.commit()

        saved = (await db.execute(select(Conversation))).scalar_one()
        await db.refresh(saved, ["messages"])
        assert [m.role for m in saved.messages] == ["user", "assistant", "tool"]
        assert saved.messages[1].tool_calls == [{"id": "c1"}]

        await db.delete(saved)
        await db.commit()
        assert (await db.execute(select(Message))).first() is None
        assert (await db.execute(select(AgentTrace))).first() is None
