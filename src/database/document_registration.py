"""Register verified global document content without writing source or company data."""

from dataclasses import dataclass
from typing import BinaryIO, Literal

from sqlalchemy import select
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session, sessionmaker

from src.database.connection import DatabaseConnectionError, DatabaseSessionError, transaction
from src.database.models import Document
from src.ingestion.pdf_loader import PDFLoadError, load_pdf
from src.storage.base import DocumentStorage, ManagedDocument
from src.storage.identity import ContentIdentity, storage_key


class DocumentRegistrationError(RuntimeError):
    """A source-safe registration failure."""


class DocumentValidationError(DocumentRegistrationError):
    """Managed bytes could not be accepted by the existing PDF loader."""


class DocumentMetadataConflict(DocumentRegistrationError):
    """Persisted metadata is incompatible with verified managed content."""


class DocumentRegistrationDatabaseError(DocumentRegistrationError):
    """A database operation failed before the metadata transaction could commit."""

    def __init__(self, message: str, *, managed: ManagedDocument | None = None) -> None:
        self.managed = managed
        super().__init__(message)


class DocumentCommitUncertainError(DocumentRegistrationError):
    """Commit or session finalization failed and the outcome needs reconciliation."""

    def __init__(self, managed: ManagedDocument) -> None:
        self.managed = managed
        super().__init__("Document commit outcome is uncertain. Recheck the digest in a fresh transaction and retry.")


@dataclass(frozen=True, slots=True)
class PersistedDocument:
    id: int
    managed: ManagedDocument


@dataclass(frozen=True, slots=True)
class DocumentRegistration:
    document: PersistedDocument
    disposition: Literal["created", "reused"]


def _persisted(row: Document) -> PersistedDocument:
    return PersistedDocument(
        row.id,
        ManagedDocument(
            row.storage_backend, row.storage_key,
            ContentIdentity.from_digest(row.content_sha256, row.byte_length),
        ),
    )


class DocumentRepository:
    """Metadata operations within a caller-owned, sanitized session boundary."""

    def __init__(self, session: Session) -> None:
        self._session = session

    def get_by_sha256(self, digest: bytes) -> PersistedDocument | None:
        """Look up the raw 32-byte digest, without making any filesystem claim."""
        if not isinstance(digest, bytes) or len(digest) != 32:
            raise ValueError("Document lookup requires a raw 32-byte SHA-256 digest.")
        row = self._session.execute(select(Document).where(Document.content_sha256 == digest)).scalar_one_or_none()
        return None if row is None else _persisted(row)

    def get_by_id(self, document_id: int) -> PersistedDocument | None:
        """Look up the internal database ID, without opening the managed file."""
        if type(document_id) is not int or not 1 <= document_id < (1 << 63):
            raise ValueError("Document lookup requires a positive PostgreSQL bigint ID.")
        row = self._session.get(Document, document_id)
        return None if row is None else _persisted(row)

    def register_verified(self, managed: ManagedDocument) -> DocumentRegistration:
        """Insert or claim matching metadata in an active READ COMMITTED transaction.

        The caller must verify the PDF and keep protected access through commit.
        """
        if not isinstance(managed, ManagedDocument) or not isinstance(managed.identity, ContentIdentity):
            raise TypeError("A verified managed document is required.")
        if managed.backend != "local" or managed.key != storage_key(managed.identity.sha256_hex):
            raise DocumentMetadataConflict("Document registration requires a canonical local managed reference.")
        if not self._session.in_transaction():
            raise DocumentRegistrationDatabaseError(
                "Document registration requires an explicit database transaction.", managed=managed,
            )
        connection = self._session.connection()
        if (
            connection.get_isolation_level() != "READ COMMITTED"
            or connection.connection.driver_connection.autocommit is True
        ):
            raise DocumentRegistrationDatabaseError(
                "Document registration requires PostgreSQL READ COMMITTED transactions with autocommit disabled.",
                managed=managed,
            )

        statement = (
            insert(Document)
            .values(
                content_sha256=managed.identity.digest,
                byte_length=managed.identity.byte_length,
                storage_backend=managed.backend,
                storage_key=managed.key,
            )
            .on_conflict_do_nothing(index_elements=[Document.content_sha256])
            .returning(Document.id)
        )
        try:
            document_id = self._session.execute(statement).scalar_one_or_none()
        except IntegrityError as error:
            diagnostic = getattr(error.orig, "diag", None)
            if (
                getattr(error.orig, "sqlstate", None) == "23505"
                and getattr(diagnostic, "constraint_name", None) == "uq_documents_storage_backend_storage_key"
            ):
                raise DocumentMetadataConflict("The managed locator is already assigned to different content.") from None
            raise
        if document_id is not None:
            return DocumentRegistration(PersistedDocument(document_id, managed), "created")

        # A separate statement under READ COMMITTED sees the committed winner.
        existing = self.get_by_sha256(managed.identity.digest)
        if existing is None or existing.managed != managed:
            raise DocumentMetadataConflict("The stored document identity or locator differs from the verified content.")
        return DocumentRegistration(existing, "reused")


def register_document(
    source: BinaryIO,
    *,
    storage: DocumentStorage,
    session_factory: sessionmaker[Session],
    submitted_locator: str | None = None,
) -> DocumentRegistration:
    """Publish a submitted PDF and commit only its global document metadata.

    The caller supplies configured storage and a fresh-session factory, and
    retains ownership of the submitted stream and locator.
    """
    with storage.stage(source, submitted_locator=submitted_locator) as staged:
        managed = storage.publish(staged).document

    with storage.resolve(managed) as path:
        try:
            loaded = load_pdf(path)
        except (PDFLoadError, OSError):
            raise DocumentValidationError("The verified managed bytes did not pass PDF loading.") from None
        if loaded.file_id != managed.identity.sha256_hex:
            raise DocumentValidationError("The PDF loader digest differs from the verified content identity.")

        ready_to_commit = False
        try:
            with transaction(session_factory) as session:
                result = DocumentRepository(session).register_verified(managed)
                ready_to_commit = True
        except (DatabaseConnectionError, DatabaseSessionError):
            if ready_to_commit:
                raise DocumentCommitUncertainError(managed) from None
            raise DocumentRegistrationDatabaseError(
                "Document metadata could not be registered. Published content was retained for retry.", managed=managed,
            ) from None
    return result
