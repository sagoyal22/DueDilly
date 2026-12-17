"""Explicitly authorized upgrade/downgrade verification on a disposable cluster."""

import argparse
from pathlib import Path
import sys

from alembic import command
from alembic.config import Config
from alembic.util import CommandError
from sqlalchemy import text
from sqlalchemy.exc import SQLAlchemyError

from src.database.config import DatabaseConfigurationError
from src.database.connection import DatabaseConnectionError, database_engine
from src.database.migration_catalog import verify_empty, verify_stage
from src.database.migration_sandbox import MigrationSandbox, SandboxError, load_migration_sandbox


def verify_migrations(sandbox: MigrationSandbox, *, allow_destroy: bool = False) -> None:
    if allow_destroy is not True:
        raise SandboxError("Pass --allow-destructive-migration-verification to authorize this sandbox run.")

    config = Config(str(Path(__file__).resolve().parents[2] / "alembic.ini"))
    with database_engine(sandbox.settings()) as engine, engine.begin() as connection:
        connection.exec_driver_sql("SET LOCAL search_path TO pg_catalog")
        sandbox.verify(connection)
        if not connection.execute(text("SELECT pg_try_advisory_xact_lock(743001)")).scalar_one():
            raise SandboxError("Another migration verification owns the sandbox lock.")
        verify_empty(connection)
        connection.exec_driver_sql("SET LOCAL search_path TO public, pg_catalog")
        config.attributes["duedilly_migration_sandbox"] = (sandbox, connection, allow_destroy)
        for operation, destination, expected in (
            (command.upgrade, "001", "001"),
            (command.upgrade, "002", "002"),
            (command.upgrade, "003", "003"),
            (command.downgrade, "002", "002"),
            (command.downgrade, "001", "001"),
            (command.downgrade, "base", None),
            (command.upgrade, "head", "003"),
        ):
            label = f"{operation.__name__} {destination}"
            try:
                operation(config, destination)
                tables, indexes = verify_stage(connection, expected)
            except (SQLAlchemyError, CommandError):
                raise SandboxError(f"{label}: PostgreSQL or Alembic rejected the operation; transaction aborted.") from None
            except SandboxError as error:
                raise SandboxError(f"{label}: {error}") from None
            print(f"{label}: {tables} application tables, {indexes} explicit indexes, revision {expected or 'base'}.")
    print("Migration verification committed at revision 003.")


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--allow-destructive-migration-verification", action="store_true")
    arguments = parser.parse_args()
    if not arguments.allow_destructive_migration_verification:
        parser.error("pass --allow-destructive-migration-verification after provisioning the isolated sandbox")
    try:
        sandbox = load_migration_sandbox()
        verify_migrations(sandbox, allow_destroy=True)
    except (SandboxError, DatabaseConfigurationError, DatabaseConnectionError) as error:
        print(f"Migration verification failed: {error}", file=sys.stderr)
        return 1
    except (SQLAlchemyError, CommandError):
        print("Migration verification failed while opening or checking the sandbox transaction.", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
