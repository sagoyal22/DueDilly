from contextlib import contextmanager
from pathlib import Path
import runpy
from unittest.mock import MagicMock

import pytest
from alembic.util import CommandError
from sqlalchemy.engine import Connection
from sqlalchemy.exc import SQLAlchemyError

from src.database import migration_catalog, verify_migrations
from src.database.connection import DatabaseConnectionError
from src.database.migration_sandbox import SandboxError, load_migration_sandbox


RUN_ID = "a" * 32
SECRET = "synthetic@:/%?#"


@pytest.fixture
def sandbox():
    return load_migration_sandbox({
        "DUEDILLY_MIGRATION_SANDBOX_ID": RUN_ID,
        "DUEDILLY_MIGRATION_SANDBOX_PORT": "55433",
        "DUEDILLY_MIGRATION_SANDBOX_PASSWORD": SECRET,
    })


def test_configuration_requires_dedicated_settings():
    with pytest.raises(SandboxError, match="PORT"):
        load_migration_sandbox({"DUEDILLY_DB_PORT": "5433"})
    with pytest.raises(SandboxError, match="ID"):
        load_migration_sandbox({"DUEDILLY_MIGRATION_SANDBOX_PORT": "55433"})
    with pytest.raises(SandboxError, match="PASSWORD"):
        load_migration_sandbox({
            "DUEDILLY_MIGRATION_SANDBOX_PORT": "55433", "DUEDILLY_MIGRATION_SANDBOX_ID": RUN_ID,
        })


@pytest.mark.parametrize("database", ["duedilly_dev", "duedilly_test", "postgres", "template0", "template1", "other"])
def test_wrong_or_reserved_database_rejected_before_catalog_check(sandbox, database):
    connection = MagicMock()
    connection.execute.return_value.one.return_value = (database, sandbox.role, sandbox.role, 55433, 1)
    with pytest.raises(DatabaseConnectionError):
        sandbox.verify(connection)
    connection.execute.assert_called_once()


def test_wrong_login_role_is_rejected(sandbox):
    connection = MagicMock()
    connection.execute.return_value.one.return_value = (sandbox.database, sandbox.role, "other_login", 55433, 1)
    with pytest.raises(DatabaseConnectionError, match="role"):
        sandbox.verify(connection)
    connection.execute.assert_called_once()


@pytest.mark.parametrize("failed_check", ["marker", "owns_sandbox", "restricted_role", "isolated_database", "exclusive_session"])
def test_marker_and_isolation_are_required(sandbox, failed_check):
    connection = MagicMock()
    connection.execute.return_value.one.return_value = (sandbox.database, sandbox.role, sandbox.role, 55433, 1)
    facts = dict.fromkeys(("local_address", "owns_sandbox", "restricted_role", "isolated_database", "exclusive_session"), True)
    facts["marker"] = f"duedilly-migration-sandbox:{RUN_ID}"
    facts[failed_check] = False
    connection.execute.return_value.mappings.return_value.one.return_value = facts
    with pytest.raises(SandboxError):
        sandbox.verify(connection)


def test_worker_can_share_sandbox_without_bypassing_other_admission_checks(sandbox):
    connection = MagicMock()
    connection.execute.return_value.one.return_value = (sandbox.database, sandbox.role, sandbox.role, 55433, 1)
    facts = {
        "local_address": True, "owns_sandbox": True, "restricted_role": True,
        "isolated_database": True, "exclusive_session": False,
        "marker": f"duedilly-migration-sandbox:{RUN_ID}",
    }
    connection.execute.return_value.mappings.return_value.one.return_value = facts
    sandbox.verify(connection, require_exclusive=False)
    facts["isolated_database"] = False
    with pytest.raises(SandboxError, match="isolation"):
        sandbox.verify(connection, require_exclusive=False)
    facts["marker"] = "wrong marker"
    with pytest.raises(SandboxError, match="marker"):
        sandbox.verify(connection, require_exclusive=False)


def test_missing_authorization_does_not_open_engine(sandbox, monkeypatch):
    create = MagicMock()
    monkeypatch.setattr(verify_migrations, "database_engine", create)
    with pytest.raises(SandboxError, match="authorize"):
        verify_migrations.verify_migrations(sandbox)
    create.assert_not_called()


def test_alembic_sandbox_path_uses_the_verified_transaction(sandbox, monkeypatch):
    path = Path(__file__).resolve().parents[1] / "alembic" / "env.py"
    run = runpy.run_path(str(path))["run_migrations"]
    context = MagicMock()
    connection = MagicMock(spec=Connection)
    connection.in_transaction.return_value = True
    context.config.cmd_opts = None
    context.is_offline_mode.return_value = False
    context.config.attributes = {"duedilly_migration_sandbox": (sandbox, connection, False)}
    monkeypatch.setitem(run.__globals__, "context", context)
    verified = MagicMock()
    monkeypatch.setattr(type(sandbox), "verify", verified)
    with pytest.raises(CommandError, match="Invalid disposable"):
        run()
    verified.assert_not_called()
    context.config.attributes = {"duedilly_migration_sandbox": (sandbox, connection, True)}
    context.configure.side_effect = lambda **options: verified.assert_called_once_with(connection)
    run()
    assert context.configure.call_args.kwargs["connection"] is connection
    assert context.configure.call_args.kwargs["version_table_schema"] == "public"
    context.run_migrations.assert_called_once()


def test_preflight_rejects_any_unexpected_objects():
    connection = MagicMock()
    connection.execute.return_value.scalar_one.return_value = True
    with pytest.raises(SandboxError, match="unexpected objects"):
        migration_catalog.verify_empty(connection)


@pytest.mark.parametrize(("tables", "head", "message"), [
    (["alembic_version"], ["001"], "application tables"),
    ([*migration_catalog.SOURCE, "alembic_version"], ["002"], "expected head"),
])
def test_stage_rejects_table_and_revision_mismatch(monkeypatch, tables, head, message):
    inspector = MagicMock()
    inspector.get_table_names.return_value = tables
    monkeypatch.setattr(migration_catalog, "inspect", lambda connection: inspector)
    connection = MagicMock()
    connection.execute.return_value.scalars.return_value.all.return_value = head
    with pytest.raises(SandboxError, match=message):
        migration_catalog.verify_stage(connection, "001")
    connection.begin_nested.assert_not_called()


def test_catalog_drift_rolls_back_temporary_reference(monkeypatch):
    from sqlalchemy.dialects.postgresql import dialect

    inspector = MagicMock()
    inspector.get_table_names.return_value = [*migration_catalog.SOURCE, "alembic_version"]
    monkeypatch.setattr(migration_catalog, "inspect", lambda connection: inspector)
    connection = MagicMock()
    connection.dialect = dialect()
    connection.execute.return_value.scalars.return_value.all.return_value = ["001"]
    monkeypatch.setattr(
        migration_catalog, "catalog",
        lambda connection, schema, name: {
            "columns": {"id": ("bigint", schema == "pg_temp")}, "constraints": {}, "explicit indexes": {},
        },
    )
    with pytest.raises(SandboxError, match="companies: columns differ"):
        migration_catalog.verify_stage(connection, "001")
    assert connection.exec_driver_sql.call_args_list[0].args[0].lstrip().startswith("CREATE TEMPORARY TABLE companies")
    connection.begin_nested.return_value.rollback.assert_called_once()


@pytest.mark.parametrize("fail", [False, True])
def test_migration_sequence_and_transaction_cleanup(sandbox, monkeypatch, fail):
    events = []
    engine = MagicMock()
    connection = engine.begin.return_value.__enter__.return_value
    connection.execute.return_value.scalar_one.return_value = True

    @contextmanager
    def engine_for(settings):
        try:
            yield engine
        finally:
            events.append("dispose")

    def upgrade(config, target):
        assert config.attributes["duedilly_migration_sandbox"] == (sandbox, connection, True)
        events.append(("up", target))
        if fail and target == "002":
            raise SQLAlchemyError(SECRET)

    def downgrade(config, target):
        events.append(("down", target))

    def stage(connection, revision):
        events.append(("verify", revision))
        return len(migration_catalog.TABLES[revision]), 0

    monkeypatch.setattr(type(sandbox), "verify", lambda *_: events.append("identity"))
    monkeypatch.setattr(verify_migrations, "database_engine", engine_for)
    monkeypatch.setattr(verify_migrations, "verify_empty", lambda _: events.append("empty"))
    monkeypatch.setattr(verify_migrations, "verify_stage", stage)
    monkeypatch.setattr(verify_migrations.command, "upgrade", upgrade)
    monkeypatch.setattr(verify_migrations.command, "downgrade", downgrade)
    assert SECRET not in repr(sandbox)
    if fail:
        with pytest.raises(SandboxError, match="upgrade 002") as error:
            verify_migrations.verify_migrations(sandbox, allow_destroy=True)
        assert SECRET not in str(error.value)
        assert events == ["identity", "empty", ("up", "001"), ("verify", "001"), ("up", "002"), "dispose"]
        assert engine.begin.return_value.__exit__.call_args.args[0] is SandboxError
    else:
        verify_migrations.verify_migrations(sandbox, allow_destroy=True)
        assert events == [
            "identity", "empty", ("up", "001"), ("verify", "001"), ("up", "002"), ("verify", "002"),
            ("up", "003"), ("verify", "003"), ("down", "002"), ("verify", "002"),
            ("down", "001"), ("verify", "001"), ("down", "base"), ("verify", None),
            ("up", "head"), ("verify", "003"), "dispose",
        ]
        assert engine.begin.return_value.__exit__.call_args.args[0] is None
