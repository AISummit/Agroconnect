"""Database engine, session factory and declarative base.

SQLite is the zero-dependency local/demo default; PostgreSQL (with the PostGIS
migration in ``migrations/versions``) is the production target. Both use the
same SQLAlchemy 2.0 session contract.
"""
from __future__ import annotations

from contextlib import contextmanager
from collections.abc import Iterator

from sqlalchemy import create_engine, event, text
from sqlalchemy.orm import DeclarativeBase, Session, sessionmaker

from app.core.config import settings


class Base(DeclarativeBase):
    """Declarative base shared by every model and migration."""


connect_args: dict = {}
engine_kwargs: dict = {"pool_pre_ping": True, "future": True}
if settings.is_sqlite:
    connect_args = {"check_same_thread": False}
    if ":memory:" in settings.database_url:
        from sqlalchemy.pool import StaticPool

        engine_kwargs["poolclass"] = StaticPool
else:
    engine_kwargs.update(pool_size=settings.db_pool_size, max_overflow=settings.db_max_overflow)

engine = create_engine(
    settings.database_url,
    echo=settings.db_echo,
    connect_args=connect_args,
    **engine_kwargs,
)


if settings.is_sqlite:

    @event.listens_for(engine, "connect")
    def _sqlite_pragmas(dbapi_connection, _record):  # pragma: no cover - driver hook
        cursor = dbapi_connection.cursor()
        cursor.execute("PRAGMA foreign_keys=ON")
        cursor.execute("PRAGMA journal_mode=WAL")
        cursor.close()


SessionLocal = sessionmaker(bind=engine, autoflush=False, autocommit=False, expire_on_commit=False, future=True)


def get_db() -> Iterator[Session]:
    """FastAPI dependency yielding a request-scoped session."""
    db = SessionLocal()
    try:
        yield db
    finally:
        db.close()


@contextmanager
def session_scope() -> Iterator[Session]:
    """Transactional scope for scripts, jobs and agents."""
    db = SessionLocal()
    try:
        yield db
        db.commit()
    except Exception:
        db.rollback()
        raise
    finally:
        db.close()


def init_db() -> None:
    """Create all tables (used by local dev/demo and the test suite)."""
    import app.models  # noqa: F401  (register mappers)

    Base.metadata.create_all(bind=engine)


def drop_all() -> None:
    import app.models  # noqa: F401

    Base.metadata.drop_all(bind=engine)


def healthcheck() -> bool:
    try:
        with engine.connect() as conn:
            conn.execute(text("SELECT 1"))
        return True
    except Exception:  # pragma: no cover - health endpoint only
        return False
