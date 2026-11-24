"""
Manual check that your real API keys work. Hits SerpApi (1 flight search) and OpenWeatherMap.

Run from the project root:  uv run python scripts/smoke_live_apis.py
This is NOT part of the automated test suite (it needs keys and the network).
"""
import asyncio

from src.tools.travel_tools import TravelTools


async def main() -> None:
    tools = TravelTools()

    print("1. Airport lookup: London (offline, no key needed)")
    airports = await tools.search_airports("London")
    print("  ", airports if not airports["success"] else [m["iata_code"] for m in airports["matches"]])

    print("2. Flights JFK -> CDG (7 days out). This spends 1 of your 250 monthly SerpApi searches")
    flights = await tools.search_flights("JFK", "CDG")
    if flights["success"]:
        cheapest = flights["flights"][0]["price"] if flights["flights"] else "none found"
        print("  ", f"{flights['count']} offers, cheapest: {cheapest}")
    else:
        print("  ", flights["message"])

    print("3. Current weather: Paris")
    weather = await tools.get_weather("Paris")
    print("  ", weather.get("message") or f"{weather['temperature']} C, {weather['description']}")

    print("4. Forecast: Paris")
    forecast = await tools.get_weather_forecast("Paris")
    print("  ", forecast.get("message") or f"{len(forecast['forecast'])} days")


if __name__ == "__main__":
    asyncio.run(main())
