"""Read-only PostgreSQL integration tests, disabled by default."""

import os

import pytest

from src.database.config import DatabaseTarget, load_database_settings
from src.database.connection import database_engine
from src.database.verify import verify_connection


@pytest.fixture
def verified_test_database():
    if os.environ.get("DUEDILLY_RUN_POSTGRES_TESTS") != "1":
        pytest.skip("Set DUEDILLY_RUN_POSTGRES_TESTS=1 to verify local PostgreSQL.")
    settings = load_database_settings(DatabaseTarget.TESTING)
    with database_engine(settings) as engine:
        yield settings, verify_connection(engine, settings)


def test_postgresql_connects_to_configured_test_database(verified_test_database):
    settings, identity = verified_test_database
    assert identity.database == settings.test_database
    assert identity.database != settings.development_database
    assert identity.role == settings.username
    assert identity.port == settings.port
