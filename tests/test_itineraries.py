import json
import uuid
from datetime import date

from sqlalchemy import func, select

from src.agents.travel_agent import create_travel_agent
from src.db.models import Conversation, Itinerary, User
from src.db.session import SessionLocal
from src.tools.itinerary_tools import ItineraryTools
from tests.fakes import text_reply, tool_call_reply

SAVE_ARGS = {
    "title": "Paris in May",
    "destination": "Paris",
    "departure_date": "2027-05-10",
    "return_date": "2027-05-17",
    "summary": "AF11 JFK-CDG, around 18C and sunny.",
}


async def make_user_and_conversation():
    async with SessionLocal() as db:
        user = User(email=f"{uuid.uuid4()}@example.com", password_hash="x")
        conversation = Conversation(user=user, title="t")
        db.add(user)
        await db.commit()
        return user.id, conversation.id


# ---- the tool on its own -----------------------------------------------------------


async def test_save_itinerary_writes_a_row_for_the_bound_user(db_tables):
    user_id, conversation_id = await make_user_and_conversation()
    tools = ItineraryTools(user_id, conversation_id)

    result = await tools.save_itinerary(
        title="Paris in May", destination="Paris", departure_date=date(2027, 5, 10)
    )

    assert result["success"] is True and result["already_saved"] is False
    async with SessionLocal() as db:
        row = await db.scalar(select(Itinerary))
    assert row.user_id == user_id
    assert row.conversation_id == conversation_id
    assert row.departure_date == date(2027, 5, 10)


async def test_saving_the_same_trip_twice_keeps_one_row(db_tables):
    user_id, conversation_id = await make_user_and_conversation()
    tools = ItineraryTools(user_id, conversation_id)
    kwargs = {"title": "Paris", "destination": "Paris", "departure_date": date(2027, 5, 10)}

    first = await tools.save_itinerary(**kwargs)
    second = await tools.save_itinerary(**kwargs)

    assert second["already_saved"] is True
    assert second["itinerary_id"] == first["itinerary_id"]
    async with SessionLocal() as db:
        assert await db.scalar(select(func.count(Itinerary.id))) == 1


def test_agent_only_gets_the_save_tool_when_it_knows_the_user():
    anonymous = create_travel_agent()
    bound = create_travel_agent(user_id=uuid.uuid4(), conversation_id=uuid.uuid4())

    def names(agent):
        return {t["function"]["name"] for t in agent.tools}

    assert "save_itinerary" not in names(anonymous)
    assert "save_itinerary" in names(bound)
    assert "save_itinerary" in bound.system_prompt
    assert "save_itinerary" not in anonymous.system_prompt


# ---- through the whole API ---------------------------------------------------------


async def test_agent_saves_a_trip_and_the_user_can_list_and_delete_it(client, make_user, script_llm):
    script_llm(
        [
            tool_call_reply("save_itinerary", json.dumps(SAVE_ARGS)),
            text_reply("Saved your Paris trip!"),
        ]
    )
    headers = await make_user()

    chat = await client.post("/chat", json={"message": "Please save this trip"}, headers=headers)
    assert chat.status_code == 201

    trips = (await client.get("/itineraries", headers=headers)).json()
    assert len(trips) == 1
    assert trips[0]["title"] == "Paris in May"
    assert trips[0]["departure_date"] == "2027-05-10"

    assert (await client.delete(f"/itineraries/{trips[0]['id']}", headers=headers)).status_code == 204
    assert (await client.get("/itineraries", headers=headers)).json() == []


async def test_itineraries_are_private_to_their_owner(client, make_user, script_llm):
    script_llm([tool_call_reply("save_itinerary", json.dumps(SAVE_ARGS)), text_reply("Saved!")])
    alice = await make_user("alice@example.com")
    mallory = await make_user("mallory@example.com")
    await client.post("/chat", json={"message": "save it"}, headers=alice)
    alice_trip_id = (await client.get("/itineraries", headers=alice)).json()[0]["id"]

    assert (await client.get("/itineraries", headers=mallory)).json() == []
    assert (await client.delete(f"/itineraries/{alice_trip_id}", headers=mallory)).status_code == 404
    assert len((await client.get("/itineraries", headers=alice)).json()) == 1


async def test_invalid_dates_are_rejected_before_anything_is_saved(client, make_user, script_llm):
    backwards = {**SAVE_ARGS, "return_date": "2027-05-01"}  # returns before it departs
    script_llm(
        [
            tool_call_reply("save_itinerary", json.dumps(backwards)),
            text_reply("Sorry, those dates look wrong."),
        ]
    )
    headers = await make_user()

    await client.post("/chat", json={"message": "save it"}, headers=headers)

    assert (await client.get("/itineraries", headers=headers)).json() == []


async def test_deleting_a_conversation_keeps_the_trips_saved_from_it(client, make_user, script_llm):
    script_llm([tool_call_reply("save_itinerary", json.dumps(SAVE_ARGS)), text_reply("Saved!")])
    headers = await make_user()
    chat = await client.post("/chat", json={"message": "save it"}, headers=headers)

    await client.delete(f"/session/{chat.json()['session_id']}", headers=headers)

    assert len((await client.get("/itineraries", headers=headers)).json()) == 1
    async with SessionLocal() as db:
        kept = await db.scalar(select(Itinerary))
    assert kept.conversation_id is None  # the link is cleared (ON DELETE SET NULL), the trip stays


async def test_itineraries_require_login(client):
    assert (await client.get("/itineraries")).status_code == 401
