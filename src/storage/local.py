"""Private, content-addressed document storage on local Windows NTFS."""

from collections.abc import Iterator
from contextlib import contextmanager
from pathlib import Path, PureWindowsPath
import os
import re
import stat
import tempfile
from typing import BinaryIO

from src.storage import _windows
from src.storage.base import (
    ManagedDocument, PublicationError, PublicationResult, StagedDocument,
    StagingCleanupError, StagingError, StagingHandleError, StorageRootError,
    UnsafeStoragePathError, UnsupportedStorageError,
)
from src.storage.identity import (
    DEFAULT_CHUNK_SIZE, ContentIdentity, SourceInaccessibleError, SourceMissingError, SourceReadError,
    StorageKeyError, _hash_stream, digest_from_storage_key, storage_key, verify_content,
)

_REPO_ROOT = Path(__file__).resolve().parents[2]
_DEFAULT_ROOT = _REPO_ROOT / "instance" / "managed-documents"
_RESERVED_COMPONENT = re.compile(r'[<>:"|?*\x00-\x1f]')


def _reparse(info: os.stat_result) -> bool:
    attributes = getattr(info, "st_file_attributes", 0)
    return stat.S_ISLNK(info.st_mode) or bool(attributes & stat.FILE_ATTRIBUTE_REPARSE_POINT)


def _stat_directory(path: Path) -> os.stat_result:
    try:
        info = path.lstat()
    except FileNotFoundError:
        raise SourceMissingError("A managed storage directory is missing.") from None
    except OSError:
        raise SourceInaccessibleError("A managed storage directory could not be inspected.") from None
    if _reparse(info) or not stat.S_ISDIR(info.st_mode):
        raise UnsafeStoragePathError("A managed storage directory is a link, reparse point or unexpected object.")
    return info


def _stat_file(path: Path) -> os.stat_result:
    try:
        info = path.lstat()
    except FileNotFoundError:
        raise SourceMissingError("The managed source was not found.") from None
    except OSError:
        raise SourceInaccessibleError("The managed source could not be inspected.") from None
    if _reparse(info) or not stat.S_ISREG(info.st_mode) or info.st_nlink != 1:
        raise UnsafeStoragePathError("The storage file must be a regular file without reparse points or hard links.")
    if not info.st_ino:
        raise UnsupportedStorageError("The storage filesystem did not provide a stable file identifier.")
    return info


class LocalDocumentStorage:
    """Use an existing operator-restricted root. No configuration is read at import."""

    def __init__(self, root: str | os.PathLike[str] | None = None) -> None:
        if os.name != "nt":
            raise UnsupportedStorageError("Local document storage requires Windows NTFS.")
        configured = os.environ.get("DUEDILLY_DOCUMENT_STORAGE_ROOT", str(_DEFAULT_ROOT)) if root is None else root
        root_path = Path(configured)
        if (
            not root_path.is_absolute()
            or not re.fullmatch(r"[A-Za-z]:", root_path.drive)
            or len(root_path.parts) < 2
            or any(
                part == ".." or part.endswith((" ", ".")) or _RESERVED_COMPONENT.search(part)
                or PureWindowsPath(part).is_reserved()
                for part in root_path.parts[1:]
            )
        ):
            raise StorageRootError("Configure an absolute local drive-letter storage directory.")
        self._root = root_path
        self._ancestors = (*reversed(root_path.parents), root_path)
        for variable in ("OneDrive", "OneDriveCommercial", "OneDriveConsumer"):
            synced_root = os.environ.get(variable)
            if synced_root and root_path.is_relative_to(Path(synced_root)):
                raise UnsupportedStorageError("Cloud-synchronized storage roots are unsupported.")
        try:
            root_info = self._check_root()
            if root_path.resolve(strict=True) != root_path:
                raise UnsafeStoragePathError("The storage root resolves through an alias.")
            for ancestor in self._ancestors:
                if ancestor == _REPO_ROOT or (ancestor / ".git").exists():
                    if ancestor != _REPO_ROOT or not root_path.is_relative_to(_DEFAULT_ROOT):
                        raise UnsafeStoragePathError("Storage inside a Git checkout must use DueDilly's ignored storage root.")
        except (OSError, UnsafeStoragePathError):
            raise StorageRootError("The storage root must exist and use safe directories outside tracked paths.") from None
        _windows.require_local_ntfs(root_path)
        self._device = root_info.st_dev
        self._active: dict[StagedDocument, tuple[Path, os.stat_result]] = {}

    def _check_root(self) -> os.stat_result:
        for parent in self._ancestors[:-1]:
            _stat_directory(parent)
        return _stat_directory(self._root)

    def _check_volume(self, info: os.stat_result) -> None:
        if info.st_dev != self._device:
            raise UnsupportedStorageError("Staging and publication must stay on the configured NTFS volume.")

    def _directory(self, parts: list[str], *, create: bool = False) -> Path:
        self._check_volume(self._check_root())
        directory = self._root
        for part in parts:
            directory /= part
            if create:
                try:
                    directory.mkdir()
                except FileExistsError:
                    pass
                except OSError:
                    raise SourceInaccessibleError("A managed storage directory could not be created.") from None
            self._check_volume(_stat_directory(directory))
        return directory

    def _cleanup(self, path: Path, original: os.stat_result) -> None:
        try:
            self._directory([".staging"])
            current = _stat_file(path)
            if not os.path.samestat(original, current):
                raise StagingCleanupError("The staging path was replaced; it was left untouched.")
            path.unlink()
        except FileNotFoundError:
            return  # A successful rename consumes the staging filename.
        except (OSError, UnsafeStoragePathError, UnsupportedStorageError):
            raise StagingCleanupError("The owned staging file could not be safely removed.") from None

    @contextmanager
    def stage(
        self, source: BinaryIO, *, submitted_locator: str | None = None,
        chunk_size: int = DEFAULT_CHUNK_SIZE,
    ) -> Iterator[StagedDocument]:
        """Copy and hash in one pass. The submitted stream remains caller-owned."""
        if submitted_locator is not None and not isinstance(submitted_locator, str):
            raise TypeError("The submitted locator must be a string or None.")
        directory = self._directory([".staging"], create=True)
        try:
            descriptor, filename = tempfile.mkstemp(dir=directory, prefix="document-", suffix=".part")
        except OSError:
            raise StagingError("Could not exclusively create a private staging file.") from None
        path = Path(filename)
        original = None
        staged = None
        failure = None
        try:
            try:
                destination = os.fdopen(descriptor, "wb")
            except OSError:
                try:
                    original = _stat_file(path)
                finally:
                    os.close(descriptor)
                raise StagingError("Could not open the private staging stream.") from None

            try:
                with destination:
                    original = _stat_file(path)
                    self._check_volume(original)

                    def write_chunk(chunk: bytes) -> None:
                        try:
                            written = destination.write(chunk)
                        except OSError:
                            raise StagingError("Could not write the private staging file.") from None
                        if written != len(chunk):
                            raise StagingError("The private staging file was only partially written.")

                    identity = ContentIdentity(*_hash_stream(source, chunk_size=chunk_size, write_chunk=write_chunk))
                    destination.flush()
                    os.fsync(destination.fileno())
            except (SourceMissingError, SourceInaccessibleError, SourceReadError):
                raise
            except OSError:
                raise StagingError("Could not flush, sync or close the private staging file.") from None

            staged = StagedDocument(identity, submitted_locator)
            self._active[staged] = path, original
            yield staged
        except BaseException as error:
            failure = error
            raise
        finally:
            if staged is not None:
                self._active.pop(staged, None)
            if original is not None:
                try:
                    self._cleanup(path, original)
                except StagingCleanupError as error:
                    if failure is None:
                        raise
                    failure.add_note(str(error))
            elif failure is not None:
                failure.add_note("A staging file without verified ownership was left for inspection.")

    def publish(self, staged: StagedDocument) -> PublicationResult:
        """Consume an active handle and atomically publish or verify a winner."""
        entry = self._active.pop(staged, None) if isinstance(staged, StagedDocument) else None
        if entry is None:
            raise StagingHandleError("Publication requires an active unused staging handle from this adapter.")
        path, original = entry
        self._directory([".staging"])
        with self._open_checked(path) as stream:
            if not os.path.samestat(original, _stat_file(path)):
                raise UnsafeStoragePathError("The staging path was replaced.")
            verify_content(stream, staged.identity)

        key = storage_key(staged.identity.sha256_hex)
        document = ManagedDocument("local", key, staged.identity)
        *parents, filename = key.split("/")
        target = self._directory(parents, create=True) / filename
        try:
            # Windows rename never replaces an existing destination. Both
            # directories were checked on the same private NTFS volume.
            os.rename(path, target)
        except OSError:
            # A collision or ambiguous rename can have a valid winner.
            try:
                self.verify(document)
            except SourceMissingError:
                raise PublicationError("Publication failed and no managed destination could be found.") from None
            return PublicationResult(document, "reused")

        self.verify(document)
        return PublicationResult(document, "published")

    @contextmanager
    def _open_checked(self, path: Path) -> Iterator[BinaryIO]:
        info = _stat_file(path)
        self._check_volume(info)
        with _windows.open_guarded(path) as stream:
            try:
                opened = os.fstat(stream.fileno())
            except OSError:
                raise SourceInaccessibleError("The protected file identity could not be verified.") from None
            if not os.path.samestat(info, opened) or opened.st_nlink != 1:
                raise UnsafeStoragePathError("The opened file differs from the inspected storage file.")
            yield stream

    def _managed_path(self, document: ManagedDocument) -> Path:
        if not isinstance(document, ManagedDocument) or not isinstance(document.identity, ContentIdentity):
            raise TypeError("A managed document with a validated identity is required.")
        if document.backend != "local":
            raise UnsupportedStorageError("The managed document does not belong to the local backend.")
        if digest_from_storage_key(document.key) != document.identity.sha256_hex:
            raise StorageKeyError("The managed storage key does not match the expected identity.")
        *parents, filename = document.key.split("/")
        return self._directory(parents) / filename

    @contextmanager
    def _verified_access(self, document: ManagedDocument) -> Iterator[tuple[Path, BinaryIO]]:
        path = self._managed_path(document)
        with self._open_checked(path) as stream:
            verify_content(stream, document.identity)
            stream.seek(0)
            yield path, stream

    @contextmanager
    def open_verified(self, document: ManagedDocument) -> Iterator[BinaryIO]:
        """Yield a verified read-only stream at byte zero, guarded until exit."""
        with self._verified_access(document) as (_, stream):
            yield stream

    @contextmanager
    def resolve(self, document: ManagedDocument) -> Iterator[Path]:
        """Yield a path for compatible readers only while the guard is held."""
        with self._verified_access(document) as (path, _):
            yield path

    def verify(self, document: ManagedDocument) -> ContentIdentity:
        with self.open_verified(document):
            return document.identity
