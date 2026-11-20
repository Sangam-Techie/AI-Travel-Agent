import json

from src.agents.base_agent import AgentLoop
from tests.fakes import FakeLLM, text_reply, tool_call_reply


async def echo_tool(city: str) -> dict:
    return {"city": city, "temperature": 21}


def make_agent(responses, **kwargs) -> AgentLoop:
    agent = AgentLoop(
        system_prompt="You are a test agent.",
        tools=[],
        tool_functions={"get_weather": echo_tool},
        **kwargs,
    )
    agent.llm = FakeLLM(responses)
    return agent


async def test_answers_directly_when_no_tool_is_needed():
    agent = make_agent([text_reply("Hello!")])

    result = await agent.run("hi")

    assert result == "Hello!"
    assert [m["role"] for m in agent.messages] == ["system", "user", "assistant"]


async def test_calls_a_tool_then_answers_with_its_result():
    agent = make_agent(
        [
            tool_call_reply("get_weather", json.dumps({"city": "Pokhara"})),
            text_reply("It is 21 degrees in Pokhara."),
        ]
    )

    result = await agent.run("weather in Pokhara?")

    assert result == "It is 21 degrees in Pokhara."
    tool_message = next(m for m in agent.messages if m["role"] == "tool")
    assert json.loads(tool_message["content"]) == {"city": "Pokhara", "temperature": 21}
    events = [t.get("event") for t in agent.get_traces()]
    assert "tool_start" in events and "tool_result" in events
    result_trace = next(t for t in agent.get_traces() if t.get("event") == "tool_result")
    assert isinstance(result_trace["latency_ms"], int) and result_trace["latency_ms"] >= 0


async def test_unknown_tool_is_reported_to_the_model_not_raised():
    agent = make_agent(
        [
            tool_call_reply("book_hotel", "{}"),
            text_reply("Sorry, I can't book hotels."),
        ]
    )

    result = await agent.run("book me a hotel")

    assert result == "Sorry, I can't book hotels."
    tool_message = next(m for m in agent.messages if m["role"] == "tool")
    assert "Unknown tool" in json.loads(tool_message["content"])["error"]
    assert any(t.get("event") == "tool_error" for t in agent.get_traces())


async def test_bad_tool_arguments_are_reported_to_the_model():
    agent = make_agent(
        [
            tool_call_reply("get_weather", "this is not json"),
            text_reply("Let me try again."),
        ]
    )

    await agent.run("weather?")

    assert any(t.get("event") == "tool_error" for t in agent.get_traces())


async def test_stops_after_max_iterations():
    # the model keeps asking for tools forever; the loop must give up
    endless = [tool_call_reply("get_weather", json.dumps({"city": "X"}), f"c{i}") for i in range(5)]
    agent = make_agent(endless, max_iterations=3)

    result = await agent.run("loop forever")

    assert "trouble completing" in result
    assert len(agent.llm.calls) == 3


async def test_llm_outage_returns_a_friendly_message():
    agent = make_agent([RuntimeError("upstream down")])

    result = await agent.run("hi")

    assert "trouble reaching the language model" in result
    assert any(t.get("event") == "llm_error" for t in agent.get_traces())


async def test_reset_clears_history_and_traces():
    agent = make_agent([text_reply("Hello!")])
    await agent.run("hi")

    agent.reset()

    assert [m["role"] for m in agent.messages] == ["system"]
    assert agent.get_traces() == []
