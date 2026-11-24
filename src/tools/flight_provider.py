"""
Flight search providers.

`TravelTools` talks to the small `FlightProvider` interface and knows nothing about any vendor.
When a vendor changes or disappears, as Amadeus's self-service API did in July 2026, only the
class that implements this interface has to change.
"""
import asyncio
import logging
from typing import Protocol

import httpx

logger = logging.getLogger(__name__)


class FlightProviderError(Exception):
    """A search failed. `code` is a short machine-readable reason, `message` is safe to show."""

    def __init__(self, code: str, message: str):
        super().__init__(message)
        self.code = code
        self.message = message


class FlightProvider(Protocol):
    async def search(
        self,
        *,
        origin: str,
        destination: str,
        departure_date: str,
        return_date: str | None,
        adults: int,
        travel_class: str | None,
        nonstop_only: bool,
    ) -> list[dict]:
        """
        Return offers in this shape (an empty list when there are none):

            {"price": "$450 USD", "airline": "Air France", "flight_number": "AF 11",
             "departure": {"time": "2030-01-01T10:00:00", "airport": "JFK"},
             "arrival": {"time": "2030-01-01T22:00:00", "airport": "CDG"},
             "duration": "PT7H30M", "stops": 0, "layover_airports": []}

        Raise FlightProviderError when the search itself could not be completed.
        """
        ...


def _iso_time(value: str) -> str:
    """'2030-01-01 10:00' -> '2030-01-01T10:00:00' (the format the agent already saw)."""
    if len(value) == 16 and value[10] == " ":
        return value.replace(" ", "T") + ":00"
    return value


def _iso_duration(minutes: int) -> str:
    return f"PT{minutes // 60}H{minutes % 60}M"


class SerpApiFlights:
    """
    Google Flights results through SerpApi (https://serpapi.com/google-flights-api).

    Prices are what Google Flights shows, not a guaranteed bookable fare, and SerpApi may serve
    results that are up to an hour old. For a round trip the price is the round-trip total and
    only the outbound flights are described.
    """

    BASE_URL = "https://serpapi.com/search.json"
    TRAVEL_CLASS = {"ECONOMY": 1, "PREMIUM_ECONOMY": 2, "BUSINESS": 3, "FIRST": 4}
    CURRENCY = "USD"

    def __init__(self, api_key: str, timeout: float = 30.0, retries: int = 2):
        self.api_key = api_key
        self.timeout = timeout
        self.retries = retries

    async def search(
        self,
        *,
        origin: str,
        destination: str,
        departure_date: str,
        return_date: str | None,
        adults: int,
        travel_class: str | None,
        nonstop_only: bool,
    ) -> list[dict]:
        params: dict[str, str | int] = {
            "engine": "google_flights",
            "api_key": self.api_key,
            "departure_id": origin.upper(),
            "arrival_id": destination.upper(),
            "outbound_date": departure_date,
            "type": 1 if return_date else 2,  # 1 = round trip, 2 = one way
            "adults": adults,
            "currency": self.CURRENCY,
            "hl": "en",
        }
        if return_date:
            params["return_date"] = return_date
        if travel_class:
            params["travel_class"] = self.TRAVEL_CLASS[travel_class.upper()]
        if nonstop_only:
            params["stops"] = 1  # SerpApi: 1 = nonstop only

        body = await self._get(params)

        error = body.get("error")
        if error:
            if "any results" in str(error).lower():
                return []  # no flights for this query is an answer, not a failure
            raise FlightProviderError("provider_error", f"Flight search failed: {str(error)[:300]}")

        offers = []
        for option in (body.get("best_flights") or []) + (body.get("other_flights") or []):
            try:
                offer = self._parse_offer(option)
            except (KeyError, IndexError, TypeError, ValueError):
                logger.warning("Skipping a flight option SerpApi returned in an unexpected shape")
                continue
            if offer:
                offers.append(offer)
        return offers

    async def _get(self, params: dict) -> dict:
        """GET with a short backoff on 5xx. A 429 means the quota is used up, so it is not retried."""
        for attempt in range(self.retries + 1):
            try:
                async with httpx.AsyncClient() as client:
                    response = await client.get(self.BASE_URL, params=params, timeout=self.timeout)
            except httpx.HTTPError as e:
                raise FlightProviderError(
                    "network", "Could not reach the flight search service."
                ) from e

            status = response.status_code
            if status == 200:
                try:
                    return response.json()
                except ValueError as e:
                    raise FlightProviderError(
                        "bad_response", "The flight search service sent an unreadable reply."
                    ) from e
            if status in (401, 403):
                raise FlightProviderError("auth", "The flight search API key was rejected.")
            if status == 429:
                raise FlightProviderError(
                    "quota", "The flight search service's usage limit has been reached."
                )
            if status >= 500 and attempt < self.retries:
                await asyncio.sleep(1.5 * (attempt + 1))
                continue
            raise FlightProviderError(
                f"HTTP {status}", f"Flight search failed: {response.text[:300]}"
            )
        raise FlightProviderError("network", "Could not reach the flight search service.")

    def _parse_offer(self, option: dict) -> dict | None:
        price = option.get("price")
        if price is None:
            return None  # Google sometimes lists a flight without a price
        segments = option["flights"]
        first, last = segments[0], segments[-1]
        total_minutes = option.get("total_duration") or sum(s["duration"] for s in segments)

        return {
            "price": f"${price} {self.CURRENCY}",
            "airline": first.get("airline"),
            "flight_number": first.get("flight_number"),
            "departure": {
                "time": _iso_time(first["departure_airport"]["time"]),
                "airport": first["departure_airport"]["id"],
            },
            "arrival": {
                "time": _iso_time(last["arrival_airport"]["time"]),
                "airport": last["arrival_airport"]["id"],
            },
            "duration": _iso_duration(int(total_minutes)),
            "stops": len(segments) - 1,
            "layover_airports": [s["arrival_airport"]["id"] for s in segments[:-1]],
        }
