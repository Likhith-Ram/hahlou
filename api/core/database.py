import asyncio
import os
import time
from pathlib import Path
from typing import AsyncGenerator

from sqlalchemy.ext.asyncio import create_async_engine, async_sessionmaker

# Edge-first database configuration: defaults to local SQLite (aiosqlite) so
# Hahlou works offline/on-device without Postgres, while remaining portable
# to PostgreSQL when HAHLOU_DB_BACKEND=postgres.
DB_BACKEND = os.getenv("HAHLOU_DB_BACKEND", "sqlite").lower()

if DB_BACKEND == "postgres":
    POSTGRES_USER = os.getenv("HAHLOU_DB_USER", "hahlou")
    POSTGRES_PASSWORD = os.getenv("HAHLOU_DB_PASSWORD", "")
    POSTGRES_DB = os.getenv("HAHLOU_DB_NAME", "hahlou_db")
    POSTGRES_HOST = os.getenv("HAHLOU_DB_HOST", "localhost")
    POSTGRES_PORT = os.getenv("HAHLOU_DB_PORT", "5433")
    DATABASE_URL = (
        f"postgresql+asyncpg://{POSTGRES_USER}:{POSTGRES_PASSWORD}"
        f"@{POSTGRES_HOST}:{POSTGRES_PORT}/{POSTGRES_DB}"
    )
    engine = create_async_engine(
        DATABASE_URL,
        pool_size=int(os.getenv("HAHLOU_DB_POOL_SIZE", "5")),
        max_overflow=int(os.getenv("HAHLOU_DB_MAX_OVERFLOW", "10")),
        pool_timeout=10,
        pool_recycle=1800,
        pool_pre_ping=True,
        connect_args={"timeout": 1.0, "command_timeout": 2.0},
        echo=False,
    )
else:
    _sqlite_path = Path(os.getenv("HAHLOU_SQLITE_PATH", "./data/hahlou.db"))
    _sqlite_path.parent.mkdir(parents=True, exist_ok=True)
    DATABASE_URL = f"sqlite+aiosqlite:///{_sqlite_path.as_posix()}"
    engine = create_async_engine(DATABASE_URL, echo=False)

AsyncSessionLocal = async_sessionmaker(
    bind=engine,
    autocommit=False,
    autoflush=False,
    expire_on_commit=False,
)

_db_healthy = False
_last_db_check = 0.0
_schema_initialized = False


async def _ensure_sqlite_schema() -> None:
    global _schema_initialized
    if _schema_initialized or DB_BACKEND == "postgres":
        return
    from api.models.base import Base
    import api.models.models  # noqa: F401
    async with engine.begin() as conn:
        await conn.run_sync(Base.metadata.create_all)
    _schema_initialized = True


def _is_db_offline_error(exc: BaseException) -> bool:
    if isinstance(exc, (TimeoutError, asyncio.TimeoutError, ConnectionError, OSError)):
        return True
    err_msg = str(exc).lower()
    return any(
        term in err_msg
        for term in ["connect call failed", "connectionrefused", "cannotconnectnow", "timeout"]
    )


async def get_db() -> AsyncGenerator:
    """
    Asynchronous dependency for database sessions.
    Automatically handles commit and rollback semantics.
    Uses circuit breaker pattern to prevent 10s socket timeouts in offline local dev.
    """
    global _db_healthy, _last_db_check
    now = time.monotonic()

    # If DB was recently verified offline, skip connection attempt to prevent TCP hang
    if not _db_healthy and (now - _last_db_check < 60.0):
        yield None
        return

    try:
        await _ensure_sqlite_schema()
        async with AsyncSessionLocal() as session:
            # Probe the connection before yielding so offline DBs yield None cleanly
            # instead of failing mid-handler after yield.
            await session.connection()
            _db_healthy = True
            try:
                yield session
                if session.is_active:
                    try:
                        await session.commit()
                    except Exception:
                        await session.rollback()
                        raise
            except Exception as exc:
                try:
                    await session.rollback()
                except Exception:
                    pass
                if _is_db_offline_error(exc):
                    _db_healthy = False
                    _last_db_check = now
                raise
    except Exception as outer_exc:
        if _is_db_offline_error(outer_exc):
            _db_healthy = False
            _last_db_check = now
            yield None
        else:
            raise
