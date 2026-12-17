"""Offline regression coverage for the two live registration commands."""

from concurrent.futures import Future
from contextlib import nullcontext
from types import SimpleNamespace
from unittest.mock import MagicMock, Mock

import pytest
from pydantic import SecretStr
from sqlalchemy import select
from sqlalchemy.exc import IntegrityError

from src.database import verify_document_registration as harness
from src.database.document_registration import DocumentRegistration, PersistedDocument
from src.database.migration_sandbox import MigrationSandbox, SandboxError
from src.database.models import Document
from src.storage.base import StorageRootError

ROLLBACK = "--allow-rollback-fixture-writes"
CONCURRENT = "--allow-committed-concurrency-fixtures"
SECRET = "sensitive synthetic diagnostic @:/?#"


def sandbox(run_id=harness._INTEGRITY_SANDBOX_ID, port=harness._INTEGRITY_SANDBOX_PORT):
    return MigrationSandbox(run_id, port, SecretStr(SECRET))


@pytest.mark.parametrize("flags", [[], [ROLLBACK, CONCURRENT], ["--allow-rollback"], [f"{ROLLBACK}={SECRET}"]])
def test_authorization_precedes_configuration(flags, monkeypatch, capsys):
    configure = Mock()
    monkeypatch.setattr(harness, "load_migration_sandbox", configure)
    with pytest.raises(SystemExit, match="2"):
        harness.main(flags)
    configure.assert_not_called()
    assert SECRET not in capsys.readouterr().err


@pytest.mark.parametrize(("flag", "target"), [
    (ROLLBACK, sandbox("b" * 32, 55434)),
    (CONCURRENT, sandbox(port=55434)),
    (CONCURRENT, sandbox("b" * 32)),
])
def test_modes_reject_wrong_targets_before_storage_or_connection(flag, target, monkeypatch, capsys):
    monkeypatch.setattr(harness, "load_migration_sandbox", lambda: target)
    storage, engine = Mock(), Mock()
    monkeypatch.setattr(harness, "_fixture_storage", storage)
    monkeypatch.setattr(harness, "database_engine", engine)
    assert harness.main([flag]) == 1
    assert "sandbox" in capsys.readouterr().err
    storage.assert_not_called()
    engine.assert_not_called()


def test_storage_root_must_be_explicit_empty_and_supported(monkeypatch, tmp_path):
    monkeypatch.delenv("DUEDILLY_DOCUMENT_STORAGE_ROOT", raising=False)
    adapter = Mock()
    monkeypatch.setattr(harness, "LocalDocumentStorage", adapter)
    with pytest.raises(harness.VerificationError, match="explicitly"):
        harness._fixture_storage()
    adapter.assert_not_called()

    monkeypatch.setenv("DUEDILLY_DOCUMENT_STORAGE_ROOT", str(tmp_path))
    assert harness._fixture_storage() == (tmp_path, adapter.return_value)
    (tmp_path / "existing.pdf").touch()
    with pytest.raises(harness.VerificationError, match="empty"):
        harness._fixture_storage()

    adapter.side_effect = StorageRootError(SECRET)
    with pytest.raises(harness.VerificationError, match="local NTFS") as error:
        harness._fixture_storage()
    assert SECRET not in str(error.value)


@pytest.mark.parametrize("phase", ["admission", "fixtures", "confirmation", "success"])
def test_rollback_outer_transaction_and_final_check(phase, monkeypatch, tmp_path):
    engine, connection = MagicMock(), MagicMock()
    engine.connect.return_value.__enter__.return_value = connection
    outer, confirmation = Mock(), Mock()
    connection.begin.side_effect = (outer, confirmation)
    monkeypatch.setattr(harness, "database_engine", lambda _: nullcontext(engine))
    admit, exercise, storage = Mock(), Mock(), Mock()
    monkeypatch.setattr(harness, "_admit", admit)
    monkeypatch.setattr(harness, "_exercise_rollback", exercise)
    failure = SandboxError("Fixture verification failed.")
    if phase == "admission":
        admit.side_effect = failure
    elif phase == "fixtures":
        exercise.side_effect = failure
    elif phase == "confirmation":
        admit.side_effect = [None, failure]

    if phase == "success":
        harness._verify_rollback(sandbox(), tmp_path, storage)
        storage.verify.assert_called_once()
    else:
        with pytest.raises(SandboxError):
            harness._verify_rollback(sandbox(), tmp_path, storage)
        storage.verify.assert_not_called()
    outer.rollback.assert_called_once()
    outer.commit.assert_not_called()
    if phase in {"confirmation", "success"}:
        confirmation.rollback.assert_called_once()
        assert admit.call_count == 2
    else:
        confirmation.rollback.assert_not_called()
    if phase == "admission":
        exercise.assert_not_called()


def test_conflict_savepoint_rolls_back_on_unexpected_acceptance(monkeypatch):
    connection = Mock()
    monkeypatch.setattr(harness, "sessionmaker", Mock())
    monkeypatch.setattr(harness, "transaction", lambda _: nullcontext(Mock()))
    monkeypatch.setattr(harness, "register_document", Mock())
    data, managed = harness._synthetic_fixture()
    with pytest.raises(harness.VerificationError, match="unexpectedly accepted"):
        harness._exercise_rollback(connection, sandbox(), Mock(), data, managed)
    connection.begin_nested.return_value.rollback.assert_called_once()


@pytest.mark.parametrize(("sqlstate", "constraint", "passes"), [
    ("23505", "uq_documents_content_sha256", True),
    ("23505", "uq_documents_storage_backend_storage_key", False),
    ("23503", "uq_documents_content_sha256", False),
    (None, None, False),
])
def test_digest_probe_requires_exact_database_rejection(sqlstate, constraint, passes):
    factory = MagicMock()
    session = factory.begin.return_value.__enter__.return_value
    if sqlstate is not None:
        original = RuntimeError(SECRET)
        original.sqlstate = sqlstate
        original.diag = SimpleNamespace(constraint_name=constraint, column_name=None)
        session.execute.side_effect = IntegrityError(SECRET, {"secret": SECRET}, original)
    _, managed = harness._synthetic_fixture()
    if passes:
        harness._verify_unique_digest(factory, managed)
    else:
        with pytest.raises(harness.VerificationError) as error:
            harness._verify_unique_digest(factory, managed)
        assert SECRET not in str(error.value)
        if sqlstate is not None:
            assert f"actual SQLSTATE {sqlstate}, constraint {constraint}" in str(error.value)
        else:
            assert "unexpectedly bypassed" in str(error.value)


def test_workers_use_separate_connections_and_hold_commit_until_observed(monkeypatch, tmp_path):
    target = sandbox("b" * 32, 55434)
    engine = Mock()
    connections = [MagicMock(), MagicMock()]
    for pid, connection in enumerate(connections, 10):
        connection.exec_driver_sql.return_value.scalar_one.return_value = pid
    engine.connect.side_effect = [nullcontext(connection) for connection in connections]
    verify = Mock()
    monkeypatch.setattr(MigrationSandbox, "verify", verify)
    listeners = {}
    storage = Mock()
    monkeypatch.setattr(harness, "LocalDocumentStorage", storage)
    monkeypatch.setattr(harness.event, "listens_for", lambda connection, name:
                        lambda callback: listeners.setdefault((connection, name), callback))
    monkeypatch.setattr(harness, "sessionmaker", lambda *, bind: bind)
    _, fixture = harness._synthetic_fixture()
    statement = harness._document_insert(fixture)
    first_committed = harness.Event()

    def register(_source, *, storage, session_factory):
        connection = session_factory
        if (connection, "after_execute") in listeners:
            # A read cannot open the insert gate.
            listeners[connection, "after_execute"](connection, select(Document.id), (), {}, {}, None)
            listeners[connection, "after_execute"](connection, statement, (), {}, {}, None)
            first_committed.set()
            return "created"
        listeners[connection, "before_execute"](connection, statement, (), {}, {})
        assert first_committed.wait(2)
        return "reused"

    monkeypatch.setattr(harness, "register_document", register)
    coordinator = Mock()

    def blocking_pids(query, params):
        assert "pg_blocking_pids" in str(query)
        assert set(params.values()) == {10, 11}
        assert not first_committed.is_set()
        return Mock(**{"scalar_one.return_value": True})

    coordinator.execute.side_effect = blocking_pids
    assert harness._run_workers(engine, coordinator, target, tmp_path, b"fixture") == ("created", "reused")
    assert {call.args[0] for call in verify.call_args_list} == set(connections)
    assert all(call.kwargs == {"require_exclusive": False} for call in verify.call_args_list)
    assert storage.call_count == 2


@pytest.mark.parametrize("first_fails", [True, False])
def test_worker_failure_propagates_and_releases_other_worker(first_fails, monkeypatch, tmp_path):
    def register(_engine, _sandbox, _root, _data, gate, *, first):
        if first == first_fails:
            raise harness.VerificationError("Worker failed.")
        assert gate.release.wait(2)
        assert not gate.confirmed

    monkeypatch.setattr(harness, "_register_worker", register)
    with pytest.raises(harness.VerificationError, match="Worker failed"):
        harness._run_workers(Mock(), Mock(), sandbox("b" * 32, 55434), tmp_path, b"fixture")


def test_unobserved_postgresql_contention_is_a_failure(monkeypatch):
    gate = harness._InsertGate(first_pid=10, second_pid=11)
    gate.competing.set()
    connection = Mock(**{"execute.return_value.scalar_one.return_value": False})
    monkeypatch.setattr(harness, "monotonic", Mock(side_effect=[0, 1, 16]))
    monkeypatch.setattr(harness, "sleep", Mock())
    with pytest.raises(harness.VerificationError, match="did not show"):
        harness._verify_contention(connection, gate, (Future(), Future()))
    assert not gate.confirmed
    connection.execute.assert_called_once()


def test_unexpected_worker_error_is_sanitized_at_cli(monkeypatch, tmp_path, capsys):
    engine = Mock()
    engine.connect.side_effect = RuntimeError(SECRET)
    target = sandbox("b" * 32, 55434)
    monkeypatch.setattr(harness, "load_migration_sandbox", lambda: target)
    monkeypatch.setattr(harness, "_fixture_storage", lambda: (tmp_path, Mock()))
    monkeypatch.setattr(harness, "_verify_concurrency", lambda *_:
                        harness._register_worker(engine, target, tmp_path, b"fixture", harness._InsertGate(), first=False))
    assert harness.main([CONCURRENT]) == 1
    diagnostic = capsys.readouterr().err
    assert "Second worker encountered an infrastructure error" in diagnostic
    assert "may have committed" in diagnostic
    assert SECRET not in diagnostic


def test_coordinator_checks_exact_committed_row_and_releases_lock_on_failure(monkeypatch, tmp_path):
    engine = MagicMock()
    coordinator = engine.connect.return_value.__enter__.return_value.execution_options.return_value
    coordinator.execute.return_value.scalars.return_value.all.return_value = [17, 18]
    monkeypatch.setattr(harness, "database_engine", lambda _: nullcontext(engine))
    target = sandbox("b" * 32, 55434)
    data, managed = harness._synthetic_fixture()
    document = PersistedDocument(17, managed)
    admit, files = Mock(), Mock()

    def workers(*_):
        admit.assert_called_once_with(coordinator, target)
        coordinator.begin.return_value.rollback.assert_not_called()
        return DocumentRegistration(document, "created"), DocumentRegistration(document, "reused")

    monkeypatch.setattr(harness, "_admit", admit)
    monkeypatch.setattr(harness, "_run_workers", workers)
    monkeypatch.setattr(harness, "_verify_single_file", files)
    monkeypatch.setattr(harness, "_synthetic_fixture", lambda: (data, managed))
    with pytest.raises(harness.VerificationError, match="one committed document row"):
        harness._verify_concurrency(target, tmp_path, Mock())
    coordinator.begin.return_value.rollback.assert_called_once()
    coordinator.begin.return_value.commit.assert_not_called()
    files.assert_not_called()


def test_fixture_tree_rejects_additional_files(tmp_path):
    data, managed = harness._synthetic_fixture()
    canonical = tmp_path / managed.key
    canonical.parent.mkdir(parents=True)
    canonical.write_bytes(data)
    (tmp_path / ".staging").mkdir()
    storage = Mock()
    harness._verify_single_file(tmp_path, storage, managed)
    storage.verify.assert_called_once_with(managed)
    (canonical.parent / "extra.pdf").write_bytes(data)
    with pytest.raises(harness.VerificationError, match="exactly one canonical PDF"):
        harness._verify_single_file(tmp_path, storage, managed)
