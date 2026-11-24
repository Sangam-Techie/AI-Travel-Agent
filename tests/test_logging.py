import logging
from datetime import datetime, timedelta

import pytest

import src.api.server  # noqa: F401  (importing it configures logging, as when the app starts)
import src.mcp_server  # noqa: F401
from src.tools.travel_tools import TravelTools


@pytest.mark.parametrize("entry_point", ["src.api.server", "src.mcp_server"])
def test_http_client_loggers_do_not_log_request_urls(entry_point):
    # httpx logs "HTTP Request: GET <full url>" at INFO. Our providers send their API keys as
    # query parameters, so those lines would put the keys into the log output.
    __import__(entry_point)

    # .level is the logger's own setting (not inherited), so this fails if nobody set it
    for name in ("httpx", "httpcore"):
        assert logging.getLogger(name).level >= logging.WARNING


async def test_a_flight_search_never_writes_the_api_key_to_the_logs(respx_mock, caplog):
    respx_mock.get("https://serpapi.com/search.json").respond(json={"best_flights": []})
    caplog.set_level(logging.DEBUG)
    day = (datetime.now() + timedelta(days=10)).strftime("%Y-%m-%d")

    await TravelTools().search_flights("JFK", "CDG", departure_date=day)

    assert "test-serpapi-key" not in caplog.text
