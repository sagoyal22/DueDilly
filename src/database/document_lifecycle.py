"""Compose upload and linking, and inspect the persisted state without writes."""

from dataclasses import dataclass
from typing import BinaryIO

from sqlalchemy.orm import Session, sessionmaker

from src.database.company_documents import (
    AssociationConflict, AssociationEvidenceError, AssociationResult, AssociationRole, CompanyDocumentError,
    CompanyDocumentRef, CompanyDocumentRepository, _check_id, _check_intent, associate_document,
)
from src.database.connection import open_session
from src.database.document_registration import (
    DocumentMetadataConflict, DocumentRegistration, DocumentRepository, PersistedDocument, register_document,
)
from src.storage.base import DocumentStorage, ManagedDocument, StorageError
from src.storage.identity import DocumentIdentityError, StorageKeyError


@dataclass(frozen=True, slots=True)
class UploadResult:
    registration: DocumentRegistration
    association: AssociationResult


@dataclass(frozen=True, slots=True)
class UploadState:
    document: PersistedDocument | None
    association: CompanyDocumentRef | None


class UploadAssociationError(RuntimeError):
    """Registration finished and association failed or needs reconciliation."""

    def __init__(self, registration: DocumentRegistration, company_id: int, association_error: CompanyDocumentError):
        self.registration = registration
        self.company_id = company_id
        self.association_error = association_error
        super().__init__("The document was registered. Inspect the association outcome before retrying.")


class StructuralLineageError(RuntimeError):
    """The stored predecessor chain cannot be traversed consistently."""


def upload_document(
    source: BinaryIO,
    *,
    company_id: int,
    relationship: AssociationRole,
    display_name: str,
    storage: DocumentStorage,
    session_factory: sessionmaker[Session],
    submitted_locator: str | None = None,
) -> UploadResult:
    """Register the original and link it to an existing company in separate transactions."""
    _check_id(company_id, "Company ID")
    _check_intent(relationship, display_name)
    registration = register_document(
        source, storage=storage, session_factory=session_factory, submitted_locator=submitted_locator,
    )
    try:
        association = associate_document(
            company_id, registration.document.id, relationship=relationship, display_name=display_name,
            storage=storage, session_factory=session_factory,
        )
    except CompanyDocumentError as error:
        raise UploadAssociationError(registration, company_id, error) from None
    return UploadResult(registration, association)


def reconcile_upload(
    managed: ManagedDocument,
    *,
    company_id: int,
    relationship: AssociationRole,
    display_name: str,
    storage: DocumentStorage,
    session_factory: sessionmaker[Session],
    document_id: int | None = None,
) -> UploadState:
    """Check exact persisted intent and managed bytes using a fresh read session."""
    _check_id(company_id, "Company ID")
    _check_intent(relationship, display_name)
    if document_id is not None:
        _check_id(document_id, "Document ID")

    association = None
    with open_session(session_factory) as session:
        document = DocumentRepository(session).get_by_sha256(managed.identity.digest)
        if document_id is not None and (document is None or document.id != document_id):
            raise DocumentMetadataConflict("The expected registered document ID does not match the digest lookup.")
        if document is not None:
            if document.managed != managed:
                raise DocumentMetadataConflict("Registered document metadata differs from the reconciliation reference.")
            association = CompanyDocumentRepository(session).get(company_id, document.id)
            if association is not None and not association.matches_initial_intent(relationship, display_name):
                raise AssociationConflict("The stored association differs from the requested role, label or predecessor.")

    try:
        storage.verify(managed)
    except (StorageError, StorageKeyError, DocumentIdentityError, OSError):
        raise AssociationEvidenceError("The managed original could not be verified during reconciliation.") from None
    return UploadState(document, association)


def inspect_predecessors(
    company_id: int, document_id: int, *, session_factory: sessionmaker[Session],
) -> tuple[CompanyDocumentRef, ...]:
    """Return the starting link followed by its stored predecessors, within one company."""
    _check_id(company_id, "Company ID")
    _check_id(document_id, "Document ID")
    with open_session(session_factory) as session:
        links = {link.document_id: link for link in CompanyDocumentRepository(session).list_for_company(company_id)}

    current = links.get(document_id)
    chain = []
    visited = set()
    while current is not None:
        if current.document_id in visited:
            raise StructuralLineageError("The stored predecessor chain contains a cycle.")
        visited.add(current.document_id)
        chain.append(current)
        predecessor = current.supersedes_document_id
        if predecessor is None:
            break
        current = links.get(predecessor)
        if current is None:
            raise StructuralLineageError("The stored predecessor is missing from the same company scope.")
    return tuple(chain)
