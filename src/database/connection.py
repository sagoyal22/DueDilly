"""Engine ownership and explicit session boundaries."""

from collections.abc import Iterator
from contextlib import contextmanager
from typing import Any

from sqlalchemy import create_engine, event
from sqlalchemy.engine import Dialect, Engine
from sqlalchemy.exc import SQLAlchemyError
from sqlalchemy.orm import Session, sessionmaker
from sqlalchemy.pool import ConnectionPoolEntry

from src.database.config import DatabaseSettings


class DatabaseConnectionError(RuntimeError):
    """A connection or connectivity check failed."""


class DatabaseSessionError(RuntimeError):
    """A database operation or session cleanup failed."""


def create_database_engine(settings: DatabaseSettings) -> Engine:
    """Build a lazy engine. Its owner must dispose of it after use."""
    engine = create_engine(
        settings.sqlalchemy_url(),
        pool_size=2,
        max_overflow=2,
        pool_timeout=5,
        pool_pre_ping=True,
        connect_args={"connect_timeout": 5},
        hide_parameters=True,
    )

    @event.listens_for(engine, "do_connect")
    def connect(
        dialect: Dialect,
        _record: ConnectionPoolEntry,
        args: list[Any],
        kwargs: dict[str, Any],
    ) -> Any:
        # The driver receives the password here. Never propagate its diagnostic.
        try:
            return dialect.connect(*args, **kwargs)
        except dialect.loaded_dbapi.Error:
            pass
        raise DatabaseConnectionError(
            "Could not connect to PostgreSQL. Check server availability and authentication settings."
        )

    return engine


@contextmanager
def database_engine(settings: DatabaseSettings) -> Iterator[Engine]:
    """Dispose the engine after callers have returned their connections."""
    engine = create_database_engine(settings)
    try:
        yield engine
    finally:
        engine.dispose()


def create_session_factory(engine: Engine) -> sessionmaker[Session]:
    return sessionmaker(bind=engine)


@contextmanager
def open_session(factory: sessionmaker[Session]) -> Iterator[Session]:
    """Close the session and roll back any unfinished transaction on exit."""
    try:
        with factory() as session:
            yield session
    except SQLAlchemyError:
        error = DatabaseSessionError("Database operation or session cleanup failed.")
        try:
            raise error from None
        finally:
            # The caller's exception is still active when contextlib throws it in.
            error.__context__ = None


@contextmanager
def transaction(factory: sessionmaker[Session]) -> Iterator[Session]:
    """Own the transaction: commit on success, roll back on failure, then close."""
    with open_session(factory) as session, session.begin():
        yield session
