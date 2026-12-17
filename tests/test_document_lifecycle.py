"""Offline lifecycle tests with real NTFS where available and mocked database sessions."""

from dataclasses import replace
from datetime import datetime, timezone
from io import BytesIO
from types import SimpleNamespace
from unittest.mock import MagicMock, Mock

import pymupdf
import pytest
from sqlalchemy.dialects import postgresql
from sqlalchemy.exc import IntegrityError, OperationalError

from src.database import document_lifecycle as lifecycle
from src.database.company_documents import (
    AssociationCommitUncertain, AssociationConflict, AssociationEvidenceError, CompanyNotFound, associate_document,
)
from src.database.document_registration import (
    DocumentCommitUncertainError, DocumentMetadataConflict, DocumentRegistration, DocumentRegistrationDatabaseError,
    PersistedDocument,
)
from src.database.models import CompanyDocument, Document
from src.storage.base import ManagedDocument, UnsupportedStorageError
from src.storage.identity import ContentMismatchError, SourceMissingError, compute_identity, storage_key
from src.storage.local import LocalDocumentStorage

NOW = datetime(2026, 1, 1, tzinfo=timezone.utc)
INTENT = {"company_id": 3, "relationship": "issuer", "display_name": "Synthetic report"}
SECRET = "synthetic credential @:/%?#"


def _managed():
    identity = compute_identity(BytesIO(b"synthetic document"))
    return ManagedDocument("local", storage_key(identity.sha256_hex), identity)


def _pdf(text):
    with pymupdf.open() as pdf:
        pdf.new_page().insert_text((72, 72), text)
        return pdf.tobytes()


def _link(document_id=7, company_id=3, *, predecessor=None, label="Synthetic report", role="issuer"):
    return CompanyDocument(
        company_id=company_id, document_id=document_id, relationship=role,
        display_name=label, supersedes_document_id=predecessor, linked_at=NOW,
    )


class DatabaseDouble:
    """Model only the existing insert-or-select outcomes. Commits are mocked."""

    def __init__(self):
        self.documents = {}
        self.links = {}
        self.sessions = []

    def session(self):
        session = MagicMock()
        session.__enter__.return_value = session
        session.in_transaction.return_value = True
        connection = session.connection.return_value
        connection.get_isolation_level.return_value = "READ COMMITTED"
        connection.dialect.name = "postgresql"
        connection.connection.driver_connection.autocommit = False
        session.execute.side_effect = self.execute
        session.get.side_effect = self.get
        self.sessions.append(session)
        return session

    def get(self, model, key):
        if model is Document:
            return self.documents.get(key)
        assert model is CompanyDocument
        return self.links.get(key)

    def execute(self, clause):
        compiled = clause.compile(dialect=postgresql.dialect())
        params = compiled.params
        sql = str(compiled)
        if sql.startswith("INSERT INTO documents "):
            row = self.by_digest(params["content_sha256"])
            result = None
            if row is None:
                result = len(self.documents) + 1
                self.documents[result] = Document(id=result, **params)
        elif sql.startswith("INSERT INTO company_documents "):
            key = (params["company_id"], params["document_id"])
            result = None
            if key not in self.links:
                result = self.links[key] = CompanyDocument(**params, linked_at=NOW)
        elif sql.startswith("SELECT documents."):
            result = self.by_digest(params["content_sha256_1"])
        else:
            assert sql.startswith("SELECT company_documents.")
            result = self.links.get((params["company_id_1"], params["document_id_1"]))
        return Mock(**{"scalar_one_or_none.return_value": result})

    def by_digest(self, digest):
        return next((row for row in self.documents.values() if row.content_sha256 == digest), None)


@pytest.fixture
def ntfs(tmp_path):
    try:
        return LocalDocumentStorage(tmp_path)
    except UnsupportedStorageError as error:
        pytest.skip(str(error))


def test_upload_converges_by_content_and_selected_company(ntfs, tmp_path):
    db = DatabaseDouble()
    options = {"storage": ntfs, "session_factory": db.session}
    pdf = _pdf("First synthetic report")
    original = lifecycle.upload_document(BytesIO(pdf), submitted_locator="report.pdf", **INTENT, **options)
    renamed = lifecycle.upload_document(BytesIO(pdf), submitted_locator="renamed.pdf", **INTENT, **options)
    other_company = lifecycle.upload_document(
        BytesIO(pdf), submitted_locator="report.pdf", **(INTENT | {"company_id": 4}), **options,
    )
    changed = lifecycle.upload_document(
        BytesIO(_pdf("Different original")), submitted_locator="report.pdf", **INTENT, **options,
    )

    assert [(entry.registration.disposition, entry.association.disposition)
            for entry in (original, renamed, other_company, changed)] == [
        ("created", "created"), ("reused", "reused"), ("reused", "created"), ("created", "created"),
    ]
    assert original.registration.document == renamed.registration.document == other_company.registration.document
    assert original.association.association == renamed.association.association
    assert renamed.association.association.display_name == "Synthetic report"
    assert changed.registration.document.id != original.registration.document.id
    assert set(db.links) == {(3, 1), (4, 1), (3, 2)}
    assert all(link.supersedes_document_id is None for link in db.links.values())
    assert len(list(tmp_path.rglob("*.pdf"))) == len(db.documents) == 2
    assert lifecycle.reconcile_upload(original.registration.document.managed, **INTENT, **options) == (
        lifecycle.UploadState(original.registration.document, original.association.association)
    )


@pytest.mark.parametrize("change", [{"relationship": "related"}, {"display_name": "Different label"}])
def test_conflicting_reupload_preserves_the_original_link(ntfs, change):
    db = DatabaseDouble()
    pdf = _pdf("Synthetic")
    options = {"storage": ntfs, "session_factory": db.session}
    original = lifecycle.upload_document(BytesIO(pdf), **INTENT, **options)
    with pytest.raises(lifecycle.UploadAssociationError) as error:
        lifecycle.upload_document(BytesIO(pdf), **(INTENT | change), **options)
    assert isinstance(error.value.association_error, AssociationConflict)
    assert error.value.registration.document == original.registration.document
    assert error.value.registration.disposition == "reused"
    assert error.value.company_id == 3
    assert lifecycle.reconcile_upload(original.registration.document.managed, **INTENT, **options).association == (
        original.association.association
    )


def test_missing_original_can_be_restored_by_exact_upload_but_corrupt_file_is_preserved(ntfs, tmp_path):
    db = DatabaseDouble()
    pdf = _pdf("Synthetic original")
    options = {"storage": ntfs, "session_factory": db.session}
    first = lifecycle.upload_document(BytesIO(pdf), **INTENT, **options)
    document = first.registration.document
    canonical = tmp_path / document.managed.key
    canonical.unlink()
    with pytest.raises(AssociationEvidenceError):
        lifecycle.reconcile_upload(document.managed, **INTENT, **options)
    replay = lifecycle.upload_document(BytesIO(pdf), **INTENT, **options)
    assert replay.registration.document == document and replay.association.disposition == "reused"
    canonical.write_bytes(b"Corrupt")
    with pytest.raises(ContentMismatchError):
        lifecycle.upload_document(BytesIO(pdf), **INTENT, **options)
    assert canonical.read_bytes() == b"Corrupt" and len(db.documents) == len(db.links) == 1


@pytest.mark.parametrize("failure", ["missing company", "uncertain association"])
def test_partial_completion_retains_typed_context_for_direct_association_retry(monkeypatch, failure):
    document = PersistedDocument(7, _managed())
    registration = DocumentRegistration(document, "created")
    reference = lifecycle.CompanyDocumentRef(3, 7, "issuer", "Synthetic report", None, NOW)
    cause = CompanyNotFound(SECRET) if failure == "missing company" else AssociationCommitUncertain(reference)
    register = Mock(return_value=registration)
    associate = Mock(side_effect=[cause, lifecycle.AssociationResult(reference, "reused")])
    monkeypatch.setattr(lifecycle, "register_document", register)
    monkeypatch.setattr(lifecycle, "associate_document", associate)
    options = {"storage": Mock(), "session_factory": Mock()}
    with pytest.raises(lifecycle.UploadAssociationError) as error:
        lifecycle.upload_document(BytesIO(b"source"), **INTENT, **options)
    assert error.value.registration == registration and error.value.company_id == 3
    assert error.value.association_error is cause
    assert SECRET not in str(error.value)
    associate.assert_called_once_with(3, 7, relationship="issuer", display_name="Synthetic report", **options)
    associate(error.value.company_id, error.value.registration.document.id,
              relationship="issuer", display_name="Synthetic report", **options)
    register.assert_called_once()


@pytest.mark.parametrize("error_type", [DocumentCommitUncertainError, DocumentRegistrationDatabaseError])
def test_registration_failures_do_not_attempt_association(monkeypatch, error_type):
    managed = _managed()
    failure = (error_type(managed) if error_type is DocumentCommitUncertainError
               else error_type("Metadata unavailable.", managed=managed))
    monkeypatch.setattr(lifecycle, "register_document", Mock(side_effect=failure))
    associate = Mock()
    monkeypatch.setattr(lifecycle, "associate_document", associate)
    with pytest.raises(error_type) as error:
        lifecycle.upload_document(BytesIO(b"source"), **INTENT, storage=Mock(), session_factory=Mock())
    assert error.value.managed == managed
    associate.assert_not_called()


def test_association_retry_after_partial_completion_uses_existing_document(ntfs, tmp_path):
    db = DatabaseDouble()
    execute = db.execute
    original = RuntimeError(SECRET)
    original.sqlstate = "23503"
    original.diag = SimpleNamespace(constraint_name="fk_company_documents_company")

    def fail_insert(clause):
        if str(clause.compile(dialect=postgresql.dialect())).startswith("INSERT INTO company_documents "):
            raise IntegrityError(SECRET, {}, original)
        return execute(clause)

    db.execute = fail_insert
    options = {"storage": ntfs, "session_factory": db.session}
    with pytest.raises(lifecycle.UploadAssociationError) as error:
        lifecycle.upload_document(BytesIO(_pdf("Synthetic")), **INTENT, **options)
    assert isinstance(error.value.association_error, CompanyNotFound)
    document = error.value.registration.document
    assert len(db.documents) == 1 and not db.links
    canonical = tmp_path / document.managed.key
    before = canonical.stat()

    db.execute = execute
    result = associate_document(3, document.id, relationship="issuer", display_name="Synthetic report", **options)
    assert result.disposition == "created" and result.association.document_id == document.id
    assert canonical.stat().st_ino == before.st_ino
    assert len(db.documents) == 1 and len(list(tmp_path.rglob("*.pdf"))) == 1


def test_metadata_failure_after_publication_exposes_verified_recovery_reference(ntfs):
    db = DatabaseDouble()
    execute = db.execute
    db.execute = Mock(side_effect=OperationalError(SECRET, {}, RuntimeError(SECRET)))
    options = {"storage": ntfs, "session_factory": db.session}
    pdf = _pdf("Synthetic")
    with pytest.raises(DocumentRegistrationDatabaseError) as error:
        lifecycle.upload_document(BytesIO(pdf), **INTENT, **options)
    assert SECRET not in str(error.value)
    managed = error.value.managed
    assert managed.identity == compute_identity(BytesIO(pdf))
    assert ntfs.verify(managed) == managed.identity
    assert not db.documents and not db.links

    db.execute = execute
    assert lifecycle.reconcile_upload(managed, **INTENT, **options) == lifecycle.UploadState(None, None)
    assert lifecycle.upload_document(BytesIO(pdf), **INTENT, **options).registration.document.managed == managed


def _document_row(managed):
    return Document(id=7, content_sha256=managed.identity.digest, byte_length=managed.identity.byte_length,
                    storage_backend=managed.backend, storage_key=managed.key)


@pytest.mark.parametrize("stage", ["published", "registered", "linked"])
def test_reconciliation_uses_a_fresh_read_session_and_never_writes(stage):
    managed = _managed()
    db = DatabaseDouble()
    if stage != "published":
        db.documents[7] = _document_row(managed)
    if stage == "linked":
        db.links[3, 7] = _link()
    storage = Mock()
    storage.verify.side_effect = lambda _: db.sessions[-1].__exit__.assert_called_once()
    options = {"storage": storage, "session_factory": db.session}
    result = lifecycle.reconcile_upload(managed, **INTENT, **options)
    assert (result.document is not None) == (stage != "published")
    assert (result.association is not None) == (stage == "linked")
    lifecycle.reconcile_upload(managed, **INTENT, **options)
    assert len(db.sessions) == 2
    for session in db.sessions:
        session.execute.assert_called_once()
        session.commit.assert_not_called()
    storage.verify.assert_called_with(managed)


@pytest.mark.parametrize("difference", ["length", "backend", "key", "id", "absent", "role", "label", "predecessor"])
def test_reconciliation_rejects_exact_metadata_mismatches(difference):
    managed = _managed()
    db = DatabaseDouble()
    if difference != "absent":
        db.documents[7] = _document_row(managed)
    db.links[3, 7] = _link()
    expected = 7
    exception = DocumentMetadataConflict
    if difference == "length":
        db.documents[7].byte_length += 1
    if difference == "backend":
        db.documents[7].storage_backend = "s3"
    if difference == "key":
        managed = replace(managed, key="different")
    if difference == "id":
        expected = 9
    if difference in ("role", "label", "predecessor"):
        exception = AssociationConflict
        db.links[3, 7] = {
            "role": _link(role="related"), "label": _link(label="Other"), "predecessor": _link(predecessor=6),
        }[difference]
    storage = Mock()
    with pytest.raises(exception):
        lifecycle.reconcile_upload(managed, **INTENT, storage=storage, session_factory=db.session, document_id=expected)
    storage.verify.assert_not_called()


def test_reconciliation_sanitizes_missing_file_diagnostics():
    with pytest.raises(AssociationEvidenceError) as error:
        lifecycle.reconcile_upload(_managed(), **INTENT, storage=Mock(**{"verify.side_effect": SourceMissingError(SECRET)}),
                                   session_factory=DatabaseDouble().session)
    assert SECRET not in str(error.value)


@pytest.mark.parametrize(("rows", "start", "expected"), [
    ([_link(6), _link(7, predecessor=6), _link(8, predecessor=6)], 7, (7, 6)),
    ([_link(6), _link(7, predecessor=6), _link(8, predecessor=7)], 8, (8, 7, 6)),
    ([_link(6)], 7, ()),
    ([_link(7, predecessor=6)], 7, "missing"),
    ([_link(7, predecessor=7)], 7, "cycle"),
    ([_link(6, predecessor=7), _link(7, predecessor=6)], 7, "cycle"),
])
def test_read_only_predecessor_inspection(rows, start, expected):
    session = DatabaseDouble().session()
    session.scalars.return_value = rows
    if isinstance(expected, str):
        with pytest.raises(lifecycle.StructuralLineageError, match=expected):
            lifecycle.inspect_predecessors(3, start, session_factory=lambda: session)
    else:
        result = lifecycle.inspect_predecessors(3, start, session_factory=lambda: session)
        assert tuple(link.document_id for link in result) == expected
    query = session.scalars.call_args.args[0].compile(dialect=postgresql.dialect())
    assert query.params == {"company_id_1": 3}
    session.execute.assert_not_called()
    session.commit.assert_not_called()
