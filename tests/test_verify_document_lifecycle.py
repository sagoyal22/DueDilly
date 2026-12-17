"""Offline coverage of the lifecycle command and its fail-closed checks."""

from contextlib import nullcontext
from dataclasses import replace
from datetime import datetime, timezone
from types import SimpleNamespace
from unittest.mock import MagicMock, Mock

import pytest

from src.database import verify_document_lifecycle as harness
from src.database import verify_document_registration as registration_harness
from src.database.company_documents import AssociationConflict, AssociationResult, CompanyDocumentRef, CompanyNotFound
from src.database.document_lifecycle import UploadAssociationError, UploadResult
from src.database.document_registration import DocumentRegistration, PersistedDocument
from src.database.migration_sandbox import SandboxError
from src.storage.base import StorageRootError


FLAG = "--allow-rollback-fixture-writes"
SECRET = "synthetic password @:/%?#"


@pytest.mark.parametrize("args", [[], ["--allow-rollback"], [f"{FLAG}={SECRET}"]])
def test_missing_or_invalid_authorization_does_not_load_settings(monkeypatch, capsys, args):
    load = Mock()
    monkeypatch.setattr(harness, "load_migration_sandbox", load)
    with pytest.raises(SystemExit, match="2"):
        harness.main(args)
    load.assert_not_called()
    assert SECRET not in capsys.readouterr().err


def _target(port=55433):
    return SimpleNamespace(run_id="651294fc74254526ba2d491ec7212690", port=port)


def test_rejects_other_sandbox_before_storage_or_connection(monkeypatch, capsys):
    monkeypatch.setattr(harness, "load_migration_sandbox", lambda: _target(55434))
    storage, verify = Mock(), Mock()
    monkeypatch.setattr(harness, "_fixture_storage", storage)
    monkeypatch.setattr(harness, "_verify", verify)
    assert harness.main([FLAG]) == 1
    assert "existing migration/integrity sandbox" in capsys.readouterr().err
    storage.assert_not_called()
    verify.assert_not_called()


def test_invalid_root_uses_safe_diagnostic_and_stops_before_connection(monkeypatch, capsys, tmp_path):
    monkeypatch.setattr(harness, "load_migration_sandbox", _target)
    monkeypatch.setenv("DUEDILLY_DOCUMENT_STORAGE_ROOT", str(tmp_path))
    monkeypatch.setattr(registration_harness, "LocalDocumentStorage", Mock(side_effect=StorageRootError(SECRET)))
    verify = Mock()
    monkeypatch.setattr(harness, "_verify", verify)
    assert harness.main([FLAG]) == 1
    diagnostic = capsys.readouterr().err
    assert "local NTFS" in diagnostic and SECRET not in diagnostic
    verify.assert_not_called()


@pytest.mark.parametrize("outcome", ["initial admission", "fixtures", "final admission", "success"])
def test_admission_and_outer_rollback_order(monkeypatch, tmp_path, outcome):
    engine, connection, sandbox, storage = MagicMock(), MagicMock(), Mock(), Mock()
    engine.connect.return_value.__enter__.return_value = connection
    fixtures, confirmation = Mock(), Mock()
    connection.begin.side_effect = [fixtures, confirmation]
    monkeypatch.setattr(harness, "database_engine", lambda _: nullcontext(engine))
    admit = Mock()
    exercise, files = Mock(), Mock()
    monkeypatch.setattr(harness, "_admit", admit)
    monkeypatch.setattr(harness, "_exercise", exercise)
    monkeypatch.setattr(harness, "_verify_files", files)

    def check_admission(*_):
        if admit.call_count == 1:
            if outcome == "initial admission":
                raise SandboxError("Sandbox marker mismatch.")
        else:
            fixtures.rollback.assert_called_once()
            if outcome == "final admission":
                raise SandboxError("Application tables are not empty.")

    admit.side_effect = check_admission
    if outcome == "fixtures":
        exercise.side_effect = harness.VerificationError("Fixture failed.")
    if outcome == "success":
        harness._verify(sandbox, tmp_path, storage)
        files.assert_called_once_with(tmp_path, storage, exercise.return_value)
    else:
        with pytest.raises((SandboxError, harness.VerificationError)):
            harness._verify(sandbox, tmp_path, storage)
        files.assert_not_called()
    fixtures.rollback.assert_called_once()
    fixtures.commit.assert_not_called()
    if outcome in ("final admission", "success"):
        confirmation.rollback.assert_called_once()
        assert admit.call_count == 2
    else:
        confirmation.rollback.assert_not_called()
    if outcome == "initial admission":
        exercise.assert_not_called()


@pytest.fixture
def upload_result():
    _, managed = harness._synthetic_fixture()
    document = PersistedDocument(7, managed)
    link = CompanyDocumentRef(3, 7, "issuer", harness._DISPLAY_NAME, None, datetime.now(timezone.utc))
    return UploadResult(DocumentRegistration(document, "created"), AssociationResult(link, "created"))


@pytest.mark.parametrize("component", ["registration", "association"])
def test_dispositions_are_checked_independently(upload_result, component):
    changed = replace(upload_result, **{component: replace(getattr(upload_result, component), disposition="reused")})
    managed = upload_result.registration.document.managed
    harness._check_upload(upload_result, managed, 3, "created", "created")
    with pytest.raises(harness.VerificationError, match="disposition"):
        harness._check_upload(changed, managed, 3, "created", "created")


@pytest.mark.parametrize("cause", [None, CompanyNotFound(SECRET), AssociationConflict(SECRET)])
def test_conflict_requires_the_typed_association_cause(upload_result, cause):
    upload = Mock(side_effect=None if cause is None else UploadAssociationError(upload_result.registration, 3, cause))
    if isinstance(cause, AssociationConflict):
        harness._expect_upload_conflict(upload, label="role", relationship="related")
    else:
        with pytest.raises(harness.VerificationError) as error:
            harness._expect_upload_conflict(upload, label="role", relationship="related")
        assert SECRET not in str(error.value)
    upload.assert_called_once_with(relationship="related")


@pytest.mark.parametrize("change", [None, "company", "cause", "disposition", "managed"])
def test_partial_completion_requires_exact_recovery_context(upload_result, change):
    registration = upload_result.registration
    managed = registration.document.managed
    company_id, cause = harness._MISSING_COMPANY, CompanyNotFound(SECRET)
    if change == "company":
        company_id = 3
    elif change == "cause":
        cause = AssociationConflict(SECRET)
    elif change == "disposition":
        registration = replace(registration, disposition="reused")
    elif change == "managed":
        managed = replace(managed, key="wrong")
    error = UploadAssociationError(registration, company_id, cause)
    if change is None:
        assert harness._check_partial_error(error, managed) == registration.document
    else:
        with pytest.raises(harness.VerificationError) as failure:
            harness._check_partial_error(error, managed)
        assert SECRET not in str(failure.value)


def test_final_tree_checks_every_canonical_file_and_rejects_extras(tmp_path):
    documents = []
    (tmp_path / ".staging").mkdir()
    for label in ("original", "changed", "partial"):
        data, managed = harness._synthetic_fixture(label)
        path = tmp_path / managed.key
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(data)
        documents.append(managed)
    storage = Mock()
    harness._verify_files(tmp_path, storage, tuple(documents))
    assert [call.args[0] for call in storage.verify.call_args_list] == documents
    (tmp_path / "extra.pdf").touch()
    with pytest.raises(harness.VerificationError, match="canonical PDFs"):
        harness._verify_files(tmp_path, storage, tuple(documents))


def test_unexpected_infrastructure_failure_is_redacted(monkeypatch, capsys, tmp_path):
    monkeypatch.setattr(harness, "load_migration_sandbox", _target)
    monkeypatch.setattr(harness, "_fixture_storage", lambda: (tmp_path, Mock()))
    monkeypatch.setattr(harness, "_verify", Mock(side_effect=RuntimeError(SECRET)))
    assert harness.main([FLAG]) == 1
    diagnostic = capsys.readouterr().err
    assert "stopped during sandbox" in diagnostic and SECRET not in diagnostic
