import ast
import re
import runpy
from collections import Counter
from configparser import ConfigParser
from contextlib import contextmanager
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import MagicMock

import pytest
from alembic import command
from alembic.config import CommandLine, Config
from alembic.script import ScriptDirectory
from alembic.util import CommandError
from pydantic import SecretStr
from sqlalchemy.dialects import postgresql
from sqlalchemy.schema import AddConstraint, CreateIndex, CreateTable

from src.database.config import DatabaseSettings, DatabaseTarget
from src.database.models import Base


ROOT = Path(__file__).resolve().parents[1]
ENV_FILE = ROOT / "alembic" / "env.py"
INI_FILE = ROOT / "alembic.ini"
SOURCE_TABLES = (
    "companies", "documents", "company_documents", "ingestion_runs", "run_pages",
    "statement_sets", "statements", "statement_detections", "table_blocks",
    "table_rows", "table_columns", "table_cells",
)
FINANCIAL_TABLES = ("financial_extraction_runs", "financial_records")
VALIDATION_TABLES = ("validation_runs", "validation_run_inputs", "validation_results", "validation_result_records")
CORE_TABLES = SOURCE_TABLES + FINANCIAL_TABLES + VALIDATION_TABLES
PRODUCER_KEYS = ("fk_financial_records_producer_input", "fk_financial_records_producer_result")


@pytest.fixture
def migration_env(monkeypatch):
    import src.database.config as config
    import src.database.connection as connection

    def forbidden(*args, **kwargs):
        pytest.fail("Migration environment accessed settings or tried to open an engine.")

    monkeypatch.setattr(config, "load_database_settings", forbidden)
    monkeypatch.setattr(connection, "database_engine", forbidden)
    return runpy.run_path(str(ENV_FILE))


def test_configuration_import_and_metadata_are_credential_free(migration_env):
    parsed = ConfigParser(interpolation=None)
    parsed.read(ROOT / "alembic.ini", encoding="utf-8")
    assert set(parsed["alembic"]) == {"script_location", "prepend_sys_path", "path_separator"}
    assert migration_env["target_metadata"] is Base.metadata
    assert len(Base.metadata.tables) == 18
    assert {"financial_review_events", "company_identity_evidence"}.isdisjoint(Base.metadata.tables)


@pytest.mark.parametrize("arguments", [
    [], ["target=production"], ["target"], ["target="],
    ["target=testing", "target=development"], ["target=testing", "target=testing"],
    ["target=testing", "typo=yes"],
])
def test_target_is_required_and_unambiguous(migration_env, arguments):
    with pytest.raises(CommandError):
        migration_env["migration_target"](arguments, command.upgrade)


@pytest.mark.parametrize("target", list(DatabaseTarget))
def test_downgrade_requires_separate_authorization(migration_env, target):
    parse = migration_env["migration_target"]
    args = [f"target={target.value}"]
    for authorization in ([], ["allow_downgrade=no"]):
        with pytest.raises(CommandError, match="Downgrade requires"):
            parse(args + authorization, command.downgrade)
    assert parse(args + ["allow_downgrade=yes"], command.downgrade) is target
    with pytest.raises(CommandError, match="valid only"):
        parse(args + ["allow_downgrade=yes"], command.upgrade)


def offline_sql(capsys, operation, revision_range, *, authorize_downgrade=False):
    options = ["-c", str(INI_FILE), "-x", "target=testing"]
    if authorize_downgrade:
        options.extend(["-x", "allow_downgrade=yes"])
    CommandLine().main([*options, operation, revision_range, "--sql"])
    return capsys.readouterr().out


def test_initial_revisions_form_a_single_frozen_chain():
    scripts = ScriptDirectory.from_config(Config(str(INI_FILE)))
    assert scripts.get_heads() == ["003"]
    assert [(script.revision, script.down_revision) for script in scripts.walk_revisions()] == [
        ("003", "002"), ("002", "001"), ("001", None),
    ]
    assert len(list((ROOT / "alembic" / "versions").glob("*.py"))) == 3
    for script in scripts.walk_revisions():
        syntax = ast.parse(Path(script.path).read_text(encoding="utf-8"))
        imports = {
            module
            for node in ast.walk(syntax)
            for module in (
                [alias.name for alias in node.names] if isinstance(node, ast.Import)
                else [node.module] if isinstance(node, ast.ImportFrom)
                else []
            )
        }
        assert imports <= {"sqlalchemy", "alembic", "sqlalchemy.dialects"}
        assert not any(
            isinstance(node, ast.Attribute) and node.attr in {"create_all", "drop_all"}
            for node in ast.walk(syntax)
        )


@pytest.mark.parametrize(("revision_range", "tables", "late"), [
    ("base:001", SOURCE_TABLES, False),
    ("001:002", FINANCIAL_TABLES, False),
    ("002:003", VALIDATION_TABLES, True),
    ("head", CORE_TABLES, True),
])
def test_offline_upgrade_matches_frozen_schema(migration_env, capsys, revision_range, tables, late):
    output = offline_sql(capsys, "upgrade", revision_range)
    assert "BEGIN;" in output and "COMMIT;" in output
    assert not re.search(r"(?im)^\s*(?:DROP|TRUNCATE)\b|postgresql(?:\+psycopg)?://", output)
    assert "financial_review_events" not in output and "company_identity_evidence" not in output
    creates = dict(re.findall(r"(?ms)^CREATE TABLE (\w+) \(\n(.*?)^\);", output))
    creates.pop("alembic_version", None)
    assert tuple(creates) == tables

    # Compare PostgreSQL clauses as a multiset because independent table
    # constraints can be emitted in different orders without changing DDL.
    def clauses(body):
        return Counter(line.strip().removesuffix(",") for line in body.splitlines() if line.strip())

    dialect = postgresql.dialect()
    for name, body in creates.items():
        expected = str(CreateTable(Base.metadata.tables[name]).compile(dialect=dialect))
        assert clauses(body) == clauses(expected[expected.index("(") + 1:expected.rindex(")")]), name

    indexes = {
        str(CreateIndex(index).compile(dialect=dialect)).strip()
        for name in tables for index in Base.metadata.tables[name].indexes
    }
    assert set(re.findall(r"(?m)^CREATE (?:UNIQUE )?INDEX [^;]+(?=;)", output)) == indexes
    if revision_range == "head":
        assert len(indexes) == 23
    alters = re.findall(r"(?m)^ALTER TABLE [^;]+(?=;)", output)
    if late:
        producer_constraints = {
            fk.name: fk for fk in Base.metadata.tables["financial_records"].foreign_key_constraints if fk.use_alter
        }
        assert alters == [
            str(AddConstraint(producer_constraints[name]).compile(dialect=dialect)) for name in PRODUCER_KEYS
        ]
        assert output.index(alters[0]) > output.index("CREATE TABLE validation_result_records")
    else:
        assert alters == []


def test_offline_downgrade_reverses_dependencies(migration_env, capsys):
    output = offline_sql(capsys, "downgrade", "head:base", authorize_downgrade=True)
    assert "BEGIN;" in output and "COMMIT;" in output
    drops = re.findall(r"(?m)^DROP TABLE (\w+);", output)
    assert [table for table in drops if table != "alembic_version"] == list(reversed(CORE_TABLES))
    assert not re.search(r"(?m)^DROP TABLE .*CASCADE|postgresql(?:\+psycopg)?://", output)
    assert re.findall(r"(?m)^ALTER TABLE financial_records DROP CONSTRAINT (\w+);", output) == list(
        reversed(PRODUCER_KEYS)
    )
    assert all(
        output.index(f"DROP CONSTRAINT {name}") < output.index("DROP TABLE validation_result_records")
        for name in PRODUCER_KEYS
    )


def test_actual_cli_rejects_unauthorized_downgrade_before_settings(migration_env, capsys):
    with pytest.raises(SystemExit) as error:
        CommandLine().main(["-c", str(ROOT / "alembic.ini"), "-x", "target=testing", "downgrade", "base"])
    assert error.value.code != 0
    captured = capsys.readouterr()
    assert "Downgrade requires" in captured.out + captured.err


@pytest.mark.parametrize(("target", "row", "error"), [
    (DatabaseTarget.DEVELOPMENT, ("duedilly_dev", "app", "app", 5433, 1), None),
    (DatabaseTarget.TESTING, ("duedilly_test", "app", "app", 5433, 1), None),
    (DatabaseTarget.TESTING, ("duedilly_dev", "app", "app", 5433, 1), "development database"),
    (DatabaseTarget.DEVELOPMENT, ("other", "app", "app", 5433, 1), "selected target"),
    (DatabaseTarget.TESTING, ("duedilly_test", "app", "other", 5433, 1), "role"),
    (DatabaseTarget.TESTING, ("duedilly_test", "app", "app", 5432, 1), "port"),
])
def test_online_identity_guard_precedes_migrations(migration_env, monkeypatch, target, row, error):
    run = migration_env["run_migrations"]
    migration_context = MagicMock()
    migration_context.config.cmd_opts = SimpleNamespace(cmd=(command.upgrade,))
    migration_context.get_x_argument.return_value = [f"target={target.value}"]
    migration_context.is_offline_mode.return_value = False
    settings = DatabaseSettings(
        target, "127.0.0.1", 5433, "duedilly_dev", "duedilly_test", "app", SecretStr("fake@:/%?#"),
    )
    connection = MagicMock()
    connection.execute.return_value.one.return_value = row
    engine = MagicMock()
    engine.begin.return_value.__enter__.return_value = connection

    @contextmanager
    def engine_for(loaded):
        assert loaded is settings
        assert loaded.sqlalchemy_url().password == "fake@:/%?#"
        yield engine

    def load(selected):
        assert selected is target
        return settings

    monkeypatch.setitem(run.__globals__, "context", migration_context)
    monkeypatch.setitem(run.__globals__, "load_database_settings", load)
    monkeypatch.setitem(run.__globals__, "database_engine", engine_for)
    if error:
        with pytest.raises(CommandError, match=error):
            run()
        migration_context.configure.assert_not_called()
        migration_context.run_migrations.assert_not_called()
    else:
        migration_context.configure.side_effect = lambda **options: connection.execute.assert_called_once()
        run()
        assert migration_context.configure.call_args.kwargs["connection"] is connection
        migration_context.run_migrations.assert_called_once()
    engine.begin.return_value.__exit__.assert_called_once()
