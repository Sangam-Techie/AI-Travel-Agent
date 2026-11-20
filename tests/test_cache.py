import httpx

from src.agents.travel_agent import get_travel_tools
from src.tools.cache import TTLCache
from src.tools.travel_tools import TravelTools

WEATHER = "https://api.openweathermap.org/data/2.5"

PARIS = {
    "name": "Paris",
    "sys": {"country": "FR"},
    "main": {"temp": 14.0, "feels_like": 13.0, "humidity": 80},
    "weather": [{"main": "Rain", "description": "light rain"}],
    "wind": {"speed": 3.0},
}


class FakeClock:
    def __init__(self):
        self.now = 1000.0

    def __call__(self):
        return self.now


def test_entries_expire_without_sleeping():
    clock = FakeClock()
    cache = TTLCache(ttl_seconds=60, clock=clock)
    cache.set("k", {"v": 1})

    clock.now += 59
    assert cache.get("k") == {"v": 1}
    clock.now += 2
    assert cache.get("k") is None


def test_oldest_entry_is_evicted_when_full():
    cache = TTLCache(ttl_seconds=60, max_size=2)
    cache.set("a", 1)
    cache.set("b", 2)
    cache.set("c", 3)

    assert cache.get("a") is None
    assert cache.get("b") == 2 and cache.get("c") == 3


def test_returned_values_are_copies():
    cache = TTLCache(ttl_seconds=60)
    cache.set("k", {"list": [1]})
    cache.get("k")["list"].append(2)

    assert cache.get("k") == {"list": [1]}


async def test_second_weather_call_for_the_same_city_does_not_hit_the_api(respx_mock):
    route = respx_mock.get(f"{WEATHER}/weather").respond(json=PARIS)
    tools = TravelTools()

    first = await tools.get_weather("Paris")
    second = await tools.get_weather("  paris ")  # same city, different spelling of the input

    assert first == second
    assert route.call_count == 1


async def test_failures_are_not_cached(respx_mock):
    route = respx_mock.get(f"{WEATHER}/weather").mock(
        side_effect=[
            httpx.Response(404, json={"message": "not found"}),
            httpx.Response(200, json=PARIS),
        ]
    )
    tools = TravelTools()

    first = await tools.get_weather("Paris")
    second = await tools.get_weather("Paris")

    assert first["success"] is False
    assert second["success"] is True
    assert route.call_count == 2


async def test_cache_is_shared_across_tool_instances(respx_mock):
    # a new TravelTools per request must still benefit from the cache
    route = respx_mock.get(f"{WEATHER}/weather").respond(json=PARIS)

    await TravelTools().get_weather("Paris")
    await TravelTools().get_weather("Paris")

    assert route.call_count == 1


def test_agents_share_one_travel_tools_instance():
    assert get_travel_tools() is get_travel_tools()
