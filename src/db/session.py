"""Database engine and session factory (async SQLAlchemy)."""
from collections.abc import AsyncIterator

from sqlalchemy import event
from sqlalchemy.engine import make_url
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker, create_async_engine

from src.api.config import settings


def build_engine_args(raw_url: str) -> tuple[str, dict]:
    """
    Turn whatever DATABASE_URL a hosting provider gives us into something asyncpg accepts.

    - Render/Heroku hand out "postgres://..." or "postgresql://..."; SQLAlchemy needs to be told
      to use the async driver: "postgresql+asyncpg://...".
    - Neon/Supabase URLs end in "?sslmode=require". That is a libpq option, asyncpg does not
      understand it and crashes, so we strip it and pass ssl=... to asyncpg instead.
    """
    url = make_url(raw_url)
    connect_args: dict = {}

    if url.drivername in ("postgres", "postgresql"):
        url = url.set(drivername="postgresql+asyncpg")

    if url.drivername == "postgresql+asyncpg":
        query = dict(url.query)
        sslmode = query.pop("sslmode", None)
        query.pop("channel_binding", None)
        if sslmode and sslmode != "disable":
            connect_args["ssl"] = sslmode
        url = url.set(query=query)

    return url.render_as_string(hide_password=False), connect_args


_url, _connect_args = build_engine_args(settings.database_url)

engine = create_async_engine(_url, connect_args=_connect_args, pool_pre_ping=True)

if engine.dialect.name == "sqlite":
    # SQLite ignores FOREIGN KEY constraints unless asked. Postgres always enforces them, so
    # turn them on for the SQLite used in tests; otherwise ON DELETE rules would go untested.
    @event.listens_for(engine.sync_engine, "connect")
    def _enforce_sqlite_foreign_keys(dbapi_connection, _record):
        cursor = dbapi_connection.cursor()
        cursor.execute("PRAGMA foreign_keys=ON")
        cursor.close()

# expire_on_commit=False: objects stay readable after commit (no surprise lazy-loads in async code)
SessionLocal = async_sessionmaker(engine, expire_on_commit=False)


async def get_db() -> AsyncIterator[AsyncSession]:
    """FastAPI dependency: one database session per request, always closed afterwards."""
    async with SessionLocal() as session:
        yield session
