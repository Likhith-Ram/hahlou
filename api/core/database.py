import asyncio
import os
import time
from pathlib import Path
from typing import Any, AsyncGenerator, Optional

from sqlalchemy import text
from sqlalchemy.engine import Connection
from sqlalchemy.ext.asyncio import AsyncEngine, async_sessionmaker, create_async_engine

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

# Additive SQLite column migrations applied idempotently on existing v1 DBs.
_SQLITE_MIGRATION_COLUMNS: dict[str, list[tuple[str, str, Optional[str]]]] = {
    "users": [
        ("updated_at", "DATETIME", None),
    ],
    "telephony_sessions": [
        ("carrier_call_id", "VARCHAR(128)", "ix_telephony_sessions_carrier_call_id"),
        ("stir_shaken_attestation", "VARCHAR(8)", None),
        ("forwarding_diversion", "VARCHAR(64)", None),
        ("metadata_json", "JSON", None),
    ],
    "audio_scans": [
        ("user_id", "CHAR(32)", "ix_audio_scans_user_id"),
    ],
    "audit_events": [
        ("user_id", "CHAR(32)", "ix_audit_events_user_id"),
        ("session_id", "CHAR(32)", "ix_audit_events_session_id"),
    ],
}


def reset_db_state() -> None:
    """Reset cached DB health circuit-breaker and SQLite schema init flag."""
    global _db_healthy, _last_db_check, _schema_initialized
    _db_healthy = False
    _last_db_check = 0.0
    _schema_initialized = False


def _apply_sqlite_column_migrations(sync_conn: Connection) -> None:
    """Inspect existing SQLite tables and add missing R3 columns idempotently."""
    for table_name, columns in _SQLITE_MIGRATION_COLUMNS.items():
        rows = sync_conn.execute(text(f"PRAGMA table_info({table_name})")).fetchall()
        if not rows:
            continue
        existing_cols = {row[1] for row in rows}
        for col_name, col_type, index_name in columns:
            if col_name not in existing_cols:
                sync_conn.execute(
                    text(f"ALTER TABLE {table_name} ADD COLUMN {col_name} {col_type}")
                )
            if index_name:
                sync_conn.execute(
                    text(
                        f"CREATE INDEX IF NOT EXISTS {index_name} "
                        f"ON {table_name} ({col_name})"
                    )
                )


async def _ensure_sqlite_schema(target_engine: Optional[AsyncEngine] = None) -> None:
    global _schema_initialized
    if DB_BACKEND == "postgres":
        return
    if target_engine is None and _schema_initialized:
        return
    from api.models.base import Base
    import api.models.models  # noqa: F401

    eng: Any = target_engine or engine
    async with eng.begin() as conn:
        await conn.run_sync(Base.metadata.create_all)
        await conn.run_sync(_apply_sqlite_column_migrations)
    if target_engine is None:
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
