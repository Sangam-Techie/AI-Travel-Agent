"""
Manual check that your real API keys work. Hits Amadeus and OpenWeatherMap.

Run from the project root:  uv run python scripts/smoke_live_apis.py
This is NOT part of the automated test suite (it needs keys and the network).
"""
import asyncio

from src.tools.travel_tools import TravelTools


async def main() -> None:
    tools = TravelTools()

    print("1. Airport lookup: London")
    airports = await tools.search_airports("London")
    print("  ", airports if not airports["success"] else [m["iata_code"] for m in airports["matches"]])

    print("2. Flights JFK -> CDG (7 days out)")
    flights = await tools.search_flights("JFK", "CDG")
    print("  ", flights.get("message") or f"{flights['count']} offers")

    print("3. Current weather: Paris")
    weather = await tools.get_weather("Paris")
    print("  ", weather.get("message") or f"{weather['temperature']} C, {weather['description']}")

    print("4. Forecast: Paris")
    forecast = await tools.get_weather_forecast("Paris")
    print("  ", forecast.get("message") or f"{len(forecast['forecast'])} days")


if __name__ == "__main__":
    asyncio.run(main())
