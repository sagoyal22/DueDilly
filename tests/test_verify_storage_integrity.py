"""Offline checks for the synthetic end-to-end inventory harness."""

from io import BytesIO
from types import SimpleNamespace
from unittest.mock import Mock

import pytest

from src.database import verify_storage_integrity as harness
from src.storage.base import UnsupportedStorageError
from src.storage.identity import ContentMismatchError, compute_identity
from src.storage.local import LocalDocumentStorage
from src.storage.recovery import AuditIssue, IntegrityFinding, IntegrityOutcome, StorageAudit


def test_requires_authorization_and_rejects_occupied_sandbox(monkeypatch, capsys):
    load = Mock(return_value=SimpleNamespace(port=55434, run_id="92f6b472b07d4ca1b9ea279075a10e14"))
    storage = Mock()
    monkeypatch.setattr(harness, "load_migration_sandbox", load)
    monkeypatch.setattr(harness, "_fixture_storage", storage)
    with pytest.raises(SystemExit, match="2"):
        harness.main([])
    load.assert_not_called()
    assert harness.main(["--allow-rollback-fixture-writes"]) == 1
    assert "existing migration/integrity sandbox" in capsys.readouterr().err
    storage.assert_not_called()


def test_inventory_requires_completion_and_exact_finding_multiplicity(monkeypatch):
    unexpected = IntegrityFinding(IntegrityOutcome.UNEXPECTED_PATH, "root")
    staging = IntegrityFinding(IntegrityOutcome.STAGING_ARTIFACT, ".staging")
    audit = Mock(side_effect=[
        StorageAudit((unexpected, staging, staging), ()),
        StorageAudit((unexpected, unexpected, staging), (AuditIssue.DATABASE_READ_FAILED,)),
        StorageAudit((unexpected, unexpected, staging), ()),
    ])
    monkeypatch.setattr(harness, "audit_storage", audit)
    expected = (unexpected, unexpected, staging)
    with pytest.raises(harness.VerificationError, match="unexpected"):
        harness._check_inventory(Mock(), Mock(), expected)
    with pytest.raises(harness.VerificationError, match="incomplete"):
        harness._check_inventory(Mock(), Mock(), expected)
    harness._check_inventory(Mock(), Mock(), expected)


def test_artifact_manifest_accounts_for_empty_missing_shard_and_preserves_corruption(tmp_path):
    try:
        storage = LocalDocumentStorage(tmp_path)
    except UnsupportedStorageError as error:
        pytest.skip(str(error))
    originals = {}
    for label, target in (("Missing", harness._HELD_MISSING), ("Corrupt", harness._HELD_CORRUPT)):
        data, managed = harness._synthetic_fixture(label)
        with storage.stage(BytesIO(data)) as staged:
            storage.publish(staged)
        harness._hold_original(tmp_path, storage, managed, target)
        originals[managed.key] = managed.identity
        originals[target] = managed.identity
    missing, corrupt = [key for key in originals if "/" in key]
    originals.pop(missing)
    harness._write_fixture(tmp_path, harness._STAGED, harness._STAGING_BYTES)
    originals[harness._STAGED] = compute_identity(BytesIO(harness._STAGING_BYTES))
    with pytest.raises(FileExistsError):
        harness._write_fixture(tmp_path, harness._HELD_MISSING, b"replacement")
    harness._write_fixture(tmp_path, corrupt, harness._CORRUPT_BYTES)
    with pytest.raises(ContentMismatchError):
        harness._verify_artifacts(tmp_path, storage, originals, absent=(missing,))
    originals[corrupt] = compute_identity(BytesIO(harness._CORRUPT_BYTES))
    harness._verify_artifacts(tmp_path, storage, originals, absent=(missing,))
    assert (tmp_path / corrupt).read_bytes() == harness._CORRUPT_BYTES
