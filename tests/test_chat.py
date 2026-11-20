import json
import uuid

import pytest

from src.agents.travel_agent import create_travel_agent
from tests.fakes import FakeLLM, text_reply, tool_call_reply


@pytest.fixture
def script_llm(monkeypatch):
    """
    Replace the real model with a scripted one for the whole /chat flow.

    Usage:  llm = script_llm([text_reply("hi")])
    Every agent the server creates will share this FakeLLM, so we can also inspect
    exactly what the server sent to the "model".
    """

    def _install(responses):
        llm = FakeLLM(responses)

        def factory(history=None):
            agent = create_travel_agent(history=history)
            agent.llm = llm
            return agent

        monkeypatch.setattr("src.api.server.create_travel_agent", factory)
        return llm

    return _install


async def test_chat_requires_login(client):
    response = await client.post("/chat", json={"message": "hi"})

    assert response.status_code == 401


async def test_first_message_creates_a_conversation(client, make_user, script_llm):
    script_llm([text_reply("Hello traveller!")])
    headers = await make_user()

    response = await client.post("/chat", json={"message": "hi"}, headers=headers)

    assert response.status_code == 201
    body = response.json()
    assert body["response"] == "Hello traveller!"
    uuid.UUID(body["session_id"])  # is a real UUID


async def test_conversation_survives_a_new_agent_instance(client, make_user, script_llm):
    """The whole point of the database: turn 2 is answered by a brand-new agent object."""
    llm = script_llm([text_reply("Nice to meet you, Sam."), text_reply("Your name is Sam.")])
    headers = await make_user()

    first = await client.post("/chat", json={"message": "I am Sam"}, headers=headers)
    session_id = first.json()["session_id"]
    await client.post(
        "/chat", json={"message": "What is my name?", "session_id": session_id}, headers=headers
    )

    # the second LLM call received turn 1 as context: system, user, assistant, user
    second_call = llm.calls[1]
    assert [m["role"] for m in second_call] == ["system", "user", "assistant", "user"]
    assert second_call[1]["content"] == "I am Sam"


async def test_tool_calls_and_results_are_stored_and_replayed(client, make_user, script_llm, monkeypatch):
    async def fake_weather(self, city):
        return {"success": True, "city": city, "temperature": 20}

    monkeypatch.setattr("src.tools.travel_tools.TravelTools.get_weather", fake_weather)
    script_llm(
        [
            tool_call_reply("get_weather", json.dumps({"city": "Pokhara"})),
            text_reply("It is 20 degrees."),
        ]
    )
    headers = await make_user()

    chat = await client.post("/chat", json={"message": "weather in Pokhara"}, headers=headers)
    session_id = chat.json()["session_id"]

    history = (await client.get(f"/history/{session_id}", headers=headers)).json()
    assert [m["role"] for m in history["messages"]] == ["user", "assistant", "tool", "assistant"]
    assert history["messages"][1]["tool_calls"][0]["function"]["name"] == "get_weather"
    assert history["messages"][2]["tool_call_id"] == "call_1"

    traces = (await client.get(f"/traces/{session_id}", headers=headers)).json()["traces"]
    assert [t.get("event") for t in traces if t.get("tool")] == ["tool_start", "tool_result"]
    # latency is stored in its own column too, so it can be queried with SQL (avg per tool, etc.)
    from sqlalchemy import select

    from src.db.models import AgentTrace
    from src.db.session import SessionLocal

    async with SessionLocal() as db:
        latency = await db.scalar(
            select(AgentTrace.latency_ms).where(AgentTrace.event == "tool_result")
        )
    assert latency is not None


async def test_users_cannot_read_or_write_each_others_conversations(client, make_user, script_llm):
    script_llm([text_reply("Hi Alice"), text_reply("should never be used")])
    alice = await make_user("alice@example.com")
    mallory = await make_user("mallory@example.com")

    chat = await client.post("/chat", json={"message": "secret trip plans"}, headers=alice)
    session_id = chat.json()["session_id"]

    assert (await client.get(f"/history/{session_id}", headers=mallory)).status_code == 404
    assert (await client.get(f"/traces/{session_id}", headers=mallory)).status_code == 404
    assert (await client.post(f"/reset/{session_id}", headers=mallory)).status_code == 404
    assert (await client.delete(f"/session/{session_id}", headers=mallory)).status_code == 404
    hijack = await client.post(
        "/chat", json={"message": "hello", "session_id": session_id}, headers=mallory
    )
    assert hijack.status_code == 404
    # ...and Alice's data is untouched
    assert (await client.get(f"/history/{session_id}", headers=alice)).json()["message_count"] == 2


async def test_unknown_conversation_is_404(client, make_user):
    headers = await make_user()

    response = await client.get(f"/history/{uuid.uuid4()}", headers=headers)

    assert response.status_code == 404


async def test_list_conversations_only_shows_my_own(client, make_user, script_llm):
    script_llm([text_reply("a"), text_reply("b"), text_reply("c")])
    alice = await make_user("alice@example.com")
    bob = await make_user("bob@example.com")
    await client.post("/chat", json={"message": "Alice trip one"}, headers=alice)
    await client.post("/chat", json={"message": "Alice trip two"}, headers=alice)
    await client.post("/chat", json={"message": "Bob trip"}, headers=bob)

    alice_list = (await client.get("/conversations", headers=alice)).json()
    bob_list = (await client.get("/conversations", headers=bob)).json()

    assert sorted(c["title"] for c in alice_list) == ["Alice trip one", "Alice trip two"]
    assert [c["title"] for c in bob_list] == ["Bob trip"]
    assert alice_list[0]["message_count"] == 2


async def test_reset_clears_messages_but_keeps_the_conversation(client, make_user, script_llm):
    script_llm([text_reply("hello")])
    headers = await make_user()
    session_id = (await client.post("/chat", json={"message": "hi"}, headers=headers)).json()["session_id"]

    reset = await client.post(f"/reset/{session_id}", headers=headers)
    history = await client.get(f"/history/{session_id}", headers=headers)

    assert reset.status_code == 202
    assert history.status_code == 200
    assert history.json()["message_count"] == 0


async def test_delete_removes_the_conversation(client, make_user, script_llm):
    script_llm([text_reply("hello")])
    headers = await make_user()
    session_id = (await client.post("/chat", json={"message": "hi"}, headers=headers)).json()["session_id"]

    deleted = await client.delete(f"/session/{session_id}", headers=headers)
    after = await client.get(f"/history/{session_id}", headers=headers)

    assert deleted.status_code == 202
    assert after.status_code == 404


async def test_agent_crash_returns_a_generic_500_without_leaking_details(
    client, make_user, monkeypatch
):
    def boom(history=None):
        raise RuntimeError("secret internal detail")

    monkeypatch.setattr("src.api.server.create_travel_agent", boom)
    headers = await make_user()

    response = await client.post("/chat", json={"message": "hi"}, headers=headers)

    assert response.status_code == 500
    assert "secret internal detail" not in response.text


async def test_health_checks_the_database(client):
    response = await client.get("/health")

    assert response.status_code == 200
    assert response.json()["status"] == "healthy"
