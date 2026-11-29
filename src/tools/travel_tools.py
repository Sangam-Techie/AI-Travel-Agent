import asyncio
import re
from datetime import datetime, timedelta
from functools import lru_cache

import httpx

from src.api.config import settings
from src.tools import airports
from src.tools.budget import DailyBudget
from src.tools.cache import TTLCache, cache_successful
from src.tools.flight_provider import FlightProvider, FlightProviderError, SerpApiFlights

# Shared by every TravelTools instance and every request. Weather barely changes in minutes,
# and the free OpenWeatherMap tier is rate-limited, so identical questions reuse the answer.
_weather_cache = TTLCache(ttl_seconds=600)  # current weather: 10 minutes
_forecast_cache = TTLCache(ttl_seconds=1800)  # forecast: 30 minutes


# Flights are cached for a short time, not for as long as weather: fares move. The free SerpApi
# plan has 250 searches a month, and SerpApi itself serves results up to an hour old, so a
# 15-minute repeat is not meaningfully staler. A repeat question costs nothing.
_flight_cache = TTLCache(ttl_seconds=900)
# Only real calls to the provider spend from this; answers from the cache are free.
_flight_budget = DailyBudget(lambda: settings.flight_searches_per_day)


def clear_weather_caches() -> None:
    _weather_cache.clear()
    _forecast_cache.clear()


def reset_flight_state() -> None:
    _flight_cache.clear()
    _flight_budget.reset()


def _default_departure_date() -> str:
    return (datetime.now() + timedelta(days=7)).strftime("%Y-%m-%d")


def _flight_cache_key(
    origin,
    destination,
    departure_date=None,
    return_date=None,
    adults=1,
    travel_class=None,
    nonstop_only=False,
    max_results=5,
):
    return (
        origin.upper(),
        destination.upper(),
        departure_date or _default_departure_date(),
        return_date,
        adults,
        (travel_class or "").upper(),
        bool(nonstop_only),
        max_results,
    )


def _parse_iso8601_duration_minutes(duration: str) -> int:
    """Parse an ISO 8601 duration like 'PT7H30M' into total minutes."""
    match = re.match(r"PT(?:(\d+)H)?(?:(\d+)M)?", duration or "")
    if not match:
        return 0
    hours = int(match.group(1) or 0)
    minutes = int(match.group(2) or 0)
    return hours * 60 + minutes


def _price_value(price_str: str) -> float:
    """Extract a comparable float from a '$450.00 USD' style string."""
    try:
        return float(price_str.lstrip("$").split(" ")[0])
    except (ValueError, IndexError):
        return float("inf")


class TravelTools:
    """Travel data for the agent: flights (via a FlightProvider), offline airport lookup, and OpenWeatherMap weather."""

    OPENWEATHER_BASE = "https://api.openweathermap.org/data/2.5"

    def __init__(self, flight_provider: FlightProvider | None = None):
        self.weather_key = settings.openweather_api_key
        # Injectable so a different vendor (or a test double) can be used without touching this class.
        self.flights: FlightProvider = flight_provider or SerpApiFlights(settings.serpapi_api_key)

    # ---------------------------------------------------------------------
    # internal helpers
    # ---------------------------------------------------------------------

    async def _weather_get(self, path: str, params: dict, retries: int = 2) -> httpx.Response:
        """GET against OpenWeatherMap with backoff on 429/5xx."""
        response = None
        for attempt in range(retries + 1):
            async with httpx.AsyncClient() as client:
                response = await client.get(
                    f"{self.OPENWEATHER_BASE}{path}", params=params, timeout=10.0
                )
            if response.status_code == 200:
                return response
            if response.status_code == 429 or response.status_code >= 500:
                await asyncio.sleep(1.5 * (attempt + 1))
                continue
            return response
        return response

    # ---------------------------------------------------------------------
    # public tools
    # ---------------------------------------------------------------------

    async def search_airports(self, keyword: str) -> dict:
        """
        Resolve a city or airport name into IATA codes.

        Args:
            keyword: City or airport name, e.g. 'London', 'New York', 'Charles de Gaulle'

        Returns:
            Dict with a list of matching airports and their IATA codes. This is an offline lookup,
            so it never fails because of a network problem or an API quota.
        """
        matches = airports.search_airports(keyword)
        return {
            "success": True,
            "query": keyword,
            "matches": matches,
            "count": len(matches),
        }

    @cache_successful(_flight_cache, _flight_cache_key)
    async def search_flights(
        self,
        origin: str,
        destination: str,
        departure_date: str | None = None,
        return_date: str | None = None,
        adults: int = 1,
        travel_class: str | None = None,
        nonstop_only: bool = False,
        max_results: int = 5,
    ) -> dict:
        """
        Search for flights (Google Flights data through the configured FlightProvider).

        Args:
            origin: Origin IATA airport code (e.g. 'JFK')
            destination: Destination IATA airport code (e.g. 'CDG')
            departure_date: YYYY-MM-DD. Defaults to 7 days from today if omitted.
            return_date: YYYY-MM-DD for round trips. Omit for one-way.
            adults: Number of adult travelers.
            travel_class: ECONOMY, PREMIUM_ECONOMY, BUSINESS, or FIRST.
            nonstop_only: If True, only return nonstop itineraries.
            max_results: Max number of offers to return.

        Returns:
            Dict with flight offers including price, times, stops, and layovers.
            The cheapest and fastest options (if any results) are marked with a "tags" field.
            For a round trip, each price is the round-trip total and only the outbound flight
            is described.
        """
        departure_date = departure_date or _default_departure_date()

        try:
            dep_dt = datetime.strptime(departure_date, "%Y-%m-%d")
        except ValueError:
            return {
                "success": False,
                "error": "invalid_date",
                "message": f"'{departure_date}' isn't a valid YYYY-MM-DD date.",
            }

        if dep_dt.date() < datetime.now().date():
            return {
                "success": False,
                "error": "past_date",
                "message": f"{departure_date} is in the past. Please choose a future date.",
            }

        if return_date:
            try:
                ret_dt = datetime.strptime(return_date, "%Y-%m-%d")
            except ValueError:
                return {
                    "success": False,
                    "error": "invalid_date",
                    "message": f"'{return_date}' isn't a valid YYYY-MM-DD date.",
                }
            if ret_dt < dep_dt:
                return {
                    "success": False,
                    "error": "invalid_return_date",
                    "message": f"The return date {return_date} is before the departure date {departure_date}.",
                }

        # The daily cap is checked only now, after every free check above, and only on a cache miss
        # (a cache hit never reaches this method), so it counts real provider calls and nothing else.
        if not _flight_budget.try_spend():
            return {
                "success": False,
                "error": "daily_limit",
                "message": (
                    "Flight search has reached its daily limit for this demo. Airport lookups and "
                    "weather still work; flight search will be available again tomorrow (UTC)."
                ),
            }

        try:
            offers = await self.flights.search(
                origin=origin,
                destination=destination,
                departure_date=departure_date,
                return_date=return_date,
                adults=adults,
                travel_class=travel_class,
                nonstop_only=nonstop_only,
            )
        except FlightProviderError as e:
            return {"success": False, "error": e.code, "message": e.message}
        except Exception as e:
            return {
                "success": False,
                "error": str(e),
                "message": "An error occurred while searching flights.",
            }

        flights = offers[:max_results]

        # Sort cheapest-first and tag the cheapest / fastest so the agent can call them out
        flights.sort(key=lambda f: _price_value(f["price"]))
        if flights:
            cheapest_idx = 0
            fastest_idx = min(
                range(len(flights)),
                key=lambda i: _parse_iso8601_duration_minutes(flights[i]["duration"]),
            )
            tag_map: dict[int, list[str]] = {}
            tag_map.setdefault(cheapest_idx, []).append("cheapest")
            tag_map.setdefault(fastest_idx, []).append("fastest")
            for idx, tags in tag_map.items():
                flights[idx]["tags"] = tags

        notes = []
        if not flights:
            notes.append(
                "No flights were found for this route and date. Try a nearby date, a major hub "
                "airport, or allow connections."
            )
        elif return_date:
            notes.append(
                "Prices are round-trip totals. Only the outbound flight is described; "
                "check the airline or Google Flights for the return flight's times."
            )
        notes_text = " ".join(notes) or None

        return {
            "success": True,
            "origin": origin.upper(),
            "destination": destination.upper(),
            "departure_date": departure_date,
            "return_date": return_date,
            "flights": flights,
            "count": len(flights),
            "note": notes_text,
        }

    @cache_successful(_weather_cache, lambda city: city.strip().lower())
    async def get_weather(self, city: str) -> dict:
        """
        Get CURRENT weather conditions for a city.

        Args:
            city: City name (e.g., 'Paris', 'New York')

        Returns:
            Dict with current weather information.
        """
        try:
            response = await self._weather_get(
                "/weather", params={"q": city, "appid": self.weather_key, "units": "metric"}
            )

            if response.status_code != 200:
                return {
                    "success": False,
                    "error": f"HTTP {response.status_code}",
                    "message": f"Could not fetch weather for {city}. Check the city name.",
                }

            data = response.json()
            return {
                "success": True,
                "city": data["name"],
                "country": data["sys"]["country"],
                "temperature": data["main"]["temp"],
                "feels_like": data["main"]["feels_like"],
                "humidity": data["main"]["humidity"],
                "condition": data["weather"][0]["main"],
                "description": data["weather"][0]["description"],
                "wind_speed": data["wind"]["speed"],
            }

        except Exception as e:
            return {
                "success": False,
                "error": str(e),
                "message": "An error occurred while fetching weather.",
            }

    @cache_successful(
        _forecast_cache, lambda city, target_date=None: (city.strip().lower(), target_date)
    )
    async def get_weather_forecast(self, city: str, target_date: str | None = None) -> dict:
        """
        Get a weather forecast for a city, up to 5 days out.

        Args:
            city: City name.
            target_date: YYYY-MM-DD date to forecast for. If omitted, returns the full 5-day outlook.

        Returns:
            Dict with the forecast entry closest to the target date, or a 5-day daily summary.
        """
        try:
            response = await self._weather_get(
                "/forecast", params={"q": city, "appid": self.weather_key, "units": "metric"}
            )

            if response.status_code != 200:
                return {
                    "success": False,
                    "error": f"HTTP {response.status_code}",
                    "message": f"Could not fetch forecast for {city}. Check the city name.",
                }

            data = response.json()
            entries = data.get("list", [])

            if target_date:
                try:
                    target = datetime.strptime(target_date, "%Y-%m-%d").date()
                except ValueError:
                    return {
                        "success": False,
                        "error": "invalid_date",
                        "message": f"'{target_date}' isn't a valid YYYY-MM-DD date.",
                    }

                same_day = [e for e in entries if datetime.fromtimestamp(e["dt"]).date() == target]
                if not same_day:
                    return {
                        "success": False,
                        "error": "out_of_range",
                        "message": f"{target_date} is beyond the 5-day forecast window for {city}. "
                        "OpenWeatherMap's free tier only forecasts ~5 days ahead.",
                    }

                # pick the entry closest to midday for a representative daytime reading
                best = min(same_day, key=lambda e: abs(datetime.fromtimestamp(e["dt"]).hour - 12))
                return {
                    "success": True,
                    "city": data["city"]["name"],
                    "date": target_date,
                    "temperature": best["main"]["temp"],
                    "feels_like": best["main"]["feels_like"],
                    "condition": best["weather"][0]["main"],
                    "description": best["weather"][0]["description"],
                    "humidity": best["main"]["humidity"],
                    "wind_speed": best["wind"]["speed"],
                }

            # no target date -> daily summary across the whole forecast window
            daily: dict[str, list[dict]] = {}
            for e in entries:
                day = datetime.fromtimestamp(e["dt"]).strftime("%Y-%m-%d")
                daily.setdefault(day, []).append(e)

            summary = []
            for day, day_entries in list(daily.items())[:5]:
                temps = [e["main"]["temp"] for e in day_entries]
                best = min(day_entries, key=lambda e: abs(datetime.fromtimestamp(e["dt"]).hour - 12))
                summary.append(
                    {
                        "date": day,
                        "low": round(min(temps), 1),
                        "high": round(max(temps), 1),
                        "condition": best["weather"][0]["main"],
                        "description": best["weather"][0]["description"],
                    }
                )

            return {"success": True, "city": data["city"]["name"], "forecast": summary}

        except Exception as e:
            return {
                "success": False,
                "error": str(e),
                "message": "An error occurred while fetching the forecast.",
            }


@lru_cache(maxsize=1)
def get_travel_tools() -> TravelTools:
    """
    One TravelTools for the whole process.

    The server builds a new agent on every request, so the agent must not build its own
    TravelTools each time. One shared instance also keeps the provider object alive.
    """
    return TravelTools()
