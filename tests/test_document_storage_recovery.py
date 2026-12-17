"""Real NTFS fixture inspection with offline database doubles."""

from dataclasses import replace
from io import BytesIO
import os
import subprocess
from unittest.mock import MagicMock

import pymupdf
import pytest
from sqlalchemy.dialects import postgresql
from sqlalchemy.exc import OperationalError

from src.database.document_registration import PersistedDocument
from src.storage import recovery
from src.storage.base import ManagedDocument, UnsupportedStorageError
from src.storage.identity import SourceInaccessibleError, SourceMissingError, compute_identity, storage_key
from src.storage.local import LocalDocumentStorage
from src.storage.recovery import AuditIssue, IntegrityOutcome as Outcome, audit_storage, inspect_document


@pytest.fixture
def storage(tmp_path):
    try:
        return LocalDocumentStorage(tmp_path)
    except UnsupportedStorageError as error:
        pytest.skip(str(error))


def _reference(label):
    with pymupdf.open() as pdf:
        pdf.new_page().insert_text((72, 72), label)
        data = pdf.tobytes()
    identity = compute_identity(BytesIO(data))
    return data, ManagedDocument("local", storage_key(identity.sha256_hex), identity)


def _publish(storage, label):
    data, managed = _reference(label)
    with storage.stage(BytesIO(data)) as staged:
        assert storage.publish(staged).document == managed
    return data, managed


def _row(document_id, managed):
    return document_id, managed.identity.digest, managed.identity.byte_length, managed.backend, managed.key


def _factory(*rows):
    factory = MagicMock()
    session = factory.return_value.__enter__.return_value
    session.execute.return_value.all.return_value = list(rows)
    return factory, session


@pytest.mark.parametrize(("change", "expected"), [
    ("none", Outcome.HEALTHY),
    ("missing", Outcome.MISSING),
    ("digest", Outcome.DIGEST_MISMATCH),
    ("length", Outcome.LENGTH_MISMATCH),
    ("both", Outcome.DIGEST_AND_LENGTH_MISMATCH),
    ("invalid key", Outcome.INVALID_METADATA),
    ("wrong canonical key", Outcome.INVALID_METADATA),
    ("unsupported", Outcome.UNSUPPORTED_BACKEND),
])
def test_inspection_classifies_managed_evidence(storage, tmp_path, change, expected):
    data, managed = _publish(storage, "Original")
    path = tmp_path / managed.key
    if change == "missing":
        path.unlink()
    elif change == "digest":
        path.write_bytes(b"_" + data[1:])
    elif change == "length":
        managed = replace(managed, identity=replace(managed.identity, byte_length=len(data) + 1))
    elif change == "both":
        path.write_bytes(b"bad")
    elif change == "invalid key":
        managed = replace(managed, key="../private@credential.pdf")
    elif change == "wrong canonical key":
        managed = replace(managed, key=_reference("Other")[1].key)
    elif change == "unsupported":
        managed = replace(managed, backend="s3")
    before = path.read_bytes() if path.exists() else None
    result = inspect_document(PersistedDocument(7, managed), storage=storage)
    assert result.outcome == expected and result.document_id == 7
    assert "private@credential" not in repr(result)
    assert (path.read_bytes() if path.exists() else None) == before


def test_inventory_reconciles_multiple_identities_without_changes(storage, tmp_path):
    _, healthy = _publish(storage, "Registered")
    _, orphan = _publish(storage, "Unregistered")
    _, missing = _reference("Missing")
    _, inconsistent = _publish(storage, "Mismatched metadata")
    stage = tmp_path / ".staging" / "private-token.part"
    stage.write_bytes(b"pending")
    (tmp_path / "unexpected-private-name.pdf").write_bytes(b"unexpected")
    factory, session = _factory(
        _row(1, healthy), _row(2, missing), (3, inconsistent.identity.digest, 0, "local", "unsafe-token"),
    )
    before = {path.relative_to(tmp_path): path.read_bytes() for path in tmp_path.rglob("*") if path.is_file()}
    audit = audit_storage(storage=storage, session_factory=factory)
    assert audit.complete
    assert audit.counts == {
        Outcome.HEALTHY: 1, Outcome.MISSING: 1, Outcome.INVALID_METADATA: 1, Outcome.POTENTIAL_ORPHAN: 1,
        Outcome.STAGING_ARTIFACT: 1, Outcome.UNEXPECTED_PATH: 1,
    }
    candidates = [finding for finding in audit.findings if finding.outcome == Outcome.POTENTIAL_ORPHAN]
    assert candidates[0].key == orphan.key and candidates[0].recovery == "reconcile_in_fresh_session"
    assert "private-token" not in repr(audit) and "unsafe-token" not in repr(audit)
    assert before == {path.relative_to(tmp_path): path.read_bytes() for path in tmp_path.rglob("*") if path.is_file()}
    compiled = session.execute.call_args.args[0].compile(dialect=postgresql.dialect())
    assert str(compiled).startswith("SELECT documents.id")
    assert "ORDER BY documents.id" in str(compiled) and 10_001 in compiled.params.values()
    session.execute.assert_called_once()
    session.add.assert_not_called()
    session.delete.assert_not_called()
    session.commit.assert_not_called()


def test_empty_inventory_is_complete(storage):
    assert audit_storage(storage=storage, session_factory=_factory()[0]) == recovery.StorageAudit((), ())


def test_database_failure_suppresses_orphan_status(storage):
    _publish(storage, "Candidate")
    factory, session = _factory()
    session.execute.return_value.all.side_effect = OperationalError("private connection", {}, ValueError("secret"))
    audit = audit_storage(storage=storage, session_factory=factory)
    assert not audit.complete and audit.issues == (AuditIssue.DATABASE_READ_FAILED,)
    assert not audit.findings and "secret" not in repr(audit)


def test_access_failure_distinct_from_corruption_and_suppresses_orphan_status(storage, monkeypatch):
    _, managed = _publish(storage, "Unreadable")
    _publish(storage, "Candidate")

    def unavailable(_):
        raise SourceInaccessibleError("private credential")

    monkeypatch.setattr(storage, "verify", unavailable)
    factory, _ = _factory(_row(1, managed))
    audit = audit_storage(storage=storage, session_factory=factory)
    assert not audit.complete and audit.issues == (AuditIssue.DOCUMENT_ACCESS_FAILED,)
    assert audit.counts == {Outcome.ACCESS_FAILURE: 1}
    assert "private credential" not in repr(audit)


def test_unavailable_root_is_not_classified_as_missing_pdf(storage, monkeypatch):
    _, managed = _reference("Registered")

    def unavailable(_):
        raise SourceMissingError("Root inaccessible.")

    monkeypatch.setattr(storage, "_directory", unavailable)
    assert inspect_document(PersistedDocument(1, managed), storage=storage).outcome == Outcome.ACCESS_FAILURE


def test_incomplete_filesystem_scan_suppresses_unverified_conclusions(storage, tmp_path, monkeypatch):
    _, managed = _publish(storage, "Registered")
    scan = os.scandir

    def deny_branch(path):
        if path == tmp_path / "sha256":
            raise PermissionError("private path")
        return scan(path)

    monkeypatch.setattr(recovery.os, "scandir", deny_branch)
    audit = audit_storage(storage=storage, session_factory=_factory(_row(1, managed))[0])
    assert not audit.complete and audit.issues == (AuditIssue.FILESYSTEM_TRAVERSAL_FAILED,)
    assert audit.counts == {Outcome.ACCESS_FAILURE: 1} and "private path" not in repr(audit)


def test_unsafe_hardlink_is_preserved_and_checked_without_following(storage, tmp_path):
    _, managed = _publish(storage, "Registered")
    path = tmp_path / managed.key
    alias = tmp_path / "alias"
    os.link(path, alias)
    finding = inspect_document(PersistedDocument(1, managed), storage=storage)
    assert finding.outcome == Outcome.UNSAFE_OBJECT
    audit = audit_storage(storage=storage, session_factory=_factory(_row(1, managed))[0])
    assert not audit.complete and audit.counts == {Outcome.UNSAFE_OBJECT: 2}
    assert os.path.samefile(path, alias)


def test_inventory_does_not_enter_a_junction(storage, tmp_path):
    outside_scope = tmp_path / "outside-scope"
    outside_scope.mkdir()
    (outside_scope / "untrusted.pdf").write_bytes(b"preserved")
    junction = tmp_path / "sha256"
    result = subprocess.run(
        ["cmd.exe", "/d", "/c", "mklink", "/J", str(junction), str(outside_scope)],
        capture_output=True, timeout=10,
    )
    if result.returncode:
        pytest.skip("Windows junction creation is unavailable.")
    try:
        audit = audit_storage(storage=storage, session_factory=_factory()[0])
        assert not audit.complete and audit.counts == {Outcome.UNSAFE_OBJECT: 1, Outcome.UNEXPECTED_PATH: 1}
        assert (outside_scope / "untrusted.pdf").read_bytes() == b"preserved"
    finally:
        junction.rmdir()


@pytest.mark.parametrize(("option", "issue"), [
    ("max_documents", AuditIssue.DOCUMENT_LIMIT), ("max_entries", AuditIssue.ENTRY_LIMIT),
])
def test_bounded_audit_has_explicit_incomplete_status(storage, option, issue):
    _, first = _publish(storage, "First")
    _, second = _publish(storage, "Second")
    audit = audit_storage(storage=storage, session_factory=_factory(_row(1, first), _row(2, second))[0],
                          **{option: 1})
    assert not audit.complete and issue in audit.issues
    assert Outcome.POTENTIAL_ORPHAN not in audit.counts and Outcome.HEALTHY not in audit.counts
