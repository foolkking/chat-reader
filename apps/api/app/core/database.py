from collections.abc import Generator

from sqlalchemy import create_engine, text
from sqlalchemy.orm import DeclarativeBase
from sqlalchemy.orm import Session, sessionmaker

from app.core.config import get_settings
from app.core.memory import effective_total_memory_bytes


def _statement_cache_options(capacity: int | None) -> dict[str, int]:
    # Each process caches compiled SQL independently. On small stacks the
    # long-lived API can retain hundreds of cold plans across unrelated jobs.
    # Eviction only recompiles SQL, leaving results and the connection pool alone.
    if capacity is not None and 0 < capacity <= 512 << 20:
        return {"query_cache_size": 96}
    return {}


def _pool_options(url: str, capacity: int | None) -> dict[str, int | bool]:
    # PostgreSQL keeps a backend and its private buffers for each idle
    # connection. Retain three hot connections while keeping the original
    # peak of fifteen. Other database dialects may not use QueuePool at all.
    if url.startswith("postgresql") and capacity is not None and 0 < capacity <= 256 << 20:
        return {"pool_size": 3, "max_overflow": 12, "pool_use_lifo": True}
    return {}


settings = get_settings()
_capacity = effective_total_memory_bytes()
engine = create_engine(
    settings.database_url, pool_pre_ping=True,
    connect_args={"connect_timeout": 5} if settings.database_url.startswith("postgresql") else {},
    **_statement_cache_options(_capacity),
    **_pool_options(settings.database_url, _capacity),
)
SessionLocal = sessionmaker(bind=engine, autoflush=False, autocommit=False)


class Base(DeclarativeBase):
    pass


def get_db() -> Generator[Session, None, None]:
    db = SessionLocal()
    try:
        yield db
    finally:
        db.close()


def check_database_connection() -> bool:
    try:
        with engine.connect() as connection:
            connection.execute(text("SELECT 1"))
        return True
    except Exception:
        return False
