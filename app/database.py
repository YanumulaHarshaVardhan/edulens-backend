"""SQLAlchemy engine, SQLite pragmas, and session management."""

from collections.abc import Generator
from typing import Any

from sqlalchemy import Engine, create_engine, event
from sqlalchemy.orm import DeclarativeBase, Session, sessionmaker

from app.config import get_settings


class Base(DeclarativeBase):
    """Base class for all ORM models."""


def _configure_sqlite_connection(dbapi_connection: Any, _connection_record: Any) -> None:
    cursor = dbapi_connection.cursor()
    try:
        cursor.execute("PRAGMA foreign_keys = ON")
        cursor.execute("PRAGMA journal_mode = WAL")
        cursor.execute("PRAGMA busy_timeout = 5000")
    finally:
        cursor.close()


def create_db_engine(database_url: str) -> Engine:
    is_sqlite = database_url.startswith("sqlite")
    connect_args: dict[str, Any] = {}
    if is_sqlite:
        connect_args = {"check_same_thread": False, "timeout": 5.0}

    db_engine = create_engine(
        database_url,
        connect_args=connect_args,
        future=True,
    )

    if is_sqlite:
        event.listen(db_engine, "connect", _configure_sqlite_connection)

    return db_engine


engine = create_db_engine(get_settings().database_url)
SessionLocal = sessionmaker(bind=engine, autocommit=False, autoflush=False, future=True)


def init_db(target_engine: Engine | None = None) -> None:
    """Create database tables if they do not exist."""
    from app import models  # noqa: F401 - ensures models are registered on Base.metadata

    Base.metadata.create_all(bind=target_engine or engine)


def get_db() -> Generator[Session, None, None]:
    """FastAPI dependency providing a request-scoped DB session."""
    db = SessionLocal()
    try:
        yield db
    finally:
        db.close()
