from datetime import datetime, timedelta

import httpx
import pytest

from src.tools.travel_tools import TravelTools, _parse_iso8601_duration_minutes, _price_value

AMADEUS = "https://test.api.amadeus.com"
WEATHER = "https://api.openweathermap.org/data/2.5"


def future_date(days: int = 10) -> str:
    return (datetime.now() + timedelta(days=days)).strftime("%Y-%m-%d")


def flight_offer(price: str, duration: str, carrier: str = "AF", number: str = "11") -> dict:
    """The smallest Amadeus 'flight offer' our parser accepts."""
    return {
        "price": {"total": price, "currency": "USD"},
        "itineraries": [
            {
                "duration": duration,
                "segments": [
                    {
                        "carrierCode": carrier,
                        "number": number,
                        "departure": {"iataCode": "JFK", "at": "2030-01-01T10:00:00"},
                        "arrival": {"iataCode": "CDG", "at": "2030-01-01T22:00:00"},
                    }
                ],
            }
        ],
    }


@pytest.fixture
def tools(respx_mock) -> TravelTools:
    # every Amadeus call first asks for an OAuth token
    respx_mock.post(f"{AMADEUS}/v1/security/oauth2/token").respond(
        json={"access_token": "tok", "expires_in": 1799}
    )
    return TravelTools()


# ---- pure helpers ------------------------------------------------------------------


@pytest.mark.parametrize(
    ("iso", "minutes"),
    [("PT7H30M", 450), ("PT45M", 45), ("PT2H", 120), ("", 0), ("garbage", 0)],
)
def test_parse_iso8601_duration_minutes(iso, minutes):
    assert _parse_iso8601_duration_minutes(iso) == minutes


def test_price_value_parses_and_falls_back_to_infinity():
    assert _price_value("$450.00 USD") == 450.0
    assert _price_value("not a price") == float("inf")


# ---- flights -----------------------------------------------------------------------


async def test_search_flights_sorts_by_price_and_tags_cheapest_and_fastest(tools, respx_mock):
    respx_mock.get(f"{AMADEUS}/v2/shopping/flight-offers").respond(
        json={
            "data": [
                flight_offer("900.00", "PT8H", number="1"),
                flight_offer("400.00", "PT12H", number="2"),  # cheapest, slowest
                flight_offer("650.00", "PT7H", number="3"),  # fastest
            ]
        }
    )

    result = await tools.search_flights("JFK", "CDG", departure_date=future_date())

    assert result["success"] is True
    assert [f["flight_number"] for f in result["flights"]] == ["AF2", "AF3", "AF1"]
    assert result["flights"][0]["tags"] == ["cheapest"]
    assert result["flights"][1]["tags"] == ["fastest"]


async def test_search_flights_rejects_past_dates_without_calling_the_api(tools, respx_mock):
    flights_route = respx_mock.get(f"{AMADEUS}/v2/shopping/flight-offers")

    result = await tools.search_flights("JFK", "CDG", departure_date="2020-01-01")

    assert result["error"] == "past_date"
    assert not flights_route.called


async def test_search_flights_rejects_malformed_dates(tools):
    result = await tools.search_flights("JFK", "CDG", departure_date="next friday")

    assert result["error"] == "invalid_date"


async def test_search_flights_reports_empty_inventory(tools, respx_mock):
    respx_mock.get(f"{AMADEUS}/v2/shopping/flight-offers").respond(json={"data": []})

    result = await tools.search_flights("KTM", "PKR", departure_date=future_date())

    assert result["success"] is True
    assert result["count"] == 0
    assert "No inventory" in result["note"]


async def test_search_flights_surfaces_upstream_4xx(tools, respx_mock):
    respx_mock.get(f"{AMADEUS}/v2/shopping/flight-offers").respond(400, text="bad airport code")

    result = await tools.search_flights("XXX", "YYY", departure_date=future_date())

    assert result["success"] is False
    assert result["error"] == "HTTP 400"


async def test_amadeus_token_is_refreshed_after_a_401(tools, respx_mock):
    route = respx_mock.get(f"{AMADEUS}/v1/reference-data/locations").mock(
        side_effect=[
            httpx.Response(401),
            httpx.Response(200, json={"data": [{"name": "Heathrow", "iataCode": "LHR"}]}),
        ]
    )

    result = await tools.search_airports("London")

    assert result["success"] is True
    assert result["matches"][0]["iata_code"] == "LHR"
    assert route.call_count == 2


# ---- weather -----------------------------------------------------------------------


async def test_get_weather_success(respx_mock):
    respx_mock.get(f"{WEATHER}/weather").respond(
        json={
            "name": "Pokhara",
            "sys": {"country": "NP"},
            "main": {"temp": 24.5, "feels_like": 25.0, "humidity": 70},
            "weather": [{"main": "Clouds", "description": "scattered clouds"}],
            "wind": {"speed": 2.1},
        }
    )

    result = await TravelTools().get_weather("Pokhara")

    assert result["success"] is True
    assert result["temperature"] == 24.5
    assert result["country"] == "NP"


async def test_get_weather_unknown_city(respx_mock):
    respx_mock.get(f"{WEATHER}/weather").respond(404, json={"message": "city not found"})

    result = await TravelTools().get_weather("Nowhereville")

    assert result["success"] is False
    assert result["error"] == "HTTP 404"
