"""Verify synthetic company-document links on the existing rollback-only sandbox."""

from io import BytesIO
from pathlib import Path
import sys

from sqlalchemy import select
from sqlalchemy.engine import Connection
from sqlalchemy.orm import sessionmaker

from src.database.company_documents import AssociationConflict, CompanyDocumentRepository, CompanyRepository, associate_document
from src.database.connection import database_engine, open_session, transaction
from src.database.document_registration import register_document
from src.database.integrity_fixtures import Rejection
from src.database.migration_sandbox import MigrationSandbox, SandboxError, load_migration_sandbox
from src.database.models import CompanyDocument, Document
from src.database.verify_document_registration import (
    VerificationError, _AuthorizationParser, _check_target, _fixture_storage, _require,
    _require_empty_root, _synthetic_fixture, _verify_single_file,
)
from src.database.verify_integrity import _admit, verify_rejection
from src.storage.base import ManagedDocument
from src.storage.local import LocalDocumentStorage


def _exercise(connection: Connection, storage: LocalDocumentStorage, data: bytes, managed: ManagedDocument) -> None:
    factory = sessionmaker(bind=connection, join_transaction_mode="create_savepoint")
    name = "Synthetic Company"
    with transaction(factory) as session:
        companies = CompanyRepository(session)
        first, second = companies.create(name), companies.create(name)
        _require(first.id != second.id, "Identical legal names did not produce separate internal companies.")
    document = register_document(BytesIO(data), storage=storage, session_factory=factory).document
    _require(document.managed == managed, "Registered document differs from the synthetic fixture.")

    def link(company_id, relationship="issuer"):
        return associate_document(company_id, document.id, relationship=relationship, display_name="Synthetic report",
                                  storage=storage, session_factory=factory)

    first_link = link(first.id)
    repeated = link(first.id)
    second_link = link(second.id, "related")
    _require(first_link.disposition == second_link.disposition == "created" and repeated.disposition == "reused"
             and first_link.association == repeated.association, "Association creation or replay differed.")
    _require(first_link.association.supersedes_document_id is None and second_link.association.supersedes_document_id is None,
             "An association unexpectedly designated a predecessor.")
    try:
        link(first.id, "related")
    except AssociationConflict:
        pass
    else:
        raise VerificationError("Conflicting association role was unexpectedly accepted.")

    with open_session(factory) as session:
        companies = CompanyRepository(session)
        _require(companies.get_by_id(first.id) == first and companies.find_by_legal_name(name) == [first, second],
                 "Company retrieval differed from the inserted records.")
        links = CompanyDocumentRepository(session)
        _require(links.get(first.id, document.id) == first_link.association
                 and links.list_for_company(first.id) == [first_link.association]
                 and links.list_for_document(document.id) == [first_link.association, second_link.association],
                 "Association retrieval differed from the inserted links.")
    _require(connection.execute(select(Document.id)).scalars().all() == [document.id],
             "Expected exactly one global document row for both company links.")

    table = CompanyDocument.__table__
    for label, company_id, document_id, sqlstate, constraint in (
        ("Duplicate association", first.id, document.id, "23505", "pk_company_documents"),
        ("Missing company", -1, document.id, "23503", "fk_company_documents_company"),
        ("Missing document", first.id, -1, "23503", "fk_company_documents_document"),
    ):
        probe = table.insert().values(company_id=company_id, document_id=document_id,
                                      relationship="issuer", display_name="Synthetic constraint probe")
        verify_rejection(connection, Rejection(label, probe, sqlstate, constraint))


def _verify(sandbox: MigrationSandbox, root: Path, storage: LocalDocumentStorage) -> None:
    data, managed = _synthetic_fixture()
    with database_engine(sandbox.settings()) as engine, engine.connect() as connection:
        fixtures = connection.begin()
        try:
            _admit(connection, sandbox)
            _require_empty_root(root)
            _exercise(connection, storage, data, managed)
        finally:
            fixtures.rollback()
        confirmation = connection.begin()
        try:
            _admit(connection, sandbox)
            _verify_single_file(root, storage, managed)
        finally:
            confirmation.rollback()


def main(argv: list[str] | None = None) -> int:
    parser = _AuthorizationParser(description=__doc__, allow_abbrev=False)
    parser.add_argument("--allow-rollback-fixture-writes", action="store_true", required=True)
    parser.parse_args(argv)
    try:
        sandbox = load_migration_sandbox()
        _check_target(sandbox, committed=False)
        root, storage = _fixture_storage()
        _verify(sandbox, root, storage)
    except (VerificationError, SandboxError) as error:
        print(f"Company-document verification failed. {error}", file=sys.stderr)
    except Exception:
        print("Company-document verification stopped during sandbox, storage or database work.", file=sys.stderr)
    else:
        print("Verified companies, association reuse, conflict rejection and PostgreSQL constraints. Fixtures rolled "
              "back. Revision 003 is unchanged, all 18 application tables are empty and one synthetic PDF was retained.")
        return 0
    return 1


if __name__ == "__main__":
    raise SystemExit(main())
