import traceback
from unittest.mock import MagicMock, patch

import pytest
from psycopg import OperationalError
from sqlalchemy import create_engine, text
from sqlalchemy.exc import SQLAlchemyError
from sqlalchemy.pool import QueuePool

from src.database.config import DatabaseConfigurationError, DatabaseTarget, load_database_settings
from src.database.connection import (
    DatabaseConnectionError,
    DatabaseSessionError,
    create_session_factory,
    database_engine,
    open_session,
    transaction,
)
from src.database.verify import DatabaseIdentity, verify_connection


PASSWORD = "synthetic:!@/ ?#%+${LITERAL}"


@pytest.fixture
def config(monkeypatch, tmp_path):
    settings = {
        "HOST": "127.0.0.1",
        "PORT": "5433",
        "DEV_NAME": "duedilly_dev",
        "TEST_NAME": "duedilly_test",
        "USER": "duedilly_app",
        "PASSWORD": PASSWORD,
    }
    for name in settings:
        monkeypatch.delenv(f"DUEDILLY_DB_{name}", raising=False)
    env_file = tmp_path / ".env"

    def load(target=DatabaseTarget.DEVELOPMENT, **overrides):
        values = settings | overrides
        env_file.write_text(
            "".join(
                f"DUEDILLY_DB_{name}='{value}'\n"
                for name, value in values.items()
                if value is not None
            ),
            encoding="utf-8",
        )
        return load_database_settings(target, env_file=env_file)

    return load


@pytest.mark.parametrize(
    ("target", "name"),
    [(DatabaseTarget.DEVELOPMENT, "duedilly_dev"), (DatabaseTarget.TESTING, "duedilly_test")],
)
def test_load_target_and_build_safe_url(config, target, name):
    settings = config(target)
    url = settings.sqlalchemy_url()
    assert settings.database_name == url.database == name
    assert url.drivername == "postgresql+psycopg"
    assert (url.host, url.port, url.username) == ("127.0.0.1", 5433, "duedilly_app")
    assert url.password == PASSWORD
    assert all(PASSWORD not in output for output in (repr(settings), repr(url), str(url)))


def test_process_environment_overrides_dotenv(config, monkeypatch):
    monkeypatch.setenv("DUEDILLY_DB_PORT", "5434")
    assert config().port == 5434


@pytest.mark.parametrize(
    ("name", "value"),
    [
        ("HOST", None), ("HOST", "host1,host2"), ("HOST", "https://localhost"),
        ("PORT", None), ("PORT", "0"), ("PORT", "65536"), ("PORT", "5433.0"),
        ("DEV_NAME", None), ("DEV_NAME", "a" * 64), ("TEST_NAME", None),
        ("TEST_NAME", ""), ("TEST_NAME", "duedilly_dev"), ("USER", None),
        ("USER", "invalid name"), ("PASSWORD", None), ("PASSWORD", "  "),
        ("PASSWORD", "a\x00b"),
    ],
)
def test_invalid_settings_identify_variable_without_showing_credentials(config, name, value):
    with pytest.raises(DatabaseConfigurationError, match=f"DUEDILLY_DB_{name}") as caught:
        config(DatabaseTarget.TESTING, **{name: value})
    assert PASSWORD not in str(caught.value)


def test_testing_rejects_swapped_local_database_names(config):
    with pytest.raises(DatabaseConfigurationError, match="separate test database"):
        config(DatabaseTarget.TESTING, DEV_NAME="duedilly_test", TEST_NAME="duedilly_dev")


def test_development_does_not_require_a_test_database(config):
    assert config(TEST_NAME=None).database_name == "duedilly_dev"


def test_engine_is_lazy_and_redacts_connection_failures(config):
    with patch("psycopg.connect", side_effect=OperationalError(PASSWORD)) as connect:
        with database_engine(config()) as engine:
            connect.assert_not_called()
            assert isinstance(engine.pool, QueuePool)
            assert engine.pool.size() == 2
            assert engine.pool.timeout() == 5
            assert engine.pool._max_overflow == 2
            assert engine.pool._pre_ping
            assert engine.hide_parameters
            with pytest.raises(DatabaseConnectionError, match="Could not connect") as caught:
                engine.connect()
            assert connect.call_args.kwargs["connect_timeout"] == 5
            assert PASSWORD not in "".join(traceback.format_exception(caught.value))
            assert caught.value.__context__ is None


def test_owned_engine_disposes_on_error(config):
    with patch("src.database.connection.create_database_engine") as create:
        with pytest.raises(RuntimeError, match="body failure"):
            with database_engine(config()):
                raise RuntimeError("body failure")
        create.return_value.dispose.assert_called_once_with()


@pytest.fixture
def session_factory():
    # SQLite supplies real transaction semantics without connecting to PostgreSQL.
    engine = create_engine("sqlite://")
    try:
        with engine.begin() as connection:
            connection.execute(text("CREATE TABLE entries (value INTEGER)"))
        yield create_session_factory(engine)
    finally:
        engine.dispose()


def test_session_transaction_commits_and_other_work_rolls_back(session_factory):
    with transaction(session_factory) as session:
        session.execute(text("INSERT INTO entries VALUES (1)"))
    assert not session.in_transaction()
    with open_session(session_factory) as unfinished:
        unfinished.execute(text("INSERT INTO entries VALUES (2)"))
    assert not unfinished.in_transaction()
    failure = RuntimeError("operation failed")
    with pytest.raises(RuntimeError) as caught:
        with transaction(session_factory) as failed:
            failed.execute(text("INSERT INTO entries VALUES (3)"))
            raise failure
    assert caught.value is failure
    assert not failed.in_transaction()
    with open_session(session_factory) as session:
        assert session.execute(text("SELECT value FROM entries")).scalars().all() == [1]


def test_session_redacts_database_errors_and_closes():
    session = MagicMock()
    factory = MagicMock(return_value=session)
    session.__exit__.return_value = False
    with pytest.raises(DatabaseSessionError) as caught:
        with open_session(factory):
            raise SQLAlchemyError(PASSWORD)
    session.__exit__.assert_called_once()
    assert caught.value.__context__ is None
    assert PASSWORD not in "".join(traceback.format_exception(caught.value))


@pytest.mark.parametrize(
    ("row", "message"),
    [
        (("duedilly_dev", "duedilly_app", "duedilly_app", 5433, 1), "development database"),
        (("other", "duedilly_app", "duedilly_app", 5433, 1), "selected target"),
        (("duedilly_test", "other", "duedilly_app", 5433, 1), "role"),
        (("duedilly_test", "duedilly_app", "other", 5433, 1), "role"),
        (("duedilly_test", "duedilly_app", "duedilly_app", 5432, 1), "port"),
        (("duedilly_test", "duedilly_app", "duedilly_app", 5433, 0), "Unexpected result"),
    ],
)
def test_verification_fails_closed_and_returns_connection(config, row, message):
    engine = MagicMock()
    connection_context = engine.connect.return_value
    connection_context.__enter__.return_value.execute.return_value.one.return_value = row
    with pytest.raises(DatabaseConnectionError, match=message):
        verify_connection(engine, config(DatabaseTarget.TESTING))
    connection_context.__exit__.assert_called_once()


def test_verified_identity(config):
    engine = MagicMock()
    connection_context = engine.connect.return_value
    connection_context.__enter__.return_value.execute.return_value.one.return_value = (
        "duedilly_test", "duedilly_app", "duedilly_app", 5433, 1
    )
    assert verify_connection(engine, config(DatabaseTarget.TESTING)) == DatabaseIdentity(
        "duedilly_test", "duedilly_app", 5433
    )
    connection_context.__exit__.assert_called_once()
