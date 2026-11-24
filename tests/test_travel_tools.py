from datetime import date, datetime, timedelta

import httpx
import pytest

from src.tools import flight_provider
from src.tools.budget import DailyBudget
from src.tools.travel_tools import (
    TravelTools,
    _flight_budget,
    _parse_iso8601_duration_minutes,
    _price_value,
)

SERPAPI = "https://serpapi.com/search.json"
WEATHER = "https://api.openweathermap.org/data/2.5"


def future_date(days: int = 10) -> str:
    return (datetime.now() + timedelta(days=days)).strftime("%Y-%m-%d")


def serp_option(price, minutes: int, airline: str = "Air France", number: str = "AF 11", stops: int = 0) -> dict:
    """The smallest SerpApi Google Flights option our parser accepts."""
    segments = []
    airports = ["JFK"] + [f"HB{i}" for i in range(stops)] + ["CDG"]
    for a, b in zip(airports, airports[1:], strict=False):
        segments.append(
            {
                "departure_airport": {"id": a, "time": "2030-01-01 10:00"},
                "arrival_airport": {"id": b, "time": "2030-01-01 22:00"},
                "duration": minutes // (stops + 1),
                "airline": airline,
                "flight_number": number,
            }
        )
    option = {"flights": segments, "total_duration": minutes, "layovers": []}
    if price is not None:
        option["price"] = price
    return option


@pytest.fixture
def tools(respx_mock) -> TravelTools:
    return TravelTools()


# ---- pure helpers ------------------------------------------------------------------


@pytest.mark.parametrize(
    ("iso", "minutes"),
    [("PT7H30M", 450), ("PT45M", 45), ("PT2H", 120), ("PT0H45M", 45), ("", 0), ("garbage", 0)],
)
def test_parse_iso8601_duration_minutes(iso, minutes):
    assert _parse_iso8601_duration_minutes(iso) == minutes


def test_price_value_parses_and_falls_back_to_infinity():
    assert _price_value("$450.00 USD") == 450.0
    assert _price_value("$450 USD") == 450.0
    assert _price_value("not a price") == float("inf")


# ---- flights -----------------------------------------------------------------------


async def test_search_flights_sorts_by_price_and_tags_cheapest_and_fastest(tools, respx_mock):
    respx_mock.get(SERPAPI).respond(
        json={
            "best_flights": [serp_option(650, 420, number="AF 3")],  # fastest
            "other_flights": [
                serp_option(900, 480, number="AF 1"),
                serp_option(400, 720, number="AF 2"),  # cheapest, slowest
            ],
        }
    )

    result = await tools.search_flights("JFK", "CDG", departure_date=future_date())

    assert result["success"] is True
    assert [f["flight_number"] for f in result["flights"]] == ["AF 2", "AF 3", "AF 1"]
    assert result["flights"][0]["tags"] == ["cheapest"]
    assert result["flights"][1]["tags"] == ["fastest"]
    first = result["flights"][0]
    assert first["price"] == "$400 USD"
    assert first["airline"] == "Air France"
    assert first["departure"] == {"time": "2030-01-01T10:00:00", "airport": "JFK"}
    assert first["arrival"] == {"time": "2030-01-01T22:00:00", "airport": "CDG"}
    assert first["duration"] == "PT12H0M"
    assert first["stops"] == 0


async def test_connections_are_reported_as_stops_and_layover_airports(tools, respx_mock):
    respx_mock.get(SERPAPI).respond(json={"best_flights": [serp_option(500, 600, stops=2)]})

    result = await tools.search_flights("JFK", "CDG", departure_date=future_date())

    flight = result["flights"][0]
    assert flight["stops"] == 2
    assert flight["layover_airports"] == ["HB0", "HB1"]


async def test_the_request_sent_to_serpapi_carries_every_search_option(tools, respx_mock):
    route = respx_mock.get(SERPAPI).respond(json={"best_flights": []})
    day = future_date()

    await tools.search_flights(
        "jfk", "cdg", departure_date=day, adults=2, travel_class="BUSINESS", nonstop_only=True
    )

    sent = route.calls.last.request.url.params
    assert sent["engine"] == "google_flights"
    assert sent["api_key"] == "test-serpapi-key"
    assert (sent["departure_id"], sent["arrival_id"]) == ("JFK", "CDG")
    assert sent["outbound_date"] == day
    assert sent["type"] == "2"  # one way
    assert sent["adults"] == "2"
    assert sent["travel_class"] == "3"  # business
    assert sent["stops"] == "1"  # nonstop only
    assert "return_date" not in sent


async def test_round_trip_sends_the_return_date_and_explains_the_prices(tools, respx_mock):
    route = respx_mock.get(SERPAPI).respond(json={"best_flights": [serp_option(800, 500)]})

    result = await tools.search_flights(
        "JFK", "CDG", departure_date=future_date(10), return_date=future_date(17)
    )

    sent = route.calls.last.request.url.params
    assert sent["type"] == "1"
    assert sent["return_date"] == future_date(17)
    assert "round-trip" in result["note"]


async def test_search_flights_rejects_past_dates_without_calling_the_api(tools, respx_mock):
    route = respx_mock.get(SERPAPI)

    result = await tools.search_flights("JFK", "CDG", departure_date="2020-01-01")

    assert result["error"] == "past_date"
    assert not route.called


async def test_search_flights_rejects_malformed_dates(tools, respx_mock):
    route = respx_mock.get(SERPAPI)

    result = await tools.search_flights("JFK", "CDG", departure_date="next friday")

    assert result["error"] == "invalid_date"
    assert not route.called


async def test_a_return_before_the_departure_is_rejected_without_spending_a_search(tools, respx_mock):
    route = respx_mock.get(SERPAPI)

    result = await tools.search_flights(
        "JFK", "CDG", departure_date=future_date(10), return_date=future_date(5)
    )

    assert result["error"] == "invalid_return_date"
    assert not route.called
    assert _flight_budget.try_spend()  # nothing was spent by the rejected request


async def test_search_flights_reports_no_results_as_success_with_a_note(tools, respx_mock):
    respx_mock.get(SERPAPI).respond(
        json={"error": "Google Flights hasn't returned any results for this query."}
    )

    result = await tools.search_flights("KTM", "PKR", departure_date=future_date())

    assert result["success"] is True
    assert result["count"] == 0
    assert "No flights were found" in result["note"]


async def test_options_without_a_price_or_in_an_unexpected_shape_are_skipped(tools, respx_mock):
    respx_mock.get(SERPAPI).respond(
        json={
            "best_flights": [
                serp_option(None, 400),  # Google listed the flight without a price
                {"flights": "surprise"},  # shape we do not understand
                serp_option(500, 400, number="AF 9"),
            ]
        }
    )

    result = await tools.search_flights("JFK", "CDG", departure_date=future_date())

    assert [f["flight_number"] for f in result["flights"]] == ["AF 9"]


async def test_max_results_limits_how_many_offers_are_returned(tools, respx_mock):
    respx_mock.get(SERPAPI).respond(
        json={"best_flights": [serp_option(100 + i, 400, number=f"AF {i}") for i in range(6)]}
    )

    result = await tools.search_flights("JFK", "CDG", departure_date=future_date(), max_results=2)

    assert result["count"] == 2


@pytest.mark.parametrize(
    ("status", "code"), [(400, "HTTP 400"), (401, "auth"), (403, "auth"), (429, "quota")]
)
async def test_upstream_errors_become_failures_with_a_clear_code(tools, respx_mock, status, code):
    respx_mock.get(SERPAPI).respond(status, text="nope")

    result = await tools.search_flights("JFK", "CDG", departure_date=future_date())

    assert result["success"] is False
    assert result["error"] == code


async def test_server_errors_are_retried_then_succeed(tools, respx_mock, monkeypatch):
    async def no_sleep(_):
        return None

    monkeypatch.setattr(flight_provider.asyncio, "sleep", no_sleep)
    route = respx_mock.get(SERPAPI).mock(
        side_effect=[
            httpx.Response(503),
            httpx.Response(200, json={"best_flights": [serp_option(300, 400)]}),
        ]
    )

    result = await tools.search_flights("JFK", "CDG", departure_date=future_date())

    assert result["success"] is True
    assert route.call_count == 2


async def test_a_network_failure_is_reported_not_raised(tools, respx_mock):
    respx_mock.get(SERPAPI).mock(side_effect=httpx.ConnectError("boom"))

    result = await tools.search_flights("JFK", "CDG", departure_date=future_date())

    assert result["success"] is False
    assert result["error"] == "network"


async def test_a_different_provider_can_be_plugged_in_without_touching_travel_tools():
    class FakeProvider:
        async def search(self, **kwargs):
            return [
                {
                    "price": "$111 USD",
                    "airline": "Test Air",
                    "flight_number": "TA 1",
                    "departure": {"time": "x", "airport": kwargs["origin"]},
                    "arrival": {"time": "y", "airport": kwargs["destination"]},
                    "duration": "PT1H0M",
                    "stops": 0,
                    "layover_airports": [],
                }
            ]

    result = await TravelTools(flight_provider=FakeProvider()).search_flights(
        "AAA", "BBB", departure_date=future_date()
    )

    assert result["flights"][0]["flight_number"] == "TA 1"


# ---- flight cache and daily cap ----------------------------------------------------


async def test_repeating_a_search_is_answered_from_the_cache(tools, respx_mock):
    route = respx_mock.get(SERPAPI).respond(json={"best_flights": [serp_option(300, 400)]})
    day = future_date()

    first = await tools.search_flights("JFK", "CDG", departure_date=day)
    again = await tools.search_flights("jfk", "cdg", departure_date=day)  # same search, other casing
    other_day = await tools.search_flights("JFK", "CDG", departure_date=future_date(11))

    assert first == again
    assert other_day["success"] is True
    assert route.call_count == 2  # the repeat cost nothing; the different date did


async def test_failed_searches_are_not_cached(tools, respx_mock):
    route = respx_mock.get(SERPAPI).mock(
        side_effect=[httpx.Response(400, text="bad"), httpx.Response(200, json={"best_flights": []})]
    )
    day = future_date()

    first = await tools.search_flights("JFK", "CDG", departure_date=day)
    second = await tools.search_flights("JFK", "CDG", departure_date=day)

    assert first["success"] is False
    assert second["success"] is True
    assert route.call_count == 2


async def test_the_daily_cap_stops_provider_calls_but_not_cached_answers(tools, respx_mock):
    route = respx_mock.get(SERPAPI).respond(json={"best_flights": [serp_option(300, 400)]})

    for n in range(8):  # the test environment allows 8 a day
        assert (await tools.search_flights("JFK", "CDG", departure_date=future_date(10 + n)))["success"]
    blocked = await tools.search_flights("JFK", "CDG", departure_date=future_date(30))
    repeat = await tools.search_flights("JFK", "CDG", departure_date=future_date(10))  # cached

    assert blocked["success"] is False
    assert blocked["error"] == "daily_limit"
    assert "tomorrow" in blocked["message"]
    assert repeat["success"] is True
    assert route.call_count == 8  # the blocked request never reached the provider


async def test_a_rejected_search_does_not_use_up_the_cap(tools, respx_mock):
    respx_mock.get(SERPAPI).respond(json={"best_flights": []})

    for _ in range(20):
        await tools.search_flights("JFK", "CDG", departure_date="2020-01-01")  # past date: rejected

    result = await tools.search_flights("JFK", "CDG", departure_date=future_date())
    assert result["success"] is True


def test_daily_budget_counts_per_day_and_starts_again_at_midnight():
    today = [date(2030, 1, 1)]
    budget = DailyBudget(lambda: 2, today=lambda: today[0])

    assert [budget.try_spend() for _ in range(3)] == [True, True, False]
    today[0] = date(2030, 1, 2)
    assert budget.try_spend() is True


def test_a_limit_of_zero_means_no_cap():
    budget = DailyBudget(lambda: 0)

    assert all(budget.try_spend() for _ in range(1000))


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
