"""Run a read-only PostgreSQL connectivity and identity check."""

import argparse
import sys
from dataclasses import dataclass

from sqlalchemy import text
from sqlalchemy.engine import Connection, Engine
from sqlalchemy.exc import SQLAlchemyError

from src.database.config import (
    DatabaseConfigurationError,
    DatabaseSettings,
    DatabaseTarget,
    load_database_settings,
)
from src.database.connection import DatabaseConnectionError, database_engine


@dataclass(frozen=True)
class DatabaseIdentity:
    database: str
    role: str
    port: int


def verify_connection(engine: Engine, settings: DatabaseSettings) -> DatabaseIdentity:
    """Compare server-reported database, role and port against the selected target."""
    try:
        with engine.connect() as connection:
            return verify_database_identity(connection, settings)
    except SQLAlchemyError:
        pass
    raise DatabaseConnectionError("PostgreSQL connectivity check failed.")


def verify_database_identity(connection: Connection, settings: DatabaseSettings) -> DatabaseIdentity:
    """Check the exact connection that the caller will use."""
    try:
        database, role, login_role, port, result = connection.execute(
            text("SELECT current_database(), current_user, session_user, inet_server_port(), 1")
        ).one()
    except SQLAlchemyError:
        pass
    else:
        if settings.target is DatabaseTarget.TESTING and database in (
            settings.development_database,
            "duedilly_dev",
        ):
            raise DatabaseConnectionError("Refusing to use the development database for testing.")
        if database != settings.database_name:
            raise DatabaseConnectionError("Connected database does not match the selected target.")
        if role != settings.username or login_role != settings.username:
            raise DatabaseConnectionError("Connected PostgreSQL role does not match DUEDILLY_DB_USER.")
        if port != settings.port:
            raise DatabaseConnectionError("Connected PostgreSQL port does not match DUEDILLY_DB_PORT.")
        if result != 1:
            raise DatabaseConnectionError("Unexpected result from the PostgreSQL connectivity query.")
        return DatabaseIdentity(database, role, port)
    raise DatabaseConnectionError("PostgreSQL connectivity check failed.")


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("target", choices=[target.value for target in DatabaseTarget])
    settings_target = DatabaseTarget(parser.parse_args().target)
    try:
        settings = load_database_settings(settings_target)
        with database_engine(settings) as engine:
            identity = verify_connection(engine, settings)
    except (DatabaseConfigurationError, DatabaseConnectionError) as error:
        print(f"Verification failed: {error}", file=sys.stderr)
        return 1
    print(
        f"Verified {settings_target.value}: database={identity.database}, role={identity.role}, "
        f"port={identity.port}. Read-only query succeeded."
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
