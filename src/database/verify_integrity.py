"""Exercise PostgreSQL integrity constraints on an already migrated sandbox."""

import argparse
import re
import sys

from sqlalchemy import and_, select, text
from sqlalchemy.engine import Connection
from sqlalchemy.exc import DBAPIError, IntegrityError, SQLAlchemyError

from src.database.config import DatabaseConfigurationError
from src.database.connection import DatabaseConnectionError, database_engine
from src.database.integrity_fixtures import AMOUNT, TABLES, Rejection, fixture_rows, rejection_cases
from src.database.migration_catalog import verify_stage
from src.database.migration_sandbox import MigrationSandbox, SandboxError, load_migration_sandbox


def assert_application_tables_empty(connection: Connection) -> None:
    for table in TABLES.values():
        if connection.execute(select(table.select().exists())).scalar_one():
            raise SandboxError(f"{table.name} contains records. Integrity verification requires empty application tables.")


def _admit(connection: Connection, sandbox: MigrationSandbox) -> None:
    connection.exec_driver_sql("SET LOCAL search_path TO pg_catalog")
    sandbox.verify(connection)
    if not connection.execute(text("SELECT pg_try_advisory_xact_lock(743001)")).scalar_one():
        raise SandboxError("Another verification owns the sandbox lock.")
    connection.exec_driver_sql("SET LOCAL search_path TO public, pg_catalog")
    verify_stage(connection, "003")
    assert_application_tables_empty(connection)


def _diagnostic_field(value: object, pattern: str) -> str:
    if value is None:
        return "(not reported)"
    if isinstance(value, str) and re.fullmatch(pattern, value):
        return value
    return "(redacted)"


def _postgres_diagnostic(error: DBAPIError) -> str:
    # Read structured fields only. Driver text can contain statements and values.
    diagnostic = getattr(error.orig, "diag", None)
    sqlstate = _diagnostic_field(getattr(error.orig, "sqlstate", None), r"[0-9A-Z]{5}")
    constraint = _diagnostic_field(getattr(diagnostic, "constraint_name", None), r"[a-z_][a-z0-9_]{0,62}")
    column = _diagnostic_field(getattr(diagnostic, "column_name", None), r"[a-z_][a-z0-9_]{0,62}")
    return f"actual SQLSTATE {sqlstate}, constraint {constraint}, column {column}"


def verify_rejection(connection: Connection, case: Rejection) -> None:
    names = (case.constraint,) if isinstance(case.constraint, str) else (case.constraint or ())
    if names:
        preparer = connection.dialect.identifier_preparer
        expected_count = len(names)
        # RESTRICT failures are reported under the referencing table's FK,
        # even when the statement updates or deletes the referenced table.
        names = tuple(
            preparer.format_constraint(constraint).strip('"')
            for table in TABLES.values()
            for constraint in table.constraints if constraint.name in names
        )
        if len(names) != expected_count:
            raise SandboxError(f"{case.label}: the expected constraint is absent from ORM metadata.")
    try:
        with connection.begin_nested():
            connection.execute(case.statement)
            raise SandboxError(f"{case.label}: PostgreSQL accepted a row that should fail.")
    except IntegrityError as error:
        diagnostic = getattr(error.orig, "diag", None)
        if (
            getattr(error.orig, "sqlstate", None) != case.sqlstate
            or (names and getattr(diagnostic, "constraint_name", None) not in names)
            or (case.column and getattr(diagnostic, "column_name", None) != case.column)
        ):
            expected = f"SQLSTATE {case.sqlstate}"
            if names:
                expected += f", constraint {' or '.join(names)}"
            if case.column:
                expected += f", column {case.column}"
            raise SandboxError(f"{case.label}: expected {expected}; {_postgres_diagnostic(error)}.") from None
    except DBAPIError as error:
        raise SandboxError(
            f"{case.label}: unexpected database failure; {_postgres_diagnostic(error)}."
        ) from None
    except SQLAlchemyError:
        raise SandboxError(f"{case.label}: unexpected database failure during the rejection check.") from None


def exercise_fixtures(connection: Connection) -> tuple[int, int]:
    accepted = 0
    for name, row in fixture_rows():
        table = TABLES[name]
        connection.execute(table.insert().values(**row))
        key = and_(*(column == row[column.name] for column in table.primary_key.columns))
        actual = connection.execute(select(table).where(key)).mappings().one()
        if any(actual[field] != value for field, value in row.items()):
            raise SandboxError(f"{name}: a valid synthetic fixture did not round-trip.")
        accepted += 1
    financial = TABLES["financial_records"]
    amount, scale, review = connection.execute(
        select(financial.c.normalized_amount, financial.c.reported_scale, financial.c.review_status)
        .where(financial.c.id == 1)
    ).one()
    if amount.as_tuple() != AMOUNT.as_tuple() or scale != 30 or review != "needs_review":
        raise SandboxError("Exact Decimal, reported scale or default review status did not round-trip.")
    extraction = TABLES["financial_extraction_runs"]
    if not connection.execute(select(extraction.c.financial_snapshot.is_(None)).where(extraction.c.id == 3)).scalar_one():
        raise SandboxError("The absent extraction snapshot did not remain SQL NULL.")

    rejected = 0
    for case in rejection_cases():
        verify_rejection(connection, case)
        rejected += 1
    if connection.execute(select(financial.c.id).where(financial.c.id == 1)).scalar_one() != 1:
        raise SandboxError("The fixture transaction was not usable after the rejected writes.")
    return accepted, rejected


def verify_integrity(sandbox: MigrationSandbox, *, allow_fixture_writes: bool = False) -> tuple[int, int]:
    if allow_fixture_writes is not True:
        raise SandboxError("Pass --allow-live-fixture-writes after reviewing the migrated sandbox.")

    with database_engine(sandbox.settings()) as engine, engine.connect() as connection:
        fixture_transaction = connection.begin()
        try:
            _admit(connection, sandbox)
            fixtures = connection.begin_nested()
            try:
                result = exercise_fixtures(connection)
            finally:
                fixtures.rollback()
                # Check on the same connection while still holding the lock.
                _admit(connection, sandbox)
        finally:
            fixture_transaction.rollback()
        # Check again after the actual transaction rollback. This transaction
        # performs only reads and temporary catalog comparisons.
        confirmation = connection.begin()
        try:
            _admit(connection, sandbox)
        finally:
            confirmation.rollback()
    return result


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--allow-live-fixture-writes", action="store_true")
    args = parser.parse_args()
    if not args.allow_live_fixture_writes:
        parser.error("pass --allow-live-fixture-writes after reviewing the migrated sandbox")
    try:
        accepted, rejected = verify_integrity(load_migration_sandbox(), allow_fixture_writes=True)
    except (SandboxError, DatabaseConfigurationError, DatabaseConnectionError) as error:
        print(f"Integrity verification failed: {error}", file=sys.stderr)
        return 1
    except SQLAlchemyError:
        print("Integrity verification failed during sandbox inspection, fixture insertion or cleanup.", file=sys.stderr)
        return 1
    print(
        f"Verified {accepted} valid fixtures and {rejected} expected PostgreSQL rejections. "
        "Fixtures rolled back. Revision 003 is unchanged and all 18 application tables are empty."
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
