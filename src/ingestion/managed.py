"""Ingest an existing registered PDF under one protected storage read."""

from dataclasses import dataclass, field, replace
from pathlib import Path

from sqlalchemy.orm import Session, sessionmaker

from src.database.connection import DatabaseConnectionError, DatabaseSessionError, open_session
from src.database.document_registration import DocumentRepository, PersistedDocument
from src.ingestion.pdf_loader import PDFDocument
from src.ingestion.pipeline import IngestionResult, _ingest_document
from src.storage.base import DocumentStorage, StorageError
from src.storage.identity import ContentMismatchError, DocumentIdentityError, StorageKeyError, digest_from_storage_key


class ManagedIngestionError(RuntimeError):
    """A credential-safe failure before a verified ingestion result is available."""

    def __init__(self, code: str, message: str) -> None:
        super().__init__(message)
        self.code = code


@dataclass(frozen=True, slots=True)
class ManagedIngestionResult:
    registered_document: PersistedDocument
    ingestion: IngestionResult
    submitted_locator: str | None = field(default=None, repr=False)

    def to_dict(self) -> dict:
        managed = self.registered_document.managed
        payload = self.ingestion.to_dict()
        payload["source_path"] = managed.key
        payload["document"]["source_path"] = managed.key
        return {
            "registered_document_id": self.registered_document.id,
            "managed_source": {
                "backend": managed.backend, "key": managed.key,
                "sha256": managed.identity.sha256_hex, "byte_length": managed.identity.byte_length,
            },
            "submitted_locator": self.submitted_locator,
            "ingestion": payload,
        }


def ingest_managed_document(
    document: int | PersistedDocument,
    *,
    storage: DocumentStorage,
    session_factory: sessionmaker[Session],
    submitted_locator: str | None = None,
) -> ManagedIngestionResult:
    """Load and extract a registered original, returning detached evidence.

    Accept a database ID or a reference that must still match the current row.
    The optional locator is caller-sanitized provenance and is never opened.
    """
    document_id = document.id if isinstance(document, PersistedDocument) else document
    if type(document_id) is not int or not 1 <= document_id < (1 << 63):
        raise ValueError("Managed ingestion requires a positive PostgreSQL bigint document ID.")
    if submitted_locator is not None and (
        not isinstance(submitted_locator, str) or not submitted_locator.strip() or "\x00" in submitted_locator
    ):
        raise ValueError("The submitted locator must be a nonblank provenance label without NUL characters.")
    try:
        with open_session(session_factory) as session:
            registered = DocumentRepository(session).get_by_id(document_id)
    except DocumentIdentityError:
        raise ManagedIngestionError("invalid_metadata", "The registered digest or byte length is invalid.") from None
    except (DatabaseConnectionError, DatabaseSessionError):
        raise ManagedIngestionError("metadata_unavailable", "Registered document metadata could not be read.") from None
    if registered is None:
        raise ManagedIngestionError("document_not_found", "The registered document was not found.")
    if isinstance(document, PersistedDocument) and document != registered:
        raise ManagedIngestionError("reference_mismatch", "The supplied reference differs from the registered document.")

    managed = registered.managed
    if managed.backend != "local":
        raise ManagedIngestionError("unsupported_backend", "Managed ingestion requires the local storage backend.")
    try:
        canonical_digest = digest_from_storage_key(managed.key)
    except StorageKeyError:
        raise ManagedIngestionError("invalid_metadata", "The registered storage key is invalid.") from None
    if canonical_digest != managed.identity.sha256_hex:
        raise ManagedIngestionError("invalid_metadata", "The registered storage key disagrees with the digest.")

    try:
        with storage.resolve(managed) as source:
            def validate_loaded(loaded: PDFDocument) -> None:
                if loaded.source_path != source or loaded.file_id != managed.identity.sha256_hex:
                    raise ManagedIngestionError("source_mismatch", "The loaded PDF differs from the verified managed source.")

            result = _ingest_document(source, validate_loaded=validate_loaded)
            if result.document is None:
                code = result.errors[0].code if result.errors else "pdf_loading_failed"
                raise ManagedIngestionError(code, "The verified managed source could not be loaded as a PDF.")
    except ContentMismatchError:
        raise ManagedIngestionError("content_mismatch", "Managed bytes differ from the registered digest or length.") from None
    except (StorageError, StorageKeyError, DocumentIdentityError, OSError):
        raise ManagedIngestionError("source_unavailable", "Protected access to the managed source failed.") from None

    # Existing types retain their path fields for compatibility. Publish only the relative key.
    public_key = Path(managed.key)
    errors = tuple(
        replace(error, message=f"The {error.stage.replace('_', ' ')} stage failed for the managed PDF.")
        if error.exception_type is not None else error
        for error in result.errors
    )
    public_result = replace(result, source_path=public_key, document=replace(result.document, source_path=public_key),
                            errors=errors)
    return ManagedIngestionResult(registered, public_result, submitted_locator)
