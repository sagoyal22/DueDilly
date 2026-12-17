"""Persist internal companies and explicit links to registered documents."""

from dataclasses import dataclass
from datetime import datetime
from typing import Literal, cast

from sqlalchemy import insert, select
from sqlalchemy.dialects.postgresql import insert as pg_insert
from sqlalchemy.engine import Connection
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session, sessionmaker

from src.database.connection import DatabaseConnectionError, DatabaseSessionError, open_session, transaction
from src.database.document_registration import DocumentRepository, PersistedDocument
from src.database.models import Company, CompanyDocument
from src.storage.base import DocumentStorage, StorageError
from src.storage.identity import DocumentIdentityError, StorageKeyError

AssociationRole = Literal["issuer", "related"]


class CompanyDocumentError(RuntimeError):
    """A credential-safe failure at the company-document boundary."""


class CompanyNotFound(CompanyDocumentError):
    """The requested internal company does not exist."""


class DocumentNotFound(CompanyDocumentError):
    """The requested registered document does not exist."""


class AssociationConflict(CompanyDocumentError):
    """An existing link differs from the requested immutable association."""


class AssociationEvidenceError(CompanyDocumentError):
    """Guarded access to the registered managed original failed."""


class AssociationDatabaseError(CompanyDocumentError):
    """The database could not complete the association operation."""


class AssociationCommitUncertain(CompanyDocumentError):
    """The write result was obtained but transaction finalization failed."""

    def __init__(self, association: "CompanyDocumentRef") -> None:
        self.association = association
        super().__init__("Association commit is uncertain. Recheck the company and document IDs in a fresh session.")


@dataclass(frozen=True, slots=True)
class CompanyRef:
    id: int
    legal_name: str
    created_at: datetime


@dataclass(frozen=True, slots=True)
class CompanyDocumentRef:
    company_id: int
    document_id: int
    relationship: AssociationRole
    display_name: str
    supersedes_document_id: int | None
    linked_at: datetime

    def matches_initial_intent(self, relationship: AssociationRole, display_name: str) -> bool:
        """Compare the immutable fields of a link without a predecessor request."""
        return (self.relationship, self.display_name, self.supersedes_document_id) == (relationship, display_name, None)


@dataclass(frozen=True, slots=True)
class AssociationResult:
    association: CompanyDocumentRef
    disposition: Literal["created", "reused"]


def _check_id(value: int, label: str) -> None:
    if type(value) is not int or not 1 <= value < (1 << 63):
        raise ValueError(f"{label} must be a positive PostgreSQL bigint ID.")


def _check_text(value: str, label: str) -> None:
    if isinstance(value, str) and value.strip() and "\x00" not in value:
        try:
            value.encode("utf-8")
        except UnicodeEncodeError:
            pass
        else:
            return
    raise ValueError(f"{label} must be nonblank, valid Unicode text without NUL characters.")


def _check_intent(relationship: AssociationRole, display_name: str) -> None:
    if relationship not in ("issuer", "related"):
        raise ValueError("Relationship must be issuer or related.")
    _check_text(display_name, "Display name")


def _write_connection(session: Session) -> Connection:
    if not session.in_transaction():
        raise AssociationDatabaseError("Company and association writes require an explicit transaction.")
    connection = session.connection()
    if connection.dialect.name != "postgresql" or connection.connection.driver_connection.autocommit:
        raise AssociationDatabaseError("Company and association writes require PostgreSQL with autocommit disabled.")
    return connection


def _company(row: Company) -> CompanyRef:
    return CompanyRef(row.id, row.legal_name, row.created_at)


def _association(row: CompanyDocument) -> CompanyDocumentRef:
    return CompanyDocumentRef(
        row.company_id, row.document_id, cast(AssociationRole, row.relationship), row.display_name,
        row.supersedes_document_id, row.linked_at,
    )


class CompanyRepository:
    """Internal catalog operations within a caller-owned session."""

    def __init__(self, session: Session) -> None:
        self._session = session

    def create(self, legal_name: str) -> CompanyRef:
        """Insert a new internal record even when the same legal name already exists."""
        _check_text(legal_name, "Legal name")
        _write_connection(self._session)
        row = self._session.execute(insert(Company).values(legal_name=legal_name).returning(Company)).scalar_one()
        return _company(row)

    def get_by_id(self, company_id: int) -> CompanyRef | None:
        _check_id(company_id, "Company ID")
        row = self._session.get(Company, company_id)
        return None if row is None else _company(row)

    def find_by_legal_name(self, legal_name: str) -> list[CompanyRef]:
        """Return all exact-name matches, ordered by internal ID."""
        _check_text(legal_name, "Legal name")
        statement = select(Company).where(Company.legal_name == legal_name).order_by(Company.id)
        return [_company(row) for row in self._session.scalars(statement)]


class CompanyDocumentRepository:
    """Association writes require caller-owned transactions and verified managed access."""

    def __init__(self, session: Session) -> None:
        self._session = session

    def get(self, company_id: int, document_id: int) -> CompanyDocumentRef | None:
        _check_id(company_id, "Company ID")
        _check_id(document_id, "Document ID")
        row = self._session.get(CompanyDocument, (company_id, document_id))
        return None if row is None else _association(row)

    def list_for_company(self, company_id: int) -> list[CompanyDocumentRef]:
        _check_id(company_id, "Company ID")
        statement = select(CompanyDocument).where(CompanyDocument.company_id == company_id)
        return [_association(row) for row in self._session.scalars(statement.order_by(CompanyDocument.document_id))]

    def list_for_document(self, document_id: int) -> list[CompanyDocumentRef]:
        _check_id(document_id, "Document ID")
        statement = select(CompanyDocument).where(CompanyDocument.document_id == document_id)
        return [_association(row) for row in self._session.scalars(statement.order_by(CompanyDocument.company_id))]

    def associate_verified(
        self, company_id: int, document: PersistedDocument, *, relationship: AssociationRole, display_name: str,
    ) -> AssociationResult:
        """Link an existing document held under verified access through the caller's commit."""
        _check_id(company_id, "Company ID")
        _check_id(document.id, "Document ID")
        _check_intent(relationship, display_name)
        if _write_connection(self._session).get_isolation_level() != "READ COMMITTED":
            raise AssociationDatabaseError("Association creation requires PostgreSQL READ COMMITTED isolation.")
        current = DocumentRepository(self._session).get_by_id(document.id)
        if current is None:
            raise DocumentNotFound("Registered document does not exist.")
        if current != document:
            raise AssociationEvidenceError("Registered metadata differs from the verified managed reference.")

        statement = (
            pg_insert(CompanyDocument)
            .values(company_id=company_id, document_id=document.id, relationship=relationship,
                    display_name=display_name, supersedes_document_id=None)
            .on_conflict_do_nothing(index_elements=[CompanyDocument.company_id, CompanyDocument.document_id])
            .returning(CompanyDocument)
        )
        try:
            row = self._session.execute(statement).scalar_one_or_none()
        except IntegrityError as error:
            diagnostic = getattr(error.orig, "diag", None)
            constraint = getattr(diagnostic, "constraint_name", None)
            if getattr(error.orig, "sqlstate", None) != "23503" or constraint not in (
                "fk_company_documents_company", "fk_company_documents_document",
            ):
                raise
        else:
            if row is not None:
                return AssociationResult(_association(row), "created")

            # A fresh statement can see the concurrent winner under READ COMMITTED.
            lookup = select(CompanyDocument).where(
                CompanyDocument.company_id == company_id, CompanyDocument.document_id == document.id,
            ).execution_options(populate_existing=True)
            row = self._session.execute(lookup).scalar_one_or_none()
            existing = None if row is None else _association(row)
            if existing is None or not existing.matches_initial_intent(relationship, display_name):
                raise AssociationConflict("The stored association differs from the requested role, label or predecessor.")
            return AssociationResult(existing, "reused")

        if constraint == "fk_company_documents_company":
            raise CompanyNotFound("Internal company does not exist.")
        raise DocumentNotFound("Registered document does not exist.")


def associate_document(
    company_id: int,
    document_id: int,
    *,
    relationship: AssociationRole,
    display_name: str,
    storage: DocumentStorage,
    session_factory: sessionmaker[Session],
) -> AssociationResult:
    """Verify the registered original, then own the association transaction."""
    _check_id(company_id, "Company ID")
    _check_id(document_id, "Document ID")
    _check_intent(relationship, display_name)
    result = None
    committed = False
    try:
        with open_session(session_factory) as session:
            document = DocumentRepository(session).get_by_id(document_id)
        if document is None:
            raise DocumentNotFound("Registered document does not exist.")

        # Full-content verification happens after the read session closes and before the write begins.
        with storage.open_verified(document.managed):
            with transaction(session_factory) as session:
                result = CompanyDocumentRepository(session).associate_verified(
                    company_id, document, relationship=relationship, display_name=display_name,
                )
            committed = True
        return result
    except (DatabaseConnectionError, DatabaseSessionError):
        if result is not None:
            raise AssociationCommitUncertain(result.association) from None
        raise AssociationDatabaseError("Company-document association could not be written.") from None
    except (StorageError, StorageKeyError, DocumentIdentityError, OSError):
        if committed:
            raise AssociationEvidenceError("Association committed, but releasing guarded access failed.") from None
        raise AssociationEvidenceError("Registered managed content could not be verified and held open.") from None
