"""Offline tests for the opt-in PostgreSQL fixture harness."""

from types import SimpleNamespace
from unittest.mock import MagicMock

import pytest
from pydantic import SecretStr
from sqlalchemy.dialects import postgresql
from sqlalchemy.exc import IntegrityError, OperationalError

from src.database import integrity_fixtures as fixture
from src.database import migration_catalog, verify_integrity as harness
from src.database.connection import DatabaseConnectionError
from src.database.migration_sandbox import MigrationSandbox, SandboxError


SECRET = "synthetic@:/%?#"


@pytest.fixture
def sandbox():
    return MigrationSandbox("a" * 32, 55433, SecretStr(SECRET))


def test_fixture_metadata_covers_every_table_and_named_rejection():
    assert {name for name, _ in fixture.fixture_rows()} == set(migration_catalog.TABLES["003"])
    for name, row in fixture.fixture_rows():
        table = fixture.TABLES[name]
        required = {c.name for c in table.columns if not c.nullable and c.server_default is None}
        assert required <= row.keys(), name
        table.insert().values(**row).compile(dialect=postgresql.dialect())
    for case in fixture.rejection_cases():
        case.statement.compile(dialect=postgresql.dialect())
        if case.constraint:
            names = (case.constraint,) if isinstance(case.constraint, str) else case.constraint
            assert set(names) <= {item.name for table in fixture.TABLES.values() for item in table.constraints}


def test_cli_missing_sandbox_password_is_safe(monkeypatch, capsys):
    monkeypatch.setenv("DUEDILLY_MIGRATION_SANDBOX_ID", "a" * 32)
    monkeypatch.setenv("DUEDILLY_MIGRATION_SANDBOX_PORT", "55433")
    monkeypatch.delenv("DUEDILLY_MIGRATION_SANDBOX_PASSWORD", raising=False)
    monkeypatch.setattr("sys.argv", ["verify_integrity", "--allow-live-fixture-writes"])
    open_engine = MagicMock()
    monkeypatch.setattr(harness, "database_engine", open_engine)
    assert harness.main() == 1
    assert "DUEDILLY_MIGRATION_SANDBOX_PASSWORD" in capsys.readouterr().err
    open_engine.assert_not_called()


def test_missing_authorization_does_not_open_connection(sandbox, monkeypatch):
    open_engine = MagicMock()
    monkeypatch.setattr(harness, "database_engine", open_engine)
    with pytest.raises(SandboxError, match="allow-live-fixture-writes"):
        harness.verify_integrity(sandbox)
    open_engine.assert_not_called()


def test_wrong_sandbox_identity_stops_before_catalog_or_fixtures(sandbox, monkeypatch):
    connection = MagicMock()
    connection.execute.return_value.one.return_value = ("duedilly_test", sandbox.role, sandbox.role, 55433, 1)
    catalog = MagicMock()
    monkeypatch.setattr(harness, "verify_stage", catalog)
    with pytest.raises(DatabaseConnectionError, match="selected target"):
        harness._admit(connection, sandbox)
    catalog.assert_not_called()


def test_wrong_revision_and_nonempty_data_are_rejected(sandbox, monkeypatch):
    monkeypatch.setattr(type(sandbox), "verify", lambda *_: None)
    connection = MagicMock()
    connection.execute.return_value.scalar_one.return_value = True
    inspector = MagicMock()
    inspector.get_table_names.return_value = [*migration_catalog.TABLES["003"], "alembic_version"]
    monkeypatch.setattr(migration_catalog, "inspect", lambda _: inspector)
    connection.execute.return_value.scalars.return_value.all.return_value = ["002"]
    with pytest.raises(SandboxError, match="expected head"):
        harness._admit(connection, sandbox)
    connection.begin_nested.assert_not_called()

    monkeypatch.setattr(harness, "verify_stage", MagicMock(return_value=(18, 23)))
    with pytest.raises(SandboxError, match="companies contains records"):
        harness._admit(connection, sandbox)


def driver_error(error_class, sqlstate="", name=None, column=None):
    original = RuntimeError(SECRET)
    original.sqlstate = sqlstate
    original.diag = SimpleNamespace(constraint_name=name, column_name=column)
    return error_class("synthetic statement", {}, original)


def test_expected_failures_are_isolated_in_independent_savepoints():
    primary, required = list(fixture.rejection_cases())[:2]
    connection = MagicMock(dialect=postgresql.dialect())
    savepoints = [MagicMock(), MagicMock()]
    connection.begin_nested.side_effect = savepoints
    connection.execute.side_effect = [
        driver_error(IntegrityError, "23505", "pk_companies"),
        driver_error(IntegrityError, "23502", column="legal_name"),
    ]
    harness.verify_rejection(connection, primary)
    harness.verify_rejection(connection, required)
    assert all(savepoint.__exit__.call_args.args[0] is IntegrityError for savepoint in savepoints)


def test_company_delete_and_update_have_one_referencing_fixture_fk():
    all_company_fks = set()
    applicable = set()
    for name, row in fixture.fixture_rows():
        for fk in fixture.TABLES[name].foreign_key_constraints:
            if fk.referred_table.name == "companies":
                all_company_fks.add(fk.name)
                if tuple(row.get(field) for field in fk.column_keys) == (1,):
                    applicable.add(fk.name)
    assert all_company_fks == {
        "fk_company_documents_company", "fk_statement_sets_company",
        "fk_financial_records_company", "fk_validation_results_company",
    }
    assert applicable == {"fk_company_documents_company"}
    cases = list(fixture.rejection_cases())
    deletion = next(case for case in cases if case.label == "referenced company delete")
    assert deletion.statement.is_delete
    assert deletion.sqlstate == "23001"
    assert deletion.constraint in applicable
    update = next(case for case in cases if case.label == "companies.fk_company_documents_company")
    assert update.statement.is_update and update.constraint == deletion.constraint
    assert update.sqlstate == "23001"
    assert [case.label for case in cases if case.sqlstate == "23001"] == [deletion.label, update.label]


@pytest.mark.parametrize("constraint", [
    "fk_validation_result_records_input", "fk_validation_result_records_basis_result",
])
def test_participant_input_allows_either_applicable_fk(constraint):
    case = next(case for case in fixture.rejection_cases() if case.label == "participant input outside its batch")
    connection = MagicMock(dialect=postgresql.dialect())
    connection.execute.side_effect = driver_error(IntegrityError, "23503", constraint)
    harness.verify_rejection(connection, case)


@pytest.mark.parametrize(("sqlstate", "constraint", "expected"), [
    ("23001", "fk_company_documents_company", None),
    ("23001", "fk_validation_results_company", "actual SQLSTATE 23001, constraint fk_validation_results_company"),
    ("23001", None, "actual SQLSTATE 23001, constraint (not reported)"),
    ("23503", "fk_company_documents_company", "actual SQLSTATE 23503, constraint fk_company_documents_company"),
    ("23505", "fk_company_documents_company", "actual SQLSTATE 23505, constraint fk_company_documents_company"),
    (SECRET, SECRET, "actual SQLSTATE (redacted), constraint (redacted)"),
    (None, None, "accepted a row"),
])
def test_company_delete_requires_its_exact_rejection(sqlstate, constraint, expected):
    case = next(case for case in fixture.rejection_cases() if case.label == "referenced company delete")
    connection = MagicMock(dialect=postgresql.dialect())
    if sqlstate is not None:
        connection.execute.side_effect = driver_error(IntegrityError, sqlstate, constraint)
    if expected is None:
        harness.verify_rejection(connection, case)
    else:
        with pytest.raises(SandboxError) as error:
            harness.verify_rejection(connection, case)
        assert expected in str(error.value)
        assert SECRET not in str(error.value)
        assert "synthetic statement" not in str(error.value)
    assert connection.begin_nested.return_value.__exit__.call_args.args[0] is not None


@pytest.mark.parametrize(("label", "constraint", "expected_code", "wrong_code"), [
    ("companies.fk_company_documents_company", "fk_company_documents_company", "23001", "23503"),
    ("fk_company_documents_predecessor", "fk_company_documents_predecessor", "23503", "23001"),
])
def test_parent_restrict_and_invalid_child_reference_keep_distinct_states(label, constraint, expected_code, wrong_code):
    case = next(case for case in fixture.rejection_cases() if case.label == label)
    assert case.sqlstate == expected_code
    connection = MagicMock(dialect=postgresql.dialect())
    connection.execute.side_effect = driver_error(IntegrityError, expected_code, constraint)
    harness.verify_rejection(connection, case)
    connection.execute.side_effect = driver_error(IntegrityError, wrong_code, constraint)
    with pytest.raises(SandboxError, match=f"expected SQLSTATE {expected_code}.*actual SQLSTATE {wrong_code}"):
        harness.verify_rejection(connection, case)


@pytest.mark.parametrize(("error", "message"), [
    (None, "accepted a row"),
    (driver_error(IntegrityError, "23505", "unrelated_unique"), "actual SQLSTATE 23505, constraint unrelated_unique"),
    (driver_error(IntegrityError, "23503", "pk_companies"), "SQLSTATE 23505"),
    (driver_error(OperationalError), "unexpected database failure"),
])
def test_unexpected_outcomes_stop_with_redacted_diagnostics(error, message):
    connection = MagicMock(dialect=postgresql.dialect())
    connection.execute.side_effect = error
    with pytest.raises(SandboxError, match=message) as raised:
        harness.verify_rejection(connection, next(fixture.rejection_cases()))
    assert SECRET not in str(raised.value)
    assert connection.begin_nested.return_value.__exit__.call_args.args[0] is not None


@pytest.mark.parametrize("fail", [False, True])
def test_fixture_and_outer_transactions_always_roll_back(sandbox, monkeypatch, fail):
    engine_context = MagicMock()
    engine = engine_context.__enter__.return_value
    connection = engine.connect.return_value.__enter__.return_value
    transaction, confirmation = MagicMock(), MagicMock()
    connection.begin.side_effect = [transaction, confirmation]
    monkeypatch.setattr(harness, "database_engine", lambda _: engine_context)
    admit = MagicMock()
    monkeypatch.setattr(harness, "_admit", admit)
    exercise = MagicMock(return_value=(18, 42))
    if fail:
        case = next(case for case in fixture.rejection_cases() if case.label == "referenced company delete")
        connection.dialect = postgresql.dialect()
        connection.execute.side_effect = driver_error(IntegrityError, "23001", "unexpected_fk")
        exercise.side_effect = lambda connection: harness.verify_rejection(connection, case)
    monkeypatch.setattr(harness, "exercise_fixtures", exercise)
    if fail:
        with pytest.raises(SandboxError, match="referenced company delete:.*constraint unexpected_fk"):
            harness.verify_integrity(sandbox, allow_fixture_writes=True)
        assert admit.call_count == 2
        confirmation.rollback.assert_not_called()
    else:
        assert harness.verify_integrity(sandbox, allow_fixture_writes=True) == (18, 42)
        assert admit.call_count == 3
        confirmation.rollback.assert_called_once()
    connection.begin_nested.return_value.rollback.assert_called_once()
    transaction.rollback.assert_called_once()
    transaction.commit.assert_not_called()
    engine_context.__exit__.assert_called_once()
