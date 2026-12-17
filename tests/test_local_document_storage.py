"""Synthetic Windows NTFS tests with separately mocked I/O failures."""

import hashlib
from concurrent.futures import ThreadPoolExecutor
from dataclasses import replace
from io import BytesIO
import os
from pathlib import Path
import subprocess
from threading import Barrier
import tracemalloc

import pdfplumber
import pymupdf
import pytest

from src.storage import local
from src.storage.base import (
    ManagedDocument, PublicationError, StagingCleanupError, StagingError, StagingHandleError,
    StorageRootError, UnsafeStoragePathError, UnsupportedStorageError,
)
from src.storage.identity import (
    ContentMismatchError, DocumentIdentityError, SourceInaccessibleError, SourceMissingError,
    SourceReadError, StorageKeyError, compute_identity, storage_key,
)
from src.storage.local import LocalDocumentStorage


@pytest.fixture
def storage(tmp_path):
    try:
        return LocalDocumentStorage(tmp_path)
    except UnsupportedStorageError as error:
        pytest.skip(f"Windows NTFS platform test: {error}")


def reference(data):
    identity = compute_identity(BytesIO(data))
    return ManagedDocument("local", storage_key(identity.sha256_hex), identity)


def publish(storage, data, *, locator=None):
    with storage.stage(BytesIO(data), submitted_locator=locator) as handle:
        return storage.publish(handle)


def test_platform_gate_rejects_non_windows_without_creating_directories(monkeypatch):
    monkeypatch.setattr(local, "os", type("NonWindows", (), {"name": "posix"})())
    with pytest.raises(UnsupportedStorageError, match="Windows NTFS"):
        LocalDocumentStorage()


def test_staging_hashes_exact_bounded_bytes_and_leaves_input_open(storage, tmp_path):
    data = bytes(range(256)) * 3

    class ShortStream(BytesIO):
        def read(self, size):
            assert size == 23
            return super().read(7)

    source = ShortStream(data)
    with storage.stage(source, submitted_locator="private/report.pdf", chunk_size=23) as handle:
        assert handle.identity.sha256_hex == hashlib.sha256(data).hexdigest()
        assert handle.identity.byte_length == len(data)
        assert handle.submitted_locator == "private/report.pdf"
        assert "private/report.pdf" not in repr(handle)
        staged, = (tmp_path / ".staging").iterdir()
        assert staged.read_bytes() == data
        assert not (tmp_path / storage_key(handle.identity.sha256_hex)).exists()
        result = storage.publish(handle)
        assert result.disposition == "published"
        with storage.open_verified(result.document) as guarded:
            assert guarded.tell() == 0 and guarded.read() == data
        assert guarded.closed
    assert not source.closed
    assert not list((tmp_path / ".staging").iterdir())


def test_streamed_stage_does_not_buffer_the_document(storage):
    class GeneratedStream:
        remaining = 16 * 1024 * 1024

        def read(self, size):
            length = min(size, self.remaining)
            self.remaining -= length
            return b"x" * length

    source = GeneratedStream()
    tracemalloc.start()
    try:
        with storage.stage(source, chunk_size=64 * 1024) as handle:
            assert handle.identity.byte_length == 16 * 1024 * 1024
            _, peak = tracemalloc.get_traced_memory()
    finally:
        tracemalloc.stop()
    assert peak < 4 * 1024 * 1024


def test_filename_is_provenance_and_duplicate_keeps_existing_file(storage, tmp_path):
    first = publish(storage, b"same", locator="original.pdf")
    path = tmp_path / first.document.key
    before = path.stat()
    second = publish(storage, b"same", locator="different.pdf")
    assert second.document == first.document
    assert second.disposition == "reused"
    assert os.path.samestat(before, path.stat())
    third = publish(storage, b"changed", locator="original.pdf")
    assert third.document != first.document
    assert path.read_bytes() == b"same"


def test_two_real_publishers_share_one_ntfs_winner(storage, tmp_path):
    barrier = Barrier(2)

    def attempt(adapter):
        with adapter.stage(BytesIO(b"contended")) as handle:
            barrier.wait(timeout=10)
            return adapter.publish(handle)

    with ThreadPoolExecutor(max_workers=2) as pool:
        first = pool.submit(attempt, storage)
        second = pool.submit(attempt, LocalDocumentStorage(tmp_path))
        results = [first.result(timeout=15), second.result(timeout=15)]
    assert sorted(result.disposition for result in results) == ["published", "reused"]
    assert results[0].document == results[1].document
    assert len(list((tmp_path / "sha256").rglob("*.pdf"))) == 1
    assert not list((tmp_path / ".staging").iterdir())


def test_corrupt_destination_is_never_overwritten_or_removed(storage, tmp_path):
    document = publish(storage, b"correct").document
    path = tmp_path / document.key
    path.write_bytes(b"corrupt")  # Simulate out-of-band damage in a disposable root.
    with pytest.raises(ContentMismatchError):
        publish(storage, b"correct")
    assert path.read_bytes() == b"corrupt"
    assert not list((tmp_path / ".staging").iterdir())


def test_foreign_forged_expired_consumed_and_tampered_stages(storage, tmp_path):
    other = LocalDocumentStorage(tmp_path)
    with storage.stage(BytesIO(b"staged")) as handle:
        with pytest.raises(StagingHandleError):
            other.publish(handle)
        with pytest.raises(StagingHandleError):
            storage.publish(replace(handle))
        storage.publish(handle)
        with pytest.raises(StagingHandleError):
            storage.publish(handle)
    with storage.stage(BytesIO(b"expired")) as expired:
        pass
    with pytest.raises(StagingHandleError):
        storage.publish(expired)
    with storage.stage(BytesIO(b"untampered")) as handle:
        part, = (tmp_path / ".staging").iterdir()
        part.write_bytes(b"tampered")
        with pytest.raises(ContentMismatchError):
            storage.publish(handle)


@pytest.mark.parametrize("failpoint", ["empty", "source", "mkstemp", "short write", "write error", "flush", "sync"])
def test_staging_failure_is_sanitized_and_cleans_owned_parts(storage, tmp_path, monkeypatch, failpoint):
    class FailedReader(BytesIO):
        def read(self, size):
            if self.tell():
                raise OSError("private source")
            return super().read(1)

    def fail(*args, **kwargs):
        raise OSError("private tmp path")

    source = BytesIO(b"data" if failpoint != "empty" else b"")
    expected = StagingError
    if failpoint == "empty":
        expected = DocumentIdentityError
    elif failpoint == "source":
        source = FailedReader(b"data")
        expected = SourceReadError
    elif failpoint == "mkstemp":
        monkeypatch.setattr(local.tempfile, "mkstemp", fail)
    elif failpoint == "sync":
        monkeypatch.setattr(local.os, "fsync", fail)
    else:
        fdopen = os.fdopen

        class FailedDestination:
            def __init__(self, descriptor, mode):
                self.stream = fdopen(descriptor, mode)

            def __enter__(self):
                return self

            def __exit__(self, *args):
                self.stream.close()

            def write(self, chunk):
                if failpoint == "short write":
                    return self.stream.write(chunk[:1])
                if failpoint == "write error":
                    fail()
                return self.stream.write(chunk)

            def flush(self):
                fail()

        monkeypatch.setattr(local.os, "fdopen", FailedDestination)
    with pytest.raises(expected) as error:
        with storage.stage(source):
            pytest.fail("Staging failure should stop before yielding.")
    assert "private source" not in str(error.value)
    assert "private tmp path" not in str(error.value)
    assert not source.closed
    assert not list((tmp_path / ".staging").iterdir())


def test_failed_rename_and_ambiguous_success(storage, tmp_path, monkeypatch):
    rename = os.rename

    def fail(*args):
        raise OSError("private path")

    monkeypatch.setattr(local.os, "rename", fail)
    with pytest.raises(PublicationError, match="no managed destination"):
        publish(storage, b"missing")
    assert not (tmp_path / reference(b"missing").key).exists()

    def ambiguous(*args):
        rename(*args)
        fail()

    monkeypatch.setattr(local.os, "rename", ambiguous)
    recovered = publish(storage, b"ambiguous")
    assert recovered.disposition == "reused"
    assert storage.verify(recovered.document) == recovered.document.identity


def test_post_publication_verification_failure_does_not_remove_destination(storage, tmp_path, monkeypatch):
    def fail(document):
        raise SourceInaccessibleError("Synthetic post-publication failure.")

    monkeypatch.setattr(storage, "verify", fail)
    with pytest.raises(SourceInaccessibleError):
        publish(storage, b"preserved")
    assert (tmp_path / reference(b"preserved").key).read_bytes() == b"preserved"


def test_replaced_staging_object_is_not_deleted(storage, tmp_path):
    with pytest.raises(StagingCleanupError, match="replaced"):
        with storage.stage(BytesIO(b"original")):
            path, = (tmp_path / ".staging").iterdir()
            original = path.with_suffix(".kept")
            path.rename(original)
            path.write_bytes(b"replacement")
    assert path.read_bytes() == b"replacement"
    assert original.read_bytes() == b"original"


def test_staging_cleanup_error_preserves_primary_failure(storage, tmp_path, monkeypatch):
    def fail(path):
        raise PermissionError("sensitive synthetic path")

    monkeypatch.setattr(Path, "unlink", fail)
    with pytest.raises(RuntimeError, match="consumer failed") as error:
        with storage.stage(BytesIO(b"data")):
            raise RuntimeError("consumer failed")
    assert error.value.__notes__ == ["The owned staging file could not be safely removed."]
    part, = (tmp_path / ".staging").iterdir()
    assert part.read_bytes() == b"data"


@pytest.mark.parametrize("root", ["relative/root", r"\\server\share\store", r"C:\bad:stream"])
def test_invalid_roots_rejected(storage, root):
    with pytest.raises(StorageRootError, match="absolute local"):
        LocalDocumentStorage(root)


def test_missing_and_git_worktree_roots_are_rejected(storage, tmp_path):
    with pytest.raises(StorageRootError):
        LocalDocumentStorage(tmp_path / "missing")
    (tmp_path / ".git").mkdir()
    child = tmp_path / "tracked-directory"
    child.mkdir()
    with pytest.raises(StorageRootError):
        LocalDocumentStorage(child)


def test_unsupported_volume_fails_closed(storage, tmp_path, monkeypatch):
    def reject(root):
        raise UnsupportedStorageError("Synthetic unsupported filesystem.")

    monkeypatch.setattr(local._windows, "require_local_ntfs", reject)
    with pytest.raises(UnsupportedStorageError):
        LocalDocumentStorage(tmp_path)
    assert not (tmp_path / ".staging").exists()


def test_known_synchronized_root_is_unsupported(storage, tmp_path, monkeypatch):
    monkeypatch.setenv("OneDrive", str(tmp_path))
    with pytest.raises(UnsupportedStorageError, match="Cloud-synchronized"):
        LocalDocumentStorage(tmp_path)


@pytest.mark.parametrize("key", ["../outside.pdf", r"C:\outside.pdf", "sha256/00/00/invalid.pdf"])
def test_key_rejected_before_filesystem_resolution(storage, key):
    with pytest.raises(StorageKeyError):
        storage.verify(replace(reference(b"data"), key=key))


def test_missing_mismatched_and_nonregular_resolution(storage, tmp_path):
    document = reference(b"expected")
    with pytest.raises(SourceMissingError):
        storage.verify(document)
    with pytest.raises(StorageKeyError):
        storage.verify(replace(document, key=reference(b"other").key))
    (tmp_path / document.key).mkdir(parents=True)
    with pytest.raises(UnsafeStoragePathError):
        storage.verify(document)


def test_leaf_hard_link_rejected(storage, tmp_path):
    document = reference(b"content")
    destination = tmp_path / document.key
    destination.parent.mkdir(parents=True)
    original = tmp_path / "source.pdf"
    original.write_bytes(b"content")
    destination.hardlink_to(original)
    with pytest.raises(UnsafeStoragePathError):
        storage.verify(document)


def test_leaf_symlink_rejected(storage, tmp_path):
    document = reference(b"content")
    destination = tmp_path / document.key
    destination.parent.mkdir(parents=True)
    original = tmp_path / "source.pdf"
    original.write_bytes(b"content")
    try:
        destination.symlink_to(original)
    except OSError:
        pytest.skip("Windows symbolic-link creation is unavailable.")
    with pytest.raises(UnsafeStoragePathError):
        storage.verify(document)


def test_junction_rejected_before_creating_staging_through_it(storage, tmp_path):
    outside = tmp_path / "junction-target"
    outside.mkdir()
    junction = tmp_path / ".staging"
    result = subprocess.run(
        ["cmd.exe", "/d", "/c", "mklink", "/J", str(junction), str(outside)],
        capture_output=True, check=False,
    )
    if result.returncode:
        pytest.skip("Junction creation is unavailable in this Windows test environment.")
    try:
        with pytest.raises(UnsafeStoragePathError):
            publish(storage, b"content")
        assert not list(outside.iterdir())
    finally:
        junction.rmdir()


def test_guard_allows_both_pdf_parsers_and_blocks_write_rename_delete(storage, tmp_path):
    with pymupdf.open() as source:
        source.new_page().insert_text((72, 72), "Synthetic PDF")
        report = source.tobytes()
    document = publish(storage, report).document
    with storage.resolve(document) as path:
        with pymupdf.open(path) as pymupdf_report, pdfplumber.open(path) as plumber_report:
            assert "Synthetic PDF" in pymupdf_report[0].get_text()
            assert "Synthetic PDF" in plumber_report.pages[0].extract_text()
        with pytest.raises(OSError):
            with path.open("r+b"):
                pytest.fail("A writer obtained a handle while the read guard was active.")
        with pytest.raises(OSError):
            path.rename(tmp_path / "moved.pdf")
        with pytest.raises(OSError):
            path.unlink()

    with path.open("r+b"):
        with pytest.raises(SourceInaccessibleError, match="read protection"):
            storage.verify(document)
    assert storage.verify(document) == document.identity
