"""Offline checks for company and association persistence. PostgreSQL is mocked."""

from contextlib import contextmanager, nullcontext
from dataclasses import replace
from datetime import datetime, timezone
from io import BytesIO
import os
from pathlib import Path
import subprocess
import sys
from types import SimpleNamespace
from unittest.mock import MagicMock, Mock

import pytest
from sqlalchemy.dialects import postgresql
from sqlalchemy.exc import IntegrityError, OperationalError

from src.database import company_documents as links
from src.database import verify_company_documents as harness
from src.database.document_registration import PersistedDocument
from src.database.models import Company, CompanyDocument, Document
from src.storage.base import ManagedDocument, UnsupportedStorageError
from src.storage.identity import ContentMismatchError, SourceMissingError, compute_identity, storage_key
from src.storage.local import LocalDocumentStorage

NOW = datetime(2026, 1, 1, tzinfo=timezone.utc)
INTENT = {"relationship": "issuer", "display_name": "Synthetic report"}
SECRET = "synthetic credential @:/%?#"


def _ref(document_id=7):
    identity = compute_identity(BytesIO(f"%PDF synthetic fixture {document_id}".encode()))
    return PersistedDocument(document_id, ManagedDocument("local", storage_key(identity.sha256_hex), identity))


def _document(ref):
    return Document(id=ref.id, storage_backend=ref.managed.backend, storage_key=ref.managed.key,
                    content_sha256=ref.managed.identity.digest, byte_length=ref.managed.identity.byte_length)


def _link(company_id=3, document_id=7, **overrides):
    return CompanyDocument(**({"company_id": company_id, "document_id": document_id, **INTENT, "linked_at": NOW}
                              | overrides))


def _db_error(kind, state=None, constraint=None):
    original = RuntimeError(SECRET)
    original.sqlstate = state
    original.diag = SimpleNamespace(constraint_name=constraint)
    return kind(SECRET, {"secret": SECRET}, original)


def _compiled(statement):
    return statement.compile(dialect=postgresql.dialect())


@pytest.fixture
def session():
    result = MagicMock()
    result.in_transaction.return_value = True
    connection = result.connection.return_value
    connection.dialect.name = "postgresql"
    connection.get_isolation_level.return_value = "READ COMMITTED"
    connection.connection.driver_connection.autocommit = False
    return result


@pytest.fixture
def service(session):
    factory, read, storage = MagicMock(), MagicMock(), MagicMock()
    factory.side_effect = [read, session]
    for current in (read, session):
        current.__enter__.return_value = current
        current.get.return_value = _document(_ref())
    session.execute.return_value.scalar_one_or_none.return_value = _link()
    return factory, read, session, storage


def test_explicit_company_creation_keeps_identical_names_separate(session):
    company_rows = [Company(id=company_id, legal_name="Same name", created_at=NOW) for company_id in (3, 4)]
    session.execute.side_effect = [Mock(**{"scalar_one.return_value": row}) for row in company_rows]
    repo = links.CompanyRepository(session)
    first, second = repo.create("Same name"), repo.create("Same name")
    assert first.id != second.id
    assert first.legal_name == second.legal_name
    for call in session.execute.call_args_list:
        compiled = _compiled(call.args[0])
        assert str(compiled).startswith("INSERT INTO companies (legal_name)")
        assert compiled.params == {"legal_name": "Same name"}
    session.get.return_value = company_rows[1]
    assert repo.get_by_id(second.id) == second
    session.get.assert_called_once_with(Company, second.id)
    session.scalars.return_value = company_rows
    assert repo.find_by_legal_name("Same name") == [first, second]
    compiled = _compiled(session.scalars.call_args.args[0])
    assert compiled.params == {"legal_name_1": "Same name"}
    assert "ORDER BY companies.id" in str(compiled)
    session.get.return_value = None
    assert repo.get_by_id(99) is None
    session.commit.assert_not_called()


@pytest.mark.parametrize("label", [" \t", "NUL\x00suffix", "\ud800", None])
def test_invalid_text_stops_before_database(label, session):
    with pytest.raises(ValueError, match="Legal name"):
        links.CompanyRepository(session).create(label)
    with pytest.raises(ValueError, match="Display name"):
        links.CompanyDocumentRepository(session).associate_verified(3, _ref(), relationship="issuer", display_name=label)
    session.connection.assert_not_called()


@pytest.mark.parametrize(("company_id", "document_id"), [(0, 7), (3, -1), (True, 7), (3, 1 << 63), ("3", 7)])
def test_invalid_identifiers_stop_before_opening_a_session(company_id, document_id):
    factory, storage = Mock(), Mock()
    with pytest.raises(ValueError, match="bigint"):
        links.associate_document(company_id, document_id, storage=storage, session_factory=factory, **INTENT)
    factory.assert_not_called()
    storage.open_verified.assert_not_called()


@pytest.mark.parametrize("role", ["issuer", "related"])
def test_repository_inserts_only_the_link_with_composite_conflict_target(session, role):
    session.get.return_value = _document(_ref())
    session.execute.return_value.scalar_one_or_none.return_value = _link(relationship=role)
    result = links.CompanyDocumentRepository(session).associate_verified(
        3, _ref(), relationship=role, display_name=INTENT["display_name"],
    )
    assert result.disposition == "created"
    assert result.association.relationship == role
    assert result.association.supersedes_document_id is None
    assert result.association.linked_at == NOW
    compiled = _compiled(session.execute.call_args.args[0])
    assert str(compiled).startswith("INSERT INTO company_documents ")
    assert "ON CONFLICT (company_id, document_id) DO NOTHING RETURNING" in str(compiled)
    assert compiled.params == {"company_id": 3, "document_id": 7, **INTENT, "relationship": role,
                               "supersedes_document_id": None}
    session.get.assert_called_once_with(Document, 7)
    session.execute.assert_called_once()
    session.commit.assert_not_called()


def test_invalid_role_stops_before_database(service):
    factory, _, _, storage = service
    with pytest.raises(ValueError, match="issuer or related"):
        links.associate_document(3, 7, relationship="verified_issuer", display_name="Report",
                                 storage=storage, session_factory=factory)
    factory.assert_not_called()


@pytest.mark.parametrize("difference", [None, "role", "name", "predecessor", "missing"])
def test_conflict_selects_existing_row_and_compares_immutable_intent(session, difference):
    session.get.return_value = _document(_ref())
    existing = {
        None: _link(),
        "role": _link(relationship="related"),
        "name": _link(display_name="Different"),
        "predecessor": _link(supersedes_document_id=6),
        "missing": None,
    }[difference]
    session.execute.side_effect = [Mock(**{"scalar_one_or_none.return_value": row}) for row in (None, existing)]
    repo = links.CompanyDocumentRepository(session)
    if difference is None:
        assert repo.associate_verified(3, _ref(), **INTENT).disposition == "reused"
    else:
        with pytest.raises(links.AssociationConflict):
            repo.associate_verified(3, _ref(), **INTENT)
    assert session.execute.call_count == 2
    lookup = _compiled(session.execute.call_args.args[0])
    assert str(lookup).startswith("SELECT company_documents.")
    assert lookup.params == {"company_id_1": 3, "document_id_1": 7}


def test_association_lookup_and_many_to_many_queries(session):
    repo = links.CompanyDocumentRepository(session)
    session.get.return_value = _link()
    assert repo.get(3, 7).display_name == INTENT["display_name"]
    session.get.assert_called_once_with(CompanyDocument, (3, 7))
    session.scalars.side_effect = [[_link(), _link(document_id=8)], [_link(), _link(company_id=4)]]
    assert [row.document_id for row in repo.list_for_company(3)] == [7, 8]
    assert [row.company_id for row in repo.list_for_document(7)] == [3, 4]
    for call, key, value, order in zip(session.scalars.call_args_list, ("company_id", "document_id"), (3, 7),
                                        ("document_id", "company_id"), strict=True):
        compiled = _compiled(call.args[0])
        assert compiled.params == {f"{key}_1": value}
        assert f"ORDER BY company_documents.{order}" in str(compiled)


def test_one_company_can_link_separate_registered_documents(session):
    session.get.side_effect = [_document(_ref(7)), _document(_ref(8))]
    session.execute.side_effect = [Mock(**{"scalar_one_or_none.return_value": _link(document_id=id_)})
                                   for id_ in (7, 8)]
    repo = links.CompanyDocumentRepository(session)
    assert [repo.associate_verified(3, _ref(id_), **INTENT).association.document_id for id_ in (7, 8)] == [7, 8]
    statements = [_compiled(call.args[0]) for call in session.execute.call_args_list]
    assert all(str(statement).startswith("INSERT INTO company_documents ") for statement in statements)
    assert all(statement.params["company_id"] == 3 for statement in statements)


@pytest.mark.parametrize(("constraint", "failure"), [
    ("fk_company_documents_company", links.CompanyNotFound),
    ("fk_company_documents_document", links.DocumentNotFound),
    ("fk_company_documents_predecessor", links.AssociationDatabaseError),
])
def test_exact_fk_translation_and_transaction_exit(service, constraint, failure):
    factory, _, session, storage = service
    session.execute.side_effect = _db_error(IntegrityError, "23503", constraint)
    with pytest.raises(failure) as error:
        links.associate_document(3, 7, storage=storage, session_factory=factory, **INTENT)
    assert SECRET not in str(error.value)
    transaction_error = session.begin.return_value.__exit__.call_args.args[0]
    assert transaction_error in (failure, IntegrityError)
    storage.open_verified.return_value.__exit__.assert_called_once()


def test_missing_document_stops_before_storage_or_write(service):
    factory, read, session, storage = service
    read.get.return_value = None
    with pytest.raises(links.DocumentNotFound):
        links.associate_document(3, 7, storage=storage, session_factory=factory, **INTENT)
    storage.open_verified.assert_not_called()
    session.begin.assert_not_called()


@pytest.mark.parametrize("error", [
    SourceMissingError(SECRET), ContentMismatchError(digest_mismatch=True, length_mismatch=False),
    UnsupportedStorageError(SECRET),
])
def test_missing_corrupt_or_unsupported_evidence_stops_before_write(service, error):
    factory, read, session, storage = service
    storage.open_verified.return_value.__enter__.side_effect = error
    with pytest.raises(links.AssociationEvidenceError) as failure:
        links.associate_document(3, 7, storage=storage, session_factory=factory, **INTENT)
    assert SECRET not in str(failure.value)
    read.__exit__.assert_called_once()
    session.begin.assert_not_called()


def test_changed_metadata_cannot_consume_the_previously_verified_reference(service):
    factory, _, session, storage = service
    document = _ref()
    session.get.return_value = _document(replace(document, managed=replace(document.managed, backend="s3")))
    with pytest.raises(links.AssociationEvidenceError, match="differs"):
        links.associate_document(3, 7, storage=storage, session_factory=factory, **INTENT)
    session.execute.assert_not_called()
    assert session.begin.return_value.__exit__.call_args.args[0] is links.AssociationEvidenceError


@pytest.mark.parametrize("issue", ["no transaction", "autocommit", "repeatable read"])
def test_repository_requires_explicit_read_committed_transaction(session, issue):
    if issue == "no transaction":
        session.in_transaction.return_value = False
    elif issue == "autocommit":
        session.connection.return_value.connection.driver_connection.autocommit = True
    else:
        session.connection.return_value.get_isolation_level.return_value = "REPEATABLE READ"
    with pytest.raises(links.AssociationDatabaseError):
        links.CompanyDocumentRepository(session).associate_verified(3, _ref(), **INTENT)
    session.execute.assert_not_called()


def test_guard_spans_commit_and_uncertain_commit_is_safe_to_retry(service):
    factory, read, session, storage = service
    tx = session.begin.return_value
    guarded = False

    @contextmanager
    def open_verified(reference):
        nonlocal guarded
        assert reference == _ref().managed
        read.__exit__.assert_called_once()
        assert not session.begin.called or session.begin.call_count == 1
        guarded = True
        try:
            yield BytesIO()
        finally:
            guarded = False

    def fail_commit(*exc):
        assert exc[0] is None and guarded
        raise _db_error(OperationalError)

    storage.open_verified.side_effect = open_verified
    tx.__exit__.side_effect = fail_commit
    with pytest.raises(links.AssociationCommitUncertain) as error:
        links.associate_document(3, 7, storage=storage, session_factory=factory, **INTENT)
    assert error.value.association.document_id == 7
    assert SECRET not in str(error.value)
    assert not guarded

    factory.side_effect = [read, session]
    read.reset_mock()
    tx.__exit__.side_effect = lambda *_: None
    session.execute.side_effect = [Mock(**{"scalar_one_or_none.return_value": row}) for row in (None, _link())]
    result = links.associate_document(3, 7, storage=storage, session_factory=factory, **INTENT)
    assert result.disposition == "reused" and result.association == error.value.association
    storage.publish.assert_not_called()
    storage.stage.assert_not_called()


def test_many_company_links_leave_one_real_managed_file(service, tmp_path):
    factory, read, session, _ = service
    try:
        storage = LocalDocumentStorage(tmp_path)
    except UnsupportedStorageError as error:
        pytest.skip(str(error))
    data, managed = harness._synthetic_fixture()
    with storage.stage(BytesIO(data)) as staged:
        assert storage.publish(staged).document == managed
    document = PersistedDocument(7, managed)
    read.get.return_value = session.get.return_value = _document(document)
    file_info = (tmp_path / managed.key).stat()
    factory.side_effect = [read, session, read, session]
    for company_id in (3, 4):
        session.execute.return_value.scalar_one_or_none.return_value = _link(company_id)
        result = links.associate_document(company_id, 7, storage=storage, session_factory=factory, **INTENT)
        assert result.association.company_id == company_id
    assert os.path.samestat(file_info, (tmp_path / managed.key).stat())
    assert list(tmp_path.rglob("*.pdf")) == [tmp_path / managed.key]
    assert storage.verify(managed) == managed.identity


def test_live_harness_requires_explicit_authorization(monkeypatch):
    configure = Mock()
    monkeypatch.setattr(harness, "load_migration_sandbox", configure)
    with pytest.raises(SystemExit, match="2"):
        harness.main([])
    configure.assert_not_called()


@pytest.mark.parametrize("fixture_failure", [False, True])
def test_live_harness_rolls_back_fixtures_before_confirmation(monkeypatch, tmp_path, fixture_failure):
    engine, connection, sandbox, storage = MagicMock(), MagicMock(), Mock(), Mock()
    engine.connect.return_value.__enter__.return_value = connection
    fixtures, confirmation = Mock(), Mock()
    connection.begin.side_effect = [fixtures, confirmation]
    monkeypatch.setattr(harness, "database_engine", lambda _: nullcontext(engine))
    admit = Mock()
    verify_file = Mock(side_effect=lambda *_: fixtures.rollback.assert_called_once())
    monkeypatch.setattr(harness, "_admit", admit)
    monkeypatch.setattr(harness, "_verify_single_file", verify_file)
    failure = harness.VerificationError("Synthetic exercise failed.") if fixture_failure else None
    monkeypatch.setattr(harness, "_exercise", Mock(side_effect=failure))
    if fixture_failure:
        with pytest.raises(harness.VerificationError, match="exercise failed"):
            harness._verify(sandbox, tmp_path, storage)
        verify_file.assert_not_called()
        confirmation.rollback.assert_not_called()
        admit.assert_called_once()
    else:
        harness._verify(sandbox, tmp_path, storage)
        assert admit.call_count == 2
        verify_file.assert_called_once()
        confirmation.rollback.assert_called_once()
    fixtures.rollback.assert_called_once()
    fixtures.commit.assert_not_called()


def test_import_does_not_connect_or_create_storage(tmp_path):
    root = tmp_path / "must-not-exist"
    env = {**os.environ, "DUEDILLY_DOCUMENT_STORAGE_ROOT": str(root)}
    result = subprocess.run(
        [sys.executable, "-c", """
from unittest.mock import patch
with patch('sqlalchemy.create_engine', side_effect=AssertionError('Unexpected database setup')):
    import src.database.company_documents
    import src.database.verify_company_documents
"""],
        cwd=Path(__file__).resolve().parents[1], env=env, capture_output=True, text=True, timeout=20,
    )
    assert result.returncode == 0, result.stderr
    assert not root.exists()
