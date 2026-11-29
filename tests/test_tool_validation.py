import json

from src.agents.base_agent import AgentLoop
from src.tools.schemas import TOOL_MODELS, SearchFlightsArgs
from tests.fakes import FakeLLM, text_reply, tool_call_reply


def make_agent(responses, received: list) -> AgentLoop:
    async def search_flights(**kwargs):
        received.append(kwargs)  # record exactly what the tool function was called with
        return {"success": True, "flights": []}

    agent = AgentLoop(
        system_prompt="test",
        tools=[],
        tool_functions={"search_flights": search_flights},
        tool_models=TOOL_MODELS,
    )
    agent.llm = FakeLLM(responses)
    return agent


async def test_string_numbers_are_coerced_and_unknown_fields_dropped():
    received: list = []
    args = {"origin": "jfk", "destination": "CDG", "adults": "2", "nonstop_only": "true", "colour": "red"}
    agent = make_agent([tool_call_reply("search_flights", json.dumps(args)), text_reply("ok")], received)

    await agent.run("flights")

    assert received == [
        {"origin": "jfk", "destination": "CDG", "adults": 2, "nonstop_only": True,
         "max_results": 5}
    ]


async def test_invalid_arguments_never_reach_the_tool_and_the_model_gets_a_clear_error():
    received: list = []
    bad = {"origin": "New York", "destination": "CDG", "adults": 40}
    agent = make_agent(
        [tool_call_reply("search_flights", json.dumps(bad)), text_reply("Let me fix that.")], received
    )

    await agent.run("flights")

    assert received == []  # the tool function was never called
    tool_message = next(m for m in agent.messages if m["role"] == "tool")
    error = json.loads(tool_message["content"])["error"]
    assert "Invalid arguments for search_flights" in error
    assert "origin" in error and "adults" in error


def test_bad_enum_and_date_formats_are_rejected():
    import pytest
    from pydantic import ValidationError

    with pytest.raises(ValidationError):
        SearchFlightsArgs(origin="JFK", destination="CDG", travel_class="LUXURY")
    with pytest.raises(ValidationError):
        SearchFlightsArgs(origin="JFK", destination="CDG", departure_date="next friday")
