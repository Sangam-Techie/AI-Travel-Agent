"""
MCP (Model Context Protocol) server for the travel tools.

The same flight and weather tools the in-app agent uses, exposed over MCP so any MCP client
(Claude Desktop, Claude Code, an IDE, another agent) can call them.

Run it over stdio from the project root (so that .env is found):

    uv run python -m src.mcp_server

IMPORTANT for stdio servers: stdout carries the protocol itself. Never print() to stdout in
this process; a stray print corrupts the stream and the client disconnects. Logging goes to
stderr, which is safe.

Claude Desktop config (claude_desktop_config.json):

    {"mcpServers": {"travel": {
        "command": "uv",
        "args": ["run", "--directory", "/absolute/path/to/AI-Travel-Agent", "python", "-m", "src.mcp_server"]
    }}}
"""
import logging
from typing import Annotated, Any, Literal

from mcp.server.mcpserver import MCPServer
from pydantic import Field

from src.tools.schemas import DATE, IATA
from src.tools.travel_tools import get_travel_tools

logging.basicConfig(level=logging.INFO)  # stderr by default
# httpx logs every request URL at INFO, and our API keys are sent as query parameters
logging.getLogger("httpx").setLevel(logging.WARNING)
logging.getLogger("httpcore").setLevel(logging.WARNING)

mcp = MCPServer(
    "travel-tools",
    instructions=(
        "Flight search (Google Flights data), offline airport lookup and weather (OpenWeatherMap). "
        "Resolve city names to IATA codes with search_airports before searching flights."
    ),
)

# The parameter constraints below reuse the exact patterns the in-app agent validates with
# (src/tools/schemas.py), so both entry points accept and reject the same inputs.
IataCode = Annotated[str, Field(pattern=IATA, description="3-letter IATA airport code, e.g. 'JFK'")]
IsoDate = Annotated[str, Field(pattern=DATE, description="Date as YYYY-MM-DD")]
City = Annotated[str, Field(min_length=2, max_length=100, description="City name, e.g. 'Paris'")]


@mcp.tool()
async def search_airports(
    keyword: Annotated[str, Field(min_length=2, max_length=100, description="City or airport name")],
) -> dict[str, Any]:
    """Resolve a city or airport name into IATA codes. Use before search_flights when a city has several airports."""
    return await get_travel_tools().search_airports(keyword)


@mcp.tool()
async def search_flights(
    origin: IataCode,
    destination: IataCode,
    departure_date: IsoDate | None = None,
    return_date: IsoDate | None = None,
    adults: Annotated[int, Field(ge=1, le=9)] = 1,
    travel_class: Literal["ECONOMY", "PREMIUM_ECONOMY", "BUSINESS", "FIRST"] | None = None,
    nonstop_only: bool = False,
    max_results: Annotated[int, Field(ge=1, le=10)] = 5,
) -> dict[str, Any]:
    """Search flight offers between two airports. Results are sorted cheapest first; the cheapest and fastest are tagged."""
    return await get_travel_tools().search_flights(
        origin=origin,
        destination=destination,
        departure_date=departure_date,
        return_date=return_date,
        adults=adults,
        travel_class=travel_class,
        nonstop_only=nonstop_only,
        max_results=max_results,
    )


@mcp.tool()
async def get_weather(city: City) -> dict[str, Any]:
    """Current weather for a city (cached for 10 minutes)."""
    return await get_travel_tools().get_weather(city)


@mcp.tool()
async def get_weather_forecast(city: City, target_date: IsoDate | None = None) -> dict[str, Any]:
    """Weather forecast for a city up to 5 days ahead. Omit target_date for a 5-day outlook."""
    return await get_travel_tools().get_weather_forecast(city, target_date)


if __name__ == "__main__":
    mcp.run(transport="stdio")
