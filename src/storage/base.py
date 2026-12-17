"""Byte-storage interface. References carry no database or company identity."""

from contextlib import AbstractContextManager
from dataclasses import dataclass, field
from pathlib import Path
from typing import BinaryIO, Literal, Protocol

from src.storage.identity import ContentIdentity


class StorageError(RuntimeError):
    """A failed managed storage operation, with a source-safe message."""


class StorageRootError(StorageError):
    """The configured root is unavailable or unsafe."""


class UnsupportedStorageError(StorageRootError):
    """The required local filesystem capabilities are unavailable."""


class UnsafeStoragePathError(StorageError):
    """A storage path contains an unexpected object or escapes its root."""


class StagingError(StorageError):
    """A private staging file could not be created, written or synced."""


class StagingHandleError(StorageError):
    """The staging handle does not belong to an active unpublished stage."""


class StagingCleanupError(StorageError):
    """The adapter could not safely clean up its own staging file."""


class PublicationError(StorageError):
    """Publication failed or the published object could not be verified."""


@dataclass(frozen=True, slots=True, eq=False)
class StagedDocument:
    """An opaque, backend-owned handle valid only inside its staging context."""

    identity: ContentIdentity
    submitted_locator: str | None = field(default=None, repr=False)


@dataclass(frozen=True, slots=True)
class ManagedDocument:
    backend: str
    key: str
    identity: ContentIdentity


@dataclass(frozen=True, slots=True)
class PublicationResult:
    document: ManagedDocument
    disposition: Literal["published", "reused"]


class DocumentStorage(Protocol):
    def stage(
        self, source: BinaryIO, *, submitted_locator: str | None = None,
    ) -> AbstractContextManager[StagedDocument]: ...

    def publish(self, staged: StagedDocument) -> PublicationResult: ...

    def open_verified(self, document: ManagedDocument) -> AbstractContextManager[BinaryIO]: ...

    def resolve(self, document: ManagedDocument) -> AbstractContextManager[Path]: ...

    def verify(self, document: ManagedDocument) -> ContentIdentity: ...
