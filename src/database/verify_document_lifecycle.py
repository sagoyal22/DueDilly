"""Verify the synthetic upload lifecycle inside one rollback-only sandbox transaction."""

from io import BytesIO
from pathlib import Path
import os
import stat
import sys

from sqlalchemy import select, update
from sqlalchemy.engine import Connection
from sqlalchemy.orm import sessionmaker

from src.database.company_documents import (
    AssociationConflict, CompanyDocumentRef, CompanyDocumentRepository, CompanyNotFound, CompanyRepository,
    associate_document,
)
from src.database.connection import database_engine, open_session, transaction
from src.database.document_lifecycle import (
    StructuralLineageError, UploadAssociationError, UploadResult, UploadState, inspect_predecessors, reconcile_upload,
    upload_document,
)
from src.database.document_registration import PersistedDocument
from src.database.migration_sandbox import MigrationSandbox, SandboxError, load_migration_sandbox
from src.database.models import Company, CompanyDocument, Document
from src.database.verify_document_registration import (
    VerificationError, _AuthorizationParser, _check_target, _fixture_storage, _require,
    _require_empty_root, _synthetic_fixture, _verify_published,
)
from src.database.verify_integrity import _admit
from src.storage.base import ManagedDocument
from src.storage.local import LocalDocumentStorage

_MISSING_COMPANY = (1 << 63) - 1
_DISPLAY_NAME = "Synthetic report"


def _check_upload(result: UploadResult, managed: ManagedDocument, company_id: int,
                  registration: str, association: str) -> None:
    _require(result.registration.disposition == registration, f"Expected document disposition {registration}.")
    _require(result.association.disposition == association, f"Expected association disposition {association}.")
    link = result.association.association
    _require(result.registration.document.managed == managed
             and (link.company_id, link.document_id) == (company_id, result.registration.document.id)
             and link.matches_initial_intent("issuer", _DISPLAY_NAME),
             "Upload returned unexpected document metadata or association intent.")


def _expect_upload_conflict(upload, *, label: str, **change) -> None:
    try:
        upload(**change)
    except UploadAssociationError as error:
        _require(isinstance(error.association_error, AssociationConflict),
                 f"The conflicting {label} failed for an unexpected reason.")
    else:
        raise VerificationError(f"The conflicting {label} was accepted.")


def _check_partial_error(error: UploadAssociationError, managed: ManagedDocument) -> PersistedDocument:
    _require(error.company_id == _MISSING_COMPANY and isinstance(error.association_error, CompanyNotFound),
             "Partial completion did not identify the missing company.")
    document = error.registration.document
    _require(error.registration.disposition == "created" and document.managed == managed,
             "Partial completion did not retain the expected registered document metadata.")
    return document


def _verify_lineage(connection: Connection, factory, first: CompanyDocumentRef, changed: CompanyDocumentRef,
                    recovered: CompanyDocumentRef) -> None:
    company_id = first.company_id
    _require(inspect_predecessors(_MISSING_COMPANY, first.document_id, session_factory=factory) == (),
             "Expected an empty chain for an absent starting association.")
    _require(inspect_predecessors(company_id, first.document_id, session_factory=factory) == (first,),
             "Expected a single link with no predecessor.")

    # Direct fixture DML exercises existing structural edges. Discard it at this savepoint.
    edges = connection.begin_nested()
    try:
        table = CompanyDocument.__table__
        for successor, predecessor in ((changed, first), (recovered, changed), (first, recovered)):
            result = connection.execute(update(table).where(
                table.c.company_id == company_id, table.c.document_id == successor.document_id,
            ).values(supersedes_document_id=predecessor.document_id))
            _require(result.rowcount == 1, "Expected one synthetic structural edge.")
            if successor == recovered:
                chain = inspect_predecessors(company_id, recovered.document_id, session_factory=factory)
                _require(tuple((link.company_id, link.document_id, link.supersedes_document_id) for link in chain) == (
                    (company_id, recovered.document_id, changed.document_id),
                    (company_id, changed.document_id, first.document_id),
                    (company_id, first.document_id, None),
                ), "The stored same-company predecessor chain differed from the synthetic edges.")
        try:
            inspect_predecessors(company_id, recovered.document_id, session_factory=factory)
        except StructuralLineageError as error:
            _require("cycle" in str(error), "The synthetic cycle failed for an unexpected reason.")
        else:
            raise VerificationError("The synthetic predecessor cycle was accepted.")
    finally:
        edges.rollback()


def _exercise(connection: Connection, storage: LocalDocumentStorage) -> tuple[ManagedDocument, ...]:
    factory = sessionmaker(bind=connection, join_transaction_mode="create_savepoint")
    with transaction(factory) as session:
        companies = CompanyRepository(session)
        first, second = (companies.create(f"Synthetic company {number}") for number in (1, 2))
        _require(first.id != second.id and companies.get_by_id(_MISSING_COMPANY) is None,
                 "Expected distinct synthetic companies and an absent company for the failure case.")

    original_data, original = _synthetic_fixture("Synthetic original")
    changed_data, changed = _synthetic_fixture("Synthetic changed document")
    partial_data, partial = _synthetic_fixture("Synthetic partial completion")
    options = {"storage": storage, "session_factory": factory}

    def upload(data=original_data, company_id=first.id, locator="original.pdf",
               relationship="issuer", display_name=_DISPLAY_NAME):
        return upload_document(BytesIO(data), company_id=company_id, submitted_locator=locator,
                               relationship=relationship, display_name=display_name, **options)

    def reconcile(managed, company_id=first.id, document_id=None, display_name=_DISPLAY_NAME):
        return reconcile_upload(managed, company_id=company_id, document_id=document_id,
                                relationship="issuer", display_name=display_name, **options)

    initial = upload()
    replay = upload(locator="renamed.pdf")
    other = upload(company_id=second.id)
    updated = upload(data=changed_data)
    for result, managed, company_id, registration, association in (
        (initial, original, first.id, "created", "created"),
        (replay, original, first.id, "reused", "reused"),
        (other, original, second.id, "reused", "created"),
        (updated, changed, first.id, "created", "created"),
    ):
        _check_upload(result, managed, company_id, registration, association)
    original_document = initial.registration.document
    _require(replay.registration.document == other.registration.document == original_document
             and replay.association.association == initial.association.association
             and updated.registration.document.id != original_document.id,
             "Replays did not preserve identity or changed bytes reused the original ID.")

    _expect_upload_conflict(upload, label="role", relationship="related")
    _expect_upload_conflict(upload, label="display name", display_name="Conflicting label")
    expected = UploadState(original_document, initial.association.association)
    _require(reconcile(original) == expected, "The conflicts changed the original metadata.")
    upload()  # Discard the service response and use a fresh session for reconciliation.
    _require(reconcile(original, document_id=original_document.id) == expected,
             "Fresh reconciliation did not recover the state after a discarded response.")
    try:
        reconcile(original, display_name="Conflicting label")
    except AssociationConflict:
        pass
    else:
        raise VerificationError("Reconciliation accepted conflicting association intent.")

    try:
        upload(data=partial_data, company_id=_MISSING_COMPANY)
    except UploadAssociationError as error:
        document = _check_partial_error(error, partial)
    else:
        raise VerificationError("Upload unexpectedly linked to the absent company.")
    _require(reconcile(partial, _MISSING_COMPANY, document.id) == UploadState(document, None),
             "Partial completion did not reconcile to a verified document with an absent link.")
    with storage.resolve(partial) as path:
        before = path.stat()
    recovered = associate_document(first.id, document.id, relationship="issuer", display_name=_DISPLAY_NAME, **options)
    _require(recovered.disposition == "created"
             and (recovered.association.company_id, recovered.association.document_id) == (first.id, document.id)
             and recovered.association.matches_initial_intent("issuer", _DISPLAY_NAME),
             "Direct association retry did not create the intended link.")
    with storage.resolve(partial) as path:
        _require(os.path.samestat(before, path.stat()), "Direct association retry changed the managed file.")

    _verify_lineage(connection, factory, initial.association.association, updated.association.association,
                    recovered.association)
    _require(set(connection.execute(select(Company.id)).scalars()) == {first.id, second.id},
             "Expected exactly two company fixtures.")
    _require(set(connection.execute(select(Document.id)).scalars()) == {
        original_document.id, updated.registration.document.id, document.id,
    }, "Expected exactly three document fixtures.")
    with open_session(factory) as session:
        links = CompanyDocumentRepository(session)
        _require(set(links.list_for_company(first.id)) == {
            initial.association.association, updated.association.association, recovered.association,
        } and links.list_for_company(second.id) == [other.association.association],
                 "Expected exactly four unchanged links with null predecessors.")
    _require(len(connection.execute(select(CompanyDocument.company_id)).all()) == 4,
             "Expected exactly four association fixtures.")
    return original, changed, partial


def _verify_files(root: Path, storage: LocalDocumentStorage, documents: tuple[ManagedDocument, ...]) -> None:
    _require(len({document.key for document in documents}) == 3, "Expected three distinct canonical PDF keys.")
    directories: dict[Path, set[str]] = {root: {".staging"}, root / ".staging": set()}
    for document in documents:
        _verify_published(storage, document)
        directory = root
        for part in Path(document.key).parts:
            directories.setdefault(directory, set()).add(part)
            directory /= part
    for directory, names in directories.items():
        info = directory.lstat()
        _require(stat.S_ISDIR(info.st_mode) and not (
            getattr(info, "st_file_attributes", 0) & stat.FILE_ATTRIBUTE_REPARSE_POINT
        ) and {entry.name for entry in directory.iterdir()} == names,
                 "Expected only the three canonical PDFs and an empty staging directory.")


def _verify(sandbox: MigrationSandbox, root: Path, storage: LocalDocumentStorage) -> None:
    _run_rollback(sandbox, root, storage, _exercise, _verify_files)


def _run_rollback(sandbox: MigrationSandbox, root: Path, storage: LocalDocumentStorage, exercise, verify_files) -> None:
    """Run a synthetic storage exercise and check retained artifacts after rollback."""
    with database_engine(sandbox.settings()) as engine, engine.connect() as connection:
        fixtures = connection.begin()
        try:
            _admit(connection, sandbox)
            _require_empty_root(root)
            retained = exercise(connection, storage)
        finally:
            fixtures.rollback()
        confirmation = connection.begin()
        try:
            _admit(connection, sandbox)
            verify_files(root, storage, retained)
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
        print(f"Document lifecycle verification failed. {error}", file=sys.stderr)
    except Exception:
        print("Document lifecycle verification stopped during sandbox, storage or database work.", file=sys.stderr)
    else:
        print("Verified upload, reuse, conflicts, partial completion, reconciliation and structural lineage "
              "with two companies, three documents and four links. Fixtures rolled back. Revision 003 is unchanged, "
              "all 18 application tables are empty and three verified synthetic PDFs were retained.")
        return 0
    return 1


if __name__ == "__main__":
    raise SystemExit(main())
