"""
Pydantic models for the arguments the LLM passes to each tool.

The model generates these arguments as JSON text, so they can be wrong in ways normal
function calls never are: numbers sent as strings ("2"), made-up extra fields, or an
airport code that is not three letters. Validating here means a bad call gets a precise
error message that the model can read and correct itself, instead of reaching the flight API.
"""
from datetime import date
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field, model_validator

IATA = r"^[A-Za-z]{3}$"
DATE = r"^\d{4}-\d{2}-\d{2}$"


class ToolArgs(BaseModel):
    # Drop unknown keys (models sometimes invent parameters) instead of crashing on them
    model_config = ConfigDict(extra="ignore")


class SearchAirportsArgs(ToolArgs):
    keyword: str = Field(min_length=2, max_length=100)


class SearchFlightsArgs(ToolArgs):
    origin: str = Field(pattern=IATA, description="3-letter IATA code")
    destination: str = Field(pattern=IATA, description="3-letter IATA code")
    departure_date: str | None = Field(default=None, pattern=DATE)
    return_date: str | None = Field(default=None, pattern=DATE)
    adults: int = Field(default=1, ge=1, le=9)
    travel_class: Literal["ECONOMY", "PREMIUM_ECONOMY", "BUSINESS", "FIRST"] | None = None
    nonstop_only: bool = False
    max_results: int = Field(default=5, ge=1, le=10)


class GetWeatherArgs(ToolArgs):
    city: str = Field(min_length=2, max_length=100)


class GetWeatherForecastArgs(ToolArgs):
    city: str = Field(min_length=2, max_length=100)
    target_date: str | None = Field(default=None, pattern=DATE)


class SaveItineraryArgs(ToolArgs):
    title: str = Field(min_length=1, max_length=200)
    destination: str = Field(min_length=2, max_length=200)
    departure_date: date  # Pydantic parses "2026-12-01" into a real date, and rejects "13th of never"
    return_date: date | None = None
    summary: str | None = Field(default=None, max_length=2000)

    @model_validator(mode="after")
    def return_not_before_departure(self):
        if self.return_date and self.return_date < self.departure_date:
            raise ValueError("return_date must not be before departure_date")
        return self


TOOL_MODELS: dict[str, type[ToolArgs]] = {
    "search_airports": SearchAirportsArgs,
    "search_flights": SearchFlightsArgs,
    "get_weather": GetWeatherArgs,
    "get_weather_forecast": GetWeatherForecastArgs,
    "save_itinerary": SaveItineraryArgs,
}
