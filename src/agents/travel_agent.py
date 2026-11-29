import uuid
from datetime import datetime

from src.agents.base_agent import AgentLoop
from src.api.config import settings
from src.tools.itinerary_tools import ItineraryTools
from src.tools.schemas import TOOL_MODELS
from src.tools.travel_tools import get_travel_tools

# Tool definitions for the LLM
TRAVEL_TOOLS = [
    {
        "type": "function",
        "function": {
            "name": "search_airports",
            "description": (
                "Resolve a city or airport name into IATA airport codes. Use this before "
                "search_flights when the user gives a city name instead of a known 3-letter IATA "
                "code, especially for multi-airport cities (e.g. London, New York, Tokyo). If the "
                "user already gives an exact 3-letter IATA code, use it directly and do not look it up."
            ),
            "parameters": {
                "type": "object",
                "properties": {
                    "keyword": {
                        "type": "string",
                        "description": "City or airport name, e.g. 'London', 'Charles de Gaulle'",
                    }
                },
                "required": ["keyword"],
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "search_flights",
            "description": (
                "Search for available flights between two airports. Returns real flight data "
                "with prices, times, airlines, stops, and layovers. Cheapest and fastest options "
                "are flagged in the results."
            ),
            "parameters": {
                "type": "object",
                "properties": {
                    "origin": {
                        "type": "string",
                        "description": "Origin IATA airport code (e.g. 'JFK')",
                    },
                    "destination": {
                        "type": "string",
                        "description": "Destination IATA airport code (e.g. 'CDG')",
                    },
                    "departure_date": {
                        "type": "string",
                        "description": (
                            "Departure date as YYYY-MM-DD. Ask the user if unspecified rather "
                            "than guessing far in the future."
                        ),
                    },
                    "return_date": {
                        "type": "string",
                        "description": "Return date as YYYY-MM-DD for round trips. Omit for one-way.",
                    },
                    "adults": {
                        "type": "integer",
                        "description": "Number of adult travelers. Defaults to 1.",
                    },
                    "travel_class": {
                        "type": "string",
                        "enum": ["ECONOMY", "PREMIUM_ECONOMY", "BUSINESS", "FIRST"],
                        "description": "Cabin class. Omit if the user has no preference.",
                    },
                    "nonstop_only": {
                        "type": "boolean",
                        "description": "Set true only if the user explicitly wants nonstop/direct flights.",
                    },
                    "max_results": {
                        "type": "integer",
                        "description": "How many offers to return, default 5.",
                    },
                },
                "required": ["origin", "destination"],
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "get_weather",
            "description": (
                "Get CURRENT weather conditions for a city. Use this only when the user is "
                "asking about weather right now/today, not for a future travel date."
            ),
            "parameters": {
                "type": "object",
                "properties": {
                    "city": {
                        "type": "string",
                        "description": "City name (e.g., 'Paris', 'London', 'Tokyo')",
                    }
                },
                "required": ["city"],
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "get_weather_forecast",
            "description": (
                "Get a weather FORECAST for a city, up to 5 days out. Use this whenever the "
                "user is planning travel for a future date, instead of get_weather."
            ),
            "parameters": {
                "type": "object",
                "properties": {
                    "city": {"type": "string", "description": "City name"},
                    "target_date": {
                        "type": ["string", "null"],
                        "description": "YYYY-MM-DD date to forecast. Omit to get the full 5-day outlook.",
                    },
                },
                "required": ["city"],
            },
        },
    },
]


SAVE_ITINERARY_TOOL = {
    "type": "function",
    "function": {
        "name": "save_itinerary",
        "description": (
            "Save a trip to the user's account so they can find it later. Call this ONLY when "
            "the user explicitly asks to save, keep or bookmark a trip. Never save on your own."
        ),
        "parameters": {
            "type": "object",
            "properties": {
                "title": {"type": "string", "description": "Short name, e.g. 'Paris in May'"},
                "destination": {"type": "string", "description": "City or airport name"},
                "departure_date": {"type": "string", "description": "YYYY-MM-DD"},
                "return_date": {"type": "string", "description": "YYYY-MM-DD. Omit for one-way."},
                "summary": {
                    "type": "string",
                    "description": "The chosen flight and weather outlook, in a sentence or two.",
                },
            },
            "required": ["title", "destination", "departure_date"],
        },
    },
}


def _build_system_prompt(can_save: bool = False) -> str:
    today = datetime.now()
    save_capability = (
        "- Save a trip to the user's account (save_itinerary), but ONLY when they explicitly ask "
        "you to save or keep it. After saving, tell them what you saved.\n"
        if can_save
        else ""
    )
    return f"""You are an expert travel assistant with access to real-time flight and weather data.

Today's date is {today:%Y-%m-%d} ({today:%A}). Use this to resolve relative dates like "next Friday" \
or "in two weeks", and never suggest or accept a departure date in the past.

Your capabilities:
- Look up IATA airport codes for cities (search_airports)
- Search real flights with current prices, stops, and layovers (search_flights)
- Check current weather (get_weather) or a forecast for a future travel date (get_weather_forecast)
{save_capability}
Guidelines:
- When asked for the IATA code of a named airport (for example, Charles de Gaulle), call search_airports instead of answering from memory.
- For a flight request with city names instead of IATA codes, call search_airports once for each named city before asking the user to choose airports or clarifying anything else. Do not repeat a lookup with alternate spellings unless the first lookup returns no matches. Never guess a code when the city is ambiguous or unfamiliar.
- Example: for "Find flights from London to New York next Friday," call search_airports for London and New York before asking any follow-up question.
- If the user supplies exact 3-letter IATA codes (for example, LAX and NRT), use those codes directly; do not call search_airports for them.
- If a flight request lacks its origin, do not call search_flights. Ask the user for the missing origin; you may look up a destination airport they did provide.
- For multi-part requests, use every relevant tool. After returning tool results, continue any remaining requested lookups before giving the final answer.
- If a request can be answered without live flight, weather, or airport data, answer directly without calling a tool.
- If the user hasn't given a specific date, ask for one before searching rather than silently \
defaulting — a guessed date is rarely what they actually want. If they clearly just want a general \
sense of options, you may proceed with a stated default (say what you assumed) instead of blocking.
- For weather tied to a future trip, use get_weather_forecast with the relevant date, not get_weather.
- Present flight options clearly: price, times, duration, number of stops, and layover airports if \
any. Flight results may include a "tags" field marking the cheapest and/or fastest option — call \
these out explicitly so the user can compare at a glance.
- Always mention when a search comes back empty and why (e.g. limited test-environment inventory), \
and suggest a concrete next step (a different date, or a major hub route) rather than a flat "no flights."
- Give at least two options when possible so the user has something to compare.
- If a tool returns an error, tell the user plainly what went wrong and what to try next — don't \
paper over it or pretend the search succeeded.
- Be concise but complete: a good response lets the user actually make a decision without a follow-up.

Be friendly, professional, and helpful!"""


def create_travel_agent(
    history: list[dict] | None = None,
    user_id: uuid.UUID | None = None,
    conversation_id: uuid.UUID | None = None,
) -> AgentLoop:
    """
    Create a travel agent with real API tools, wired to the app's configured limits.

    `history` is the conversation so far (messages loaded from the database), if any.
    When `user_id` and `conversation_id` are given, the agent also gets the save_itinerary
    tool, bound to that user.
    """
    tools_instance = get_travel_tools()

    tool_functions = {
        "search_flights": tools_instance.search_flights,
        "get_weather": tools_instance.get_weather,
        "get_weather_forecast": tools_instance.get_weather_forecast,
        "search_airports": tools_instance.search_airports,
    }

    tools = list(TRAVEL_TOOLS)
    can_save = user_id is not None and conversation_id is not None
    if can_save:
        tools.append(SAVE_ITINERARY_TOOL)
        tool_functions["save_itinerary"] = ItineraryTools(user_id, conversation_id).save_itinerary

    return AgentLoop(
        system_prompt=_build_system_prompt(can_save),
        tools=tools,
        tool_functions=tool_functions,
        max_iterations=settings.max_agent_iterations,
        temperature=settings.agent_temperature,
        max_tokens=settings.llm_max_tokens,
        history=history,
        tool_models=TOOL_MODELS,
    )
