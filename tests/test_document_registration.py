"""Offline registration tests. Database statements and commits are test doubles."""

import os
import subprocess
import sys
import traceback
from contextlib import contextmanager
from dataclasses import replace
from io import BytesIO
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import MagicMock

import pymupdf
import pytest
from sqlalchemy.dialects import postgresql
from sqlalchemy.exc import IntegrityError, OperationalError

from src.database import document_registration as registration
from src.database.connection import DatabaseConnectionError
from src.database.models import Document
from src.storage.base import ManagedDocument, PublicationResult, StagedDocument, UnsupportedStorageError
from src.storage.identity import (
    ContentIdentity, ContentMismatchError, SourceMissingError, SourceReadError, compute_file_identity, storage_key,
)
from src.storage.local import LocalDocumentStorage


SECRET = "synthetic@:/%?#"


@pytest.fixture
def source_pdf(tmp_path):
    path = tmp_path / "synthetic.pdf"
    with pymupdf.open() as pdf:
        pdf.new_page().insert_text((72, 72), "Synthetic source")
        pdf.save(path)
    return path


@pytest.fixture
def managed(source_pdf):
    identity = compute_file_identity(source_pdf)
    return ManagedDocument("local", storage_key(identity.sha256_hex), identity)


@pytest.fixture
def database():
    factory = MagicMock()
    session = factory.return_value
    session.__enter__.return_value = session
    session.connection.return_value.get_isolation_level.return_value = "READ COMMITTED"
    session.in_transaction.return_value = True
    session.execute.return_value.scalar_one_or_none.return_value = 7
    return factory, session


@pytest.fixture
def storage(source_pdf, managed):
    adapter = MagicMock()
    adapter.stage.return_value.__enter__.return_value = StagedDocument(managed.identity)
    adapter.publish.return_value = PublicationResult(managed, "published")
    adapter.resolve.return_value.__enter__.return_value = source_pdf
    return adapter


def stored_row(managed):
    return Document(
        id=7, content_sha256=managed.identity.digest, byte_length=managed.identity.byte_length,
        storage_backend=managed.backend, storage_key=managed.key,
    )


def test_repository_uses_only_immutable_document_fields_and_scoped_conflict_target(database, managed):
    _, session = database
    registered = registration.DocumentRepository(session).register_verified(managed)
    assert registered == registration.DocumentRegistration(registration.PersistedDocument(7, managed), "created")
    compiled = session.execute.call_args.args[0].compile(dialect=postgresql.dialect())
    assert str(compiled).startswith("INSERT INTO documents ")
    assert "ON CONFLICT (content_sha256) DO NOTHING RETURNING documents.id" in str(compiled)
    assert compiled.params == {
        "content_sha256": managed.identity.digest, "byte_length": managed.identity.byte_length,
        "storage_backend": "local", "storage_key": managed.key,
    }
    assert len(compiled.params["content_sha256"]) == 32
    session.commit.assert_not_called()


def test_repository_finds_detached_metadata_by_id_and_raw_digest(database, managed):
    _, session = database
    session.execute.return_value.scalar_one_or_none.return_value = stored_row(managed)
    session.get.return_value = stored_row(managed)
    repository = registration.DocumentRepository(session)
    expected = registration.PersistedDocument(7, managed)
    assert repository.get_by_id(7) == repository.get_by_sha256(managed.identity.digest) == expected
    session.get.assert_called_once_with(Document, 7)
    lookup = session.execute.call_args.args[0].compile(dialect=postgresql.dialect())
    assert lookup.params == {"content_sha256_1": managed.identity.digest}
    session.execute.return_value.scalar_one_or_none.return_value = None
    session.get.return_value = None
    assert repository.get_by_sha256(managed.identity.digest) is None and repository.get_by_id(8) is None


def test_registration_requires_explicit_read_committed_transaction(database, managed):
    _, session = database
    repository = registration.DocumentRepository(session)
    session.in_transaction.return_value = False
    with pytest.raises(registration.DocumentRegistrationDatabaseError, match="explicit"):
        repository.register_verified(managed)
    session.in_transaction.return_value = True
    session.connection.return_value.get_isolation_level.return_value = "REPEATABLE READ"
    with pytest.raises(registration.DocumentRegistrationDatabaseError, match="READ COMMITTED"):
        repository.register_verified(managed)
    session.connection.return_value.get_isolation_level.return_value = "READ COMMITTED"
    session.connection.return_value.connection.driver_connection.autocommit = True
    with pytest.raises(registration.DocumentRegistrationDatabaseError, match="autocommit disabled"):
        repository.register_verified(managed)
    session.execute.assert_not_called()


@pytest.mark.parametrize("change", [None, "byte_length", "storage_backend", "storage_key", "missing"])
def test_conflict_checks_winning_row_with_a_separate_select(database, managed, change):
    _, session = database
    row = stored_row(managed)
    if change == "byte_length":
        row.byte_length += 1
    elif change == "storage_backend":
        row.storage_backend = "s3"
    elif change == "storage_key":
        row.storage_key = "incompatible"
    first, lookup = MagicMock(), MagicMock()
    first.scalar_one_or_none.return_value = None
    lookup.scalar_one_or_none.return_value = None if change == "missing" else row
    session.execute.side_effect = [first, lookup]
    repository = registration.DocumentRepository(session)
    if change is None:
        assert repository.register_verified(managed).disposition == "reused"
    else:
        with pytest.raises(registration.DocumentMetadataConflict, match="stored document"):
            repository.register_verified(managed)
    assert session.execute.call_args_list[0].args[0].is_insert
    assert session.execute.call_args_list[1].args[0].is_select


@pytest.mark.parametrize("failure", [SourceReadError, SourceMissingError, ContentMismatchError])
def test_storage_failures_before_metadata_do_not_open_database(storage, database, failure):
    factory, _ = database
    if failure is SourceReadError:
        storage.stage.return_value.__enter__.side_effect = failure("synthetic read failure")
    elif failure is SourceMissingError:
        storage.resolve.return_value.__enter__.side_effect = failure("synthetic missing document")
    else:
        storage.publish.side_effect = failure(digest_mismatch=True, length_mismatch=False)
    with pytest.raises(failure):
        registration.register_document(BytesIO(b"synthetic"), storage=storage, session_factory=factory)
    factory.assert_not_called()


def test_invalid_pdf_and_loader_mismatch_stop_before_database(storage, database, source_pdf):
    factory, _ = database
    other = source_pdf.with_name("different.pdf")
    other.write_bytes(b"not a PDF")
    storage.resolve.return_value.__enter__.return_value = other
    with pytest.raises(registration.DocumentValidationError, match="PDF loading"):
        registration.register_document(BytesIO(b"synthetic"), storage=storage, session_factory=factory)
    with pymupdf.open() as pdf:
        pdf.new_page().insert_text((72, 72), "Different synthetic source")
        pdf.save(other)
    with pytest.raises(registration.DocumentValidationError, match="digest differs"):
        registration.register_document(BytesIO(b"synthetic"), storage=storage, session_factory=factory)
    factory.assert_not_called()


def driver_error(error_type, *, state=None, constraint=None):
    original = RuntimeError(SECRET)
    original.sqlstate = state
    original.diag = SimpleNamespace(constraint_name=constraint)
    return error_type(f"synthetic statement {SECRET}", {"sensitive": SECRET}, original)


@pytest.mark.parametrize(("failure", "expected"), [
    ("insert", registration.DocumentRegistrationDatabaseError),
    ("connection", registration.DocumentRegistrationDatabaseError),
    ("locator", registration.DocumentMetadataConflict),
    ("commit", registration.DocumentCommitUncertainError),
])
def test_database_failures_are_sanitized_and_use_transaction_boundary(storage, database, failure, expected):
    factory, session = database
    transaction_context = session.begin.return_value
    if failure == "insert":
        session.execute.side_effect = driver_error(OperationalError)
    elif failure == "connection":
        session.connection.side_effect = DatabaseConnectionError(SECRET)
    elif failure == "locator":
        session.execute.side_effect = driver_error(
            IntegrityError, state="23505", constraint="uq_documents_storage_backend_storage_key",
        )
    else:
        transaction_context.__exit__.side_effect = driver_error(OperationalError)

    with pytest.raises(expected) as error:
        registration.register_document(BytesIO(b"synthetic"), storage=storage, session_factory=factory)
    assert SECRET not in "".join(traceback.format_exception(error.value))
    if failure == "commit":
        assert transaction_context.__exit__.call_args.args[0] is None
        assert error.value.managed == storage.publish.return_value.document
    else:
        assert transaction_context.__exit__.call_args.args[0] is not None
    session.__exit__.assert_called_once()
    storage.resolve.return_value.__exit__.assert_called_once()


@pytest.mark.parametrize("first_failure", ["insert", "commit"])
def test_real_ntfs_guard_spans_mock_commit_and_retry_keeps_verified_file(database, source_pdf, tmp_path, first_failure):
    root = tmp_path / "managed"
    root.mkdir()
    try:
        storage = LocalDocumentStorage(root)
    except UnsupportedStorageError as error:
        pytest.skip(f"Windows NTFS platform test: {error}")
    factory, session = database
    identity = compute_file_identity(source_pdf)
    published = root / storage_key(identity.sha256_hex)
    original = source_pdf.read_bytes()

    def assert_guard():
        with pytest.raises(OSError):
            with published.open("r+b"):
                pytest.fail("The published file was writable during commit.")

    def uncertain_commit(*args):
        assert args[0] is None
        assert_guard()
        raise driver_error(OperationalError)

    if first_failure == "commit":
        session.begin.return_value.__exit__.side_effect = uncertain_commit
        expected = registration.DocumentCommitUncertainError
    else:
        session.execute.side_effect = driver_error(OperationalError)
        expected = registration.DocumentRegistrationDatabaseError
    with pytest.raises(expected):
        registration.register_document(BytesIO(original), storage=storage, session_factory=factory)
    assert published.read_bytes() == original
    assert not list((root / ".staging").iterdir())

    if first_failure == "commit":
        # Model a commit that reached PostgreSQL despite the lost acknowledgment.
        conflict, lookup = MagicMock(), MagicMock()
        conflict.scalar_one_or_none.return_value = None
        lookup.scalar_one_or_none.return_value = stored_row(
            ManagedDocument("local", storage_key(identity.sha256_hex), identity)
        )
        session.execute.side_effect = [conflict, lookup]
    else:
        session.execute.side_effect = None
    session.begin.return_value.__exit__.side_effect = lambda *args: assert_guard()
    result = registration.register_document(BytesIO(original), storage=storage, session_factory=factory)
    assert result.disposition == ("reused" if first_failure == "commit" else "created")
    assert result.document.id == 7
    assert published.read_bytes() == original
    assert len(list(root.rglob("*.pdf"))) == 1
    storage.verify(result.document.managed)


def test_import_does_not_open_connections_or_create_storage(tmp_path):
    variables = {name: os.environ[name] for name in os.environ if not name.startswith("DUEDILLY_")}
    variables["DUEDILLY_DOCUMENT_STORAGE_ROOT"] = str(tmp_path / "uncreated")
    script = """
from unittest.mock import patch

with (
    patch('psycopg.connect', side_effect=AssertionError('unexpected connection')),
    patch('pathlib.Path.mkdir', side_effect=AssertionError('unexpected directory creation')),
    patch('dotenv.dotenv_values', side_effect=AssertionError('unexpected settings load')),
):
    import src.database.document_registration
"""
    subprocess.run([sys.executable, "-c", script], check=True, env=variables, cwd=Path(__file__).resolve().parents[1])
    assert not (tmp_path / "uncreated").exists()
