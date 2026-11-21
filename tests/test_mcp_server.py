import os
import sys
from pathlib import Path

import httpx
from mcp import Client
from mcp.client.stdio import StdioServerParameters

from src.mcp_server import mcp

WEATHER = "https://api.openweathermap.org/data/2.5"
ROOT = Path(__file__).resolve().parents[1]

PARIS = {
    "name": "Paris",
    "sys": {"country": "FR"},
    "main": {"temp": 14.0, "feels_like": 13.0, "humidity": 80},
    "weather": [{"main": "Rain", "description": "light rain"}],
    "wind": {"speed": 3.0},
}


async def test_lists_the_four_travel_tools():
    async with Client(mcp) as client:
        tools = await client.list_tools()

    assert {t.name for t in tools.tools} == {
        "search_airports",
        "search_flights",
        "get_weather",
        "get_weather_forecast",
    }


async def test_calling_a_tool_returns_structured_data(respx_mock):
    respx_mock.get(f"{WEATHER}/weather").respond(json=PARIS)

    async with Client(mcp) as client:
        result = await client.call_tool("get_weather", {"city": "Paris"})

    assert result.is_error is False
    assert result.structured_content["success"] is True
    assert result.structured_content["temperature"] == 14.0


async def test_invalid_arguments_are_rejected_before_any_api_call(respx_mock):
    flights = respx_mock.get("https://test.api.amadeus.com/v2/shopping/flight-offers")

    async with Client(mcp) as client:
        bad_code = await client.call_tool("search_flights", {"origin": "New York", "destination": "CDG"})
        too_many = await client.call_tool(
            "search_flights", {"origin": "JFK", "destination": "CDG", "adults": 40}
        )

    assert bad_code.is_error is True and too_many.is_error is True
    assert not flights.called


async def test_upstream_failures_come_back_as_data_not_crashes(respx_mock):
    respx_mock.get(f"{WEATHER}/weather").mock(return_value=httpx.Response(404, json={}))

    async with Client(mcp) as client:
        result = await client.call_tool("get_weather", {"city": "Nowhereville"})

    assert result.is_error is False  # the tool ran fine; the CITY was not found
    assert result.structured_content["success"] is False


async def test_works_over_a_real_stdio_subprocess():
    """
    Starts `python -m src.mcp_server` as a child process, like Claude Desktop would.
    This also proves nothing writes to stdout: a stray print() would corrupt the protocol.
    """
    params = StdioServerParameters(
        command=sys.executable,
        args=["-m", "src.mcp_server"],
        env=dict(os.environ),  # the subprocess needs the test settings from conftest
        cwd=str(ROOT),
    )

    async with Client(params, read_timeout_seconds=30) as client:
        tools = await client.list_tools()
        bad = await client.call_tool("get_weather", {"city": "x"})  # 1 char: below min_length

    assert len(tools.tools) == 4
    assert bad.is_error is True
