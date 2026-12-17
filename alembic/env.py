"""Alembic entry point with explicit targets and transactional verification."""

from alembic import command, context
from alembic.util import CommandError
from sqlalchemy.engine import Connection
from sqlalchemy.exc import SQLAlchemyError

from src.database.config import DatabaseConfigurationError, DatabaseTarget, load_database_settings
from src.database.connection import DatabaseConnectionError, database_engine
from src.database.migration_sandbox import MigrationSandbox
from src.database.models import Base
from src.database.verify import verify_database_identity

target_metadata = Base.metadata


def migration_target(arguments: list[str], operation) -> DatabaseTarget:
    values = {}
    for argument in arguments:
        key, separator, value = argument.partition("=")
        if key not in {"target", "allow_downgrade"} or not separator or key in values:
            raise CommandError("Use one explicit target and at most one downgrade authorization.")
        values[key] = value
    try:
        target = DatabaseTarget(values.get("target"))
    except ValueError:
        raise CommandError("Specify exactly one -x target=development or -x target=testing.") from None

    if operation is command.downgrade:
        if values.get("allow_downgrade") != "yes":
            raise CommandError("Downgrade requires -x allow_downgrade=yes.")
    elif "allow_downgrade" in values:
        raise CommandError("Downgrade authorization is valid only for the downgrade command.")
    return target


def run_migrations() -> None:
    if "duedilly_migration_sandbox" in context.config.attributes:
        sandbox, connection, authorized = context.config.attributes["duedilly_migration_sandbox"]
        if (
            context.config.cmd_opts is not None or context.is_offline_mode() or authorized is not True
            or not isinstance(sandbox, MigrationSandbox) or not isinstance(connection, Connection)
            or not connection.in_transaction()
        ):
            raise CommandError("Invalid disposable migration verification context.")
        sandbox.verify(connection)
        context.configure(connection=connection, target_metadata=target_metadata, transactional_ddl=True,
                          compare_type=True, compare_server_default=False, version_table_schema="public")
        with context.begin_transaction():
            context.run_migrations()
        return

    # Alembic's pinned CLI records the dispatched callable in cmd_opts.cmd.
    dispatch = getattr(context.config.cmd_opts, "cmd", None)
    operation = dispatch[0] if dispatch else None
    if operation not in {command.upgrade, command.downgrade, command.current, command.revision, command.check}:
        raise CommandError("Use a supported DueDilly Alembic CLI command for database operations.")
    target = migration_target(context.get_x_argument(), operation)
    settings_options = {
        "target_metadata": target_metadata,
        "transactional_ddl": True,
        "compare_type": True,
        "compare_server_default": False,
    }
    if context.is_offline_mode():
        context.configure(dialect_name="postgresql", literal_binds=True, **settings_options)
        with context.begin_transaction():
            context.run_migrations()
        return

    try:
        settings = load_database_settings(target)
        with database_engine(settings) as engine, engine.begin() as connection:
            verify_database_identity(connection, settings)
            context.configure(connection=connection, **settings_options)
            with context.begin_transaction():
                context.run_migrations()
    except (DatabaseConfigurationError, DatabaseConnectionError) as error:
        raise CommandError(str(error)) from None
    except SQLAlchemyError:
        raise CommandError("PostgreSQL migration operation failed.") from None


if hasattr(context, "config"):
    run_migrations()
