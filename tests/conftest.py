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
os.environ["AMADEUS_API_KEY"] = "test-amadeus-key"
os.environ["AMADEUS_API_SECRET"] = "test-amadeus-secret"
os.environ["OPENWEATHER_API_KEY"] = "test-weather-key"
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
