from collections.abc import Generator
import os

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

if _database_role := os.environ.get("READER_DATABASE_ROLE"):
    from sqlalchemy import event
    from app.core.database_roles import check_session

    @event.listens_for(engine, "connect")
    def _verify_database_role(connection, _record):
        with connection.transaction():
            check_session(connection, _database_role)


def verify_service_identity(expected: str) -> None:
    """Check the actual first connection before reporting a managed service ready."""
    if _database_role:
        if _database_role != expected:
            raise RuntimeError("database_service_mismatch")
        with engine.connect():
            pass


def release_surplus_connections(target=engine):
    """Install once at compact startup, before any request or worker checkout."""
    if target.dialect.name != "postgresql":
        return
    from threading import Lock
    from weakref import WeakSet
    from sqlalchemy import event
    from app.core.memory import available_memory_bytes

    # QueuePool.checkedin() includes empty records. Count only live idle
    # backends so an invalidated holder cannot cause endless reconnects.
    idle = WeakSet()
    mutex = Lock()

    def forget(_connection, record, _detail=None):
        with mutex:
            idle.discard(record)

    event.listen(target, "checkout", forget)
    event.listen(target, "invalidate", forget)
    event.listen(target, "close", forget)

    @event.listens_for(target, "checkin")
    def checkin(connection, record):
        if connection is None:
            return
        # A returned connection has already finished its transaction. Leave
        # one warm backend and never disturb active work, leases or pool limits.
        with mutex:
            available = available_memory_bytes(streaming=True) if idle else None
            if available is None or available >= 96 << 20:
                idle.add(record)
                return
        record.invalidate()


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
