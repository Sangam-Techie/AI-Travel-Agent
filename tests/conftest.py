"""
Test configuration.

The environment variables are set BEFORE any `src` module is imported, because
src/api/config.py builds the Settings object at import time and fails if the
required values are missing. They are assigned (not setdefault) so that real keys
from your shell or .env can never leak into a test run.
"""
import os
import tempfile
from pathlib import Path

import pytest

os.environ["GROQ_API_KEY"] = "test-groq-key"
os.environ["SERPAPI_API_KEY"] = "test-serpapi-key"
os.environ["FLIGHT_SEARCHES_PER_DAY"] = "8"
os.environ["OPENWEATHER_API_KEY"] = "test-weather-key"
os.environ["JWT_SECRET"] = "test-secret-test-secret-test-secret-0123"
os.environ["ALLOWED_ORIGINS"] = '["http://localhost:8000"]'
# Unit tests use a throw-away SQLite file instead of Postgres: no server needed, runs in ms.
TEST_DB_FILE = Path(tempfile.mkdtemp()) / "test.db"
os.environ["DATABASE_URL"] = f"sqlite+aiosqlite:///{TEST_DB_FILE}"


@pytest.fixture
async def db_tables():
    """Create all tables before a test and drop them afterwards, so tests never share data."""
    from src.db.models import Base
    from src.db.session import engine

    async with engine.begin() as conn:
        await conn.run_sync(Base.metadata.create_all)
    yield
    async with engine.begin() as conn:
        await conn.run_sync(Base.metadata.drop_all)
    await engine.dispose()


@pytest.fixture
async def client(db_tables):
    """An HTTP client wired straight into the FastAPI app (no server, no network)."""
    import httpx

    from src.api.server import app

    transport = httpx.ASGITransport(app=app)
    async with httpx.AsyncClient(transport=transport, base_url="http://test") as c:
        yield c


@pytest.fixture
def make_user(client):
    """Factory: registers a user, logs in, returns an Authorization header dict."""

    async def _make(email: str = "user@example.com", password: str = "correct-horse-battery"):
        await client.post("/auth/register", json={"email": email, "password": password})
        response = await client.post("/auth/login", json={"email": email, "password": password})
        return {"Authorization": f"Bearer {response.json()['access_token']}"}

    return _make


@pytest.fixture(autouse=True)
def _reset_shared_state():
    """Module-level caches and rate-limit counters must not leak from one test into the next."""
    from src.api.ratelimit import chat_limiter, login_limiter
    from src.tools.travel_tools import clear_weather_caches, reset_flight_state

    clear_weather_caches()
    reset_flight_state()
    chat_limiter.reset()
    login_limiter.reset()
    yield
    clear_weather_caches()
    chat_limiter.reset()
    login_limiter.reset()


@pytest.fixture
def script_llm(monkeypatch):
    """
    Replace the real model with a scripted one for the whole /chat flow.

        llm = script_llm([text_reply("hi")])

    Every agent the server creates shares this FakeLLM, so tests can also inspect exactly
    what the server sent to the "model".
    """
    from tests.fakes import FakeLLM

    def _install(responses):
        from src.agents.travel_agent import create_travel_agent

        llm = FakeLLM(responses)

        def factory(history=None, **kwargs):
            agent = create_travel_agent(history=history, **kwargs)
            agent.llm = llm
            return agent

        monkeypatch.setattr("src.api.server.create_travel_agent", factory)
        return llm

    return _install
