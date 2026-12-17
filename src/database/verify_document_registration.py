"""Run explicitly authorized synthetic document checks on a disposable sandbox."""

import argparse
from concurrent.futures import Future, ThreadPoolExecutor, wait
from dataclasses import dataclass, field
from io import BytesIO
import os
from pathlib import Path
import stat
import sys
from threading import Event
from time import monotonic, sleep

import pymupdf
from sqlalchemy import event, insert, select, text
from sqlalchemy.engine import Connection, Engine
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import sessionmaker

from src.database.connection import database_engine, open_session, transaction
from src.database.document_registration import (
    DocumentMetadataConflict, DocumentRegistration, DocumentRepository, register_document,
)
from src.database.migration_sandbox import MigrationSandbox, SandboxError, load_migration_sandbox
from src.database.models import Document
from src.database.verify_integrity import _admit, _postgres_diagnostic
from src.storage.base import ManagedDocument, StorageError
from src.storage.identity import ContentMismatchError, compute_identity, storage_key
from src.storage.local import LocalDocumentStorage

_INTEGRITY_SANDBOX_ID = "651294fc74254526ba2d491ec7212690"
_INTEGRITY_SANDBOX_PORT = 55433
_CONTENTION_SECONDS = 15
_FINISH_SECONDS = 30


class VerificationError(RuntimeError):
    """A failed verification check with a credential-safe message."""


class VerificationInfrastructureError(RuntimeError):
    """An infrastructure error with a credential-safe message."""


class _AuthorizationParser(argparse.ArgumentParser):
    def error(self, _message: str) -> None:
        # argparse's default error may echo arbitrary command-line values.
        self.print_usage(sys.stderr)
        self.exit(2, "Specify exactly one verification authorization flag. Use --help for details.\n")


def _require(condition: bool, message: str) -> None:
    if not condition:
        raise VerificationError(message)


def _fixture_storage() -> tuple[Path, LocalDocumentStorage]:
    configured = os.environ.get("DUEDILLY_DOCUMENT_STORAGE_ROOT")
    _require(bool(configured), "Set DUEDILLY_DOCUMENT_STORAGE_ROOT explicitly for this verification.")
    root = Path(configured)
    try:
        storage = LocalDocumentStorage(root)
        _require_empty_root(root)
    except (StorageError, OSError):
        raise VerificationError("Use an existing private absolute directory on local NTFS.") from None
    return root, storage


def _require_empty_root(root: Path) -> None:
    _require(next(root.iterdir(), None) is None, "Use a new empty fixture storage root.")


def _synthetic_fixture(label: str = "Synthetic document registration verification") -> tuple[bytes, ManagedDocument]:
    with pymupdf.open() as pdf:
        pdf.new_page().insert_text((72, 72), label)
        data = pdf.tobytes()
    identity = compute_identity(BytesIO(data))
    return data, ManagedDocument("local", storage_key(identity.sha256_hex), identity)


def _document_insert(managed: ManagedDocument, *, extra_bytes: int = 0, key: str | None = None):
    return insert(Document).values(
        content_sha256=managed.identity.digest,
        byte_length=managed.identity.byte_length + extra_bytes,
        storage_backend=managed.backend,
        storage_key=managed.key if key is None else key,
    )


def _verify_unique_digest(factory, managed: ManagedDocument) -> None:
    # Use a different locator so only the digest unique constraint applies.
    try:
        with factory.begin() as session:
            session.execute(_document_insert(managed, key="synthetic-unique-probe"))
    except IntegrityError as error:
        diagnostic = getattr(error.orig, "diag", None)
        _require(
            getattr(error.orig, "sqlstate", None) == "23505"
            and getattr(diagnostic, "constraint_name", None) == "uq_documents_content_sha256",
            "Duplicate digest expected SQLSTATE 23505 and uq_documents_content_sha256. "
            + _postgres_diagnostic(error),
        )
    else:
        raise VerificationError("Duplicate digest unexpectedly bypassed its unique constraint.")


def _verify_published(storage: LocalDocumentStorage, managed: ManagedDocument) -> None:
    try:
        storage.verify(managed)
    except (ContentMismatchError, FileNotFoundError):
        raise VerificationError("The canonical synthetic PDF is missing or differs from its identity.") from None


def _verify_lookups(factory, result: DocumentRegistration) -> None:
    expected = result.document
    with open_session(factory) as session:
        repository = DocumentRepository(session)
        _require(repository.get_by_sha256(expected.managed.identity.digest) == expected, "Digest lookup differs.")
        _require(repository.get_by_id(expected.id) == expected, "Internal ID lookup differs.")


def _exercise_rollback(connection, sandbox, storage, data, managed) -> None:
    def register() -> DocumentRegistration:
        return register_document(BytesIO(data), storage=storage, session_factory=factory)

    factory = sessionmaker(bind=connection, join_transaction_mode="create_savepoint")
    conflict = connection.begin_nested()
    try:
        with transaction(factory) as session:
            session.execute(_document_insert(managed, extra_bytes=1))
        try:
            register()
        except DocumentMetadataConflict:
            pass
        else:
            raise VerificationError("Conflicting document metadata was unexpectedly accepted.")
        with storage.resolve(managed) as path:
            published = path.stat()
    finally:
        conflict.rollback()

    _admit(connection, sandbox)
    first, repeated = register(), register()
    _require(first.disposition == "created" and repeated.disposition == "reused",
             "Expected created and then reused registrations.")
    _require(first.document == repeated.document, "Repeated registration returned different metadata or ID.")
    _require(first.document.managed == managed, "Registered metadata differs from the verified fixture.")
    _verify_lookups(factory, first)
    _verify_unique_digest(factory, managed)
    with storage.resolve(managed) as path:
        _require(os.path.samestat(published, path.stat()), "Successful registration did not retain the published file.")


def _verify_rollback(sandbox: MigrationSandbox, root: Path, storage: LocalDocumentStorage) -> None:
    data, managed = _synthetic_fixture()
    with database_engine(sandbox.settings()) as engine, engine.connect() as connection:
        outer = connection.begin()
        try:
            _admit(connection, sandbox)
            _require_empty_root(root)
            _exercise_rollback(connection, sandbox, storage, data, managed)
        finally:
            outer.rollback()
        confirmation = connection.begin()
        try:
            _admit(connection, sandbox)
            _verify_published(storage, managed)
        finally:
            confirmation.rollback()


@dataclass
class _InsertGate:
    inserted: Event = field(default_factory=Event)
    competing: Event = field(default_factory=Event)
    release: Event = field(default_factory=Event)
    confirmed: bool = False
    first_pid: int | None = None
    second_pid: int | None = None


def _is_document_insert(clause) -> bool:
    return bool(getattr(clause, "is_insert", False) and clause.table.name == "documents")


def _register_worker(
    engine: Engine, sandbox: MigrationSandbox, root: Path, data: bytes, gate: _InsertGate, *, first: bool,
) -> DocumentRegistration:
    label = "First" if first else "Second"
    try:
        with engine.connect() as connection:
            with connection.begin():
                connection.exec_driver_sql("SET LOCAL search_path TO pg_catalog")
                sandbox.verify(connection, require_exclusive=False)
                pid = connection.exec_driver_sql("SELECT pg_catalog.pg_backend_pid()").scalar_one()
                # Session settings survive the identity transaction and bound the service's own transaction.
                connection.exec_driver_sql("SET search_path TO public, pg_catalog")
                connection.exec_driver_sql("SET statement_timeout TO '25s'")
                connection.exec_driver_sql("SET lock_timeout TO '25s'")
                connection.exec_driver_sql("SET idle_in_transaction_session_timeout TO '25s'")

            if first:
                gate.first_pid = pid

                @event.listens_for(connection, "after_execute")
                def hold_insert(_conn, clause, _multiparams, _params, _options, _result):
                    if _is_document_insert(clause):
                        gate.inserted.set()
                        _require(gate.release.wait(_CONTENTION_SECONDS) and gate.confirmed,
                                 "First worker did not receive verified contention before commit.")
            else:
                gate.second_pid = pid

                @event.listens_for(connection, "before_execute")
                def enter_insert(_conn, clause, _multiparams, _params, _options):
                    if _is_document_insert(clause):
                        _require(gate.inserted.wait(_CONTENTION_SECONDS) and not gate.release.is_set(),
                                 "Second worker could not reach the competing insert.")
                        gate.competing.set()

            # Use a per-worker adapter and fresh session, with no enclosing transaction.
            return register_document(BytesIO(data), storage=LocalDocumentStorage(root),
                                     session_factory=sessionmaker(bind=connection))
    except (VerificationError, SandboxError) as error:
        raise VerificationError(f"{label} worker: {error}") from None
    except Exception:
        raise VerificationInfrastructureError(f"{label} worker encountered an infrastructure error.") from None


def _raise_worker_failures(workers: tuple[Future, ...]) -> None:
    for worker in workers:
        if worker.done():
            worker.result()


def _verify_contention(connection: Connection, gate: _InsertGate, workers: tuple[Future, ...]) -> None:
    deadline = monotonic() + _CONTENTION_SECONDS
    while monotonic() < deadline:
        _raise_worker_failures(workers)
        if gate.competing.is_set() and connection.execute(text("""
            SELECT :first_pid = ANY(pg_catalog.pg_blocking_pids(:second_pid))
        """), {"first_pid": gate.first_pid, "second_pid": gate.second_pid}).scalar_one():
            gate.confirmed = True
            return
        sleep(0.05)
    raise VerificationError("PostgreSQL did not show the second document insert waiting for the first.")


def _run_workers(engine, coordinator, sandbox, root, data) -> tuple[DocumentRegistration, DocumentRegistration]:
    gate = _InsertGate()
    with ThreadPoolExecutor(max_workers=2) as pool:
        try:
            workers = (
                pool.submit(_register_worker, engine, sandbox, root, data, gate, first=True),
                pool.submit(_register_worker, engine, sandbox, root, data, gate, first=False),
            )
            _verify_contention(coordinator, gate, workers)
        finally:
            # A failed observation releases the first worker into rollback, with no permission to commit.
            gate.release.set()
            gate.inserted.set()
        _, pending = wait(workers, timeout=_FINISH_SECONDS)
        _raise_worker_failures(workers)
        _require(not pending, "Concurrent registration workers exceeded their completion deadline.")
        return workers[0].result(), workers[1].result()


def _verify_single_file(root: Path, storage: LocalDocumentStorage, managed: ManagedDocument) -> None:
    _verify_published(storage, managed)
    # The adapter verifies all canonical ancestors. Check the staging directory before inspecting it.
    first, *rest = Path(managed.key).parts
    _require({entry.name for entry in root.iterdir()} == {first, ".staging"}, "Unexpected fixture storage entries.")
    staging = root / ".staging"
    info = staging.lstat()
    _require(stat.S_ISDIR(info.st_mode) and not (
        getattr(info, "st_file_attributes", 0) & stat.FILE_ATTRIBUTE_REPARSE_POINT
    ) and not any(staging.iterdir()), "Unexpected staging contents or directory type.")
    directory = root / first
    for name in rest:
        _require({entry.name for entry in directory.iterdir()} == {name}, "Expected exactly one canonical PDF.")
        directory /= name


def _verify_concurrency(sandbox: MigrationSandbox, root: Path, storage: LocalDocumentStorage) -> None:
    data, managed = _synthetic_fixture()
    with database_engine(sandbox.settings()) as engine, engine.connect() as coordinator:
        coordinator = coordinator.execution_options(isolation_level="READ COMMITTED")
        outer = coordinator.begin()
        try:
            coordinator.exec_driver_sql("SET LOCAL statement_timeout TO '5s'")
            _admit(coordinator, sandbox)
            _require_empty_root(root)
            first, second = _run_workers(engine, coordinator, sandbox, root, data)
            _require(first.disposition == "created" and second.disposition == "reused",
                     "Expected the first worker to create and the second to reuse.")
            _require(first.document == second.document and first.document.managed == managed,
                     "Workers returned different document IDs or unexpected metadata.")
            ids = coordinator.execute(select(Document.id)).scalars().all()
            _require(ids == [first.document.id], "Expected exactly one committed document row with the returned ID.")
            factory = sessionmaker(bind=coordinator, join_transaction_mode="create_savepoint")
            _verify_lookups(factory, first)
            _verify_single_file(root, storage, managed)
        finally:
            outer.rollback()


def _check_target(sandbox: MigrationSandbox, *, committed: bool) -> None:
    same_id = sandbox.run_id == _INTEGRITY_SANDBOX_ID
    same_port = sandbox.port == _INTEGRITY_SANDBOX_PORT
    if committed:
        _require(not same_id and not same_port, "Committed verification requires a separate sandbox ID and port.")
    else:
        _require(same_id and same_port, "Rollback verification requires the existing migration/integrity sandbox.")


def main(argv: list[str] | None = None) -> int:
    parser = _AuthorizationParser(description=__doc__, allow_abbrev=False)
    mode = parser.add_mutually_exclusive_group(required=True)
    mode.add_argument("--allow-rollback-fixture-writes", action="store_true")
    mode.add_argument("--allow-committed-concurrency-fixtures", action="store_true")
    args = parser.parse_args(argv)
    committed = args.allow_committed_concurrency_fixtures
    try:
        sandbox = load_migration_sandbox()
        _check_target(sandbox, committed=committed)
        root, storage = _fixture_storage()
        run = _verify_concurrency if committed else _verify_rollback
        run(sandbox, root, storage)
    except (VerificationError, SandboxError) as error:
        print(f"Document registration verification failed: {error}", file=sys.stderr)
    except VerificationInfrastructureError as error:
        print(f"Document registration verification stopped: {error}", file=sys.stderr)
    except Exception:
        print("Document registration verification stopped due to an infrastructure error.", file=sys.stderr)
    else:
        if committed:
            print("Verified competing PostgreSQL inserts: one created, one reused, one committed row and one "
                  "verified canonical PDF. Committed fixtures retained.")
        else:
            print("Verified registration, reuse, digest uniqueness and fixture rollback. Revision 003 is unchanged, "
                  "all 18 application tables are empty and the synthetic PDF was retained and verified.")
        return 0
    if committed:
        print("Inspect the dedicated sandbox and fixture root. A worker may have committed; no cleanup was attempted.",
              file=sys.stderr)
    return 1


if __name__ == "__main__":
    raise SystemExit(main())
