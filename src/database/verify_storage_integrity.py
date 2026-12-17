"""Verify the managed storage audit against rollback-only synthetic PostgreSQL fixtures."""

from collections import Counter
from io import BytesIO
from pathlib import Path
import sys

from sqlalchemy import select
from sqlalchemy.engine import Connection
from sqlalchemy.orm import sessionmaker

from src.database.company_documents import CompanyDocumentRepository, CompanyRepository
from src.database.connection import open_session, transaction
from src.database.document_lifecycle import UploadState, reconcile_upload, upload_document
from src.database.document_registration import DocumentRepository, register_document
from src.database.integrity_fixtures import TABLES
from src.database.migration_sandbox import SandboxError, load_migration_sandbox
from src.database.verify_document_lifecycle import _run_rollback
from src.database.verify_document_registration import (
    VerificationError, _AuthorizationParser, _check_target, _fixture_storage, _require, _synthetic_fixture,
)
from src.storage.base import ManagedDocument
from src.storage.identity import ContentIdentity, ContentMismatchError, compute_identity, verify_content
from src.storage.local import LocalDocumentStorage
from src.storage.recovery import IntegrityFinding, IntegrityOutcome as Outcome, audit_storage, inspect_document

_HELD_MISSING = "held-recovery-original.pdf"
_HELD_CORRUPT = "held-corrupt-original.pdf"
_STAGED = ".staging/document-synthetic.part"
_CORRUPT_BYTES = b"Intentionally mismatched synthetic content."
_STAGING_BYTES = b"Synthetic interrupted staging artifact."


def _write_fixture(root: Path, relative: str, data: bytes) -> None:
    with (root / relative).open("xb") as fixture:
        fixture.write(data)


def _hold_original(root: Path, storage: LocalDocumentStorage, managed: ManagedDocument, target: str) -> None:
    storage.verify(managed)
    # The guard is closed before the move. Only this runner can write to its private fixture root.
    source = storage._managed_path(managed)
    source.rename(root / target)  # Windows rename fails if the destination already exists.


def _verify_artifacts(root: Path, storage: LocalDocumentStorage, expected: dict[str, ContentIdentity],
                      *, absent: tuple[str, ...] = (), empty_staging: bool = False) -> None:
    directories: dict[tuple[str, ...], set[str]] = {}
    if empty_staging:
        directories = {(): {".staging"}, (".staging",): set()}
    for relative in (*expected, *absent):
        components = Path(relative).parts
        if relative in absent:
            components = components[:-1]
            directories.setdefault(components, set())
        for index, component in enumerate(components):
            directories.setdefault(components[:index], set()).add(component)
    for parts, entries in directories.items():
        directory = storage._directory(list(parts))
        _require({entry.name for entry in directory.iterdir()} == entries,
                 "Unexpected entries in the synthetic fixture inventory.")
    for relative, identity in expected.items():
        with storage._open_checked(root / relative) as stream:
            verify_content(stream, identity)


def _check_inventory(storage, factory, expected: tuple[IntegrityFinding, ...]) -> None:
    audit = audit_storage(storage=storage, session_factory=factory)
    _require(audit.complete, "Synthetic storage audit was incomplete.")
    _require(Counter(audit.findings) == Counter(expected),
             "Storage audit returned unexpected synthetic findings.")


def _check_document(document, storage, expected: Outcome) -> IntegrityFinding:
    managed = document.managed
    finding = IntegrityFinding(expected, "document", document.id, managed.identity.sha256_hex, managed.key)
    _require(inspect_document(document, storage=storage) == finding,
             f"Individual integrity inspection did not report {expected.value}.")
    return finding


def _snapshot(connection: Connection) -> dict:
    return {name: connection.execute(select(table).order_by(*table.primary_key.columns)).all()
            for name, table in TABLES.items()}


def _exercise(connection: Connection, storage: LocalDocumentStorage, root: Path) -> dict[str, ContentIdentity]:
    factory = sessionmaker(bind=connection, join_transaction_mode="create_savepoint")
    options = {"storage": storage, "session_factory": factory}
    with transaction(factory) as session:
        company = CompanyRepository(session).create("Synthetic integrity company")
    intent = {"company_id": company.id, "relationship": "issuer", "display_name": "Synthetic integrity report"}
    data, healthy = _synthetic_fixture("End-to-end registered PDF")
    first = upload_document(BytesIO(data), **intent, **options)
    replay = upload_document(BytesIO(data), **intent, **options)
    document = first.registration.document
    link = first.association.association
    _require((first.registration.disposition, first.association.disposition,
              replay.registration.disposition, replay.association.disposition) == ("created", "created", "reused", "reused")
             and replay.registration.document == document and replay.association.association == link
             and document.managed == healthy and (link.company_id, link.document_id) == (company.id, document.id)
             and link.matches_initial_intent("issuer", intent["display_name"]),
             "Initial upload or exact replay did not preserve the expected identity and link.")
    with open_session(factory) as session:
        _require(DocumentRepository(session).get_by_id(document.id) == document
                 and CompanyDocumentRepository(session).get(company.id, document.id) == link,
                 "Repository lookup differed from the upload.")
    _require(reconcile_upload(healthy, document_id=document.id, **intent, **options) == UploadState(document, link),
             "Fresh reconciliation differed from the upload.")

    missing_bytes, missing = _synthetic_fixture("End-to-end recovery PDF")
    corrupt_bytes, corrupt = _synthetic_fixture("End-to-end mismatch PDF")
    recoverable = register_document(BytesIO(missing_bytes), **options).document
    mismatched = register_document(BytesIO(corrupt_bytes), **options).document
    _require(recoverable.managed == missing and mismatched.managed == corrupt,
             "Registered integrity fixtures differed from the expected identities.")
    _hold_original(root, storage, missing, _HELD_MISSING)
    _hold_original(root, storage, corrupt, _HELD_CORRUPT)
    _write_fixture(root, corrupt.key, _CORRUPT_BYTES)
    _write_fixture(root, _STAGED, _STAGING_BYTES)

    candidate_bytes, candidate = _synthetic_fixture("End-to-end unregistered PDF")
    with storage.stage(BytesIO(candidate_bytes)) as staged:
        _require(storage.publish(staged).document == candidate, "Unregistered fixture publication differed.")

    artifacts = {
        healthy.key: healthy.identity, candidate.key: candidate.identity,
        _HELD_MISSING: missing.identity, _HELD_CORRUPT: corrupt.identity,
        corrupt.key: compute_identity(BytesIO(_CORRUPT_BYTES)), _STAGED: compute_identity(BytesIO(_STAGING_BYTES)),
    }
    _verify_artifacts(root, storage, artifacts, absent=(missing.key,))
    tables = _snapshot(connection)
    _require({name: len(rows) for name, rows in tables.items() if rows} == {
        "companies": 1, "documents": 3, "company_documents": 1,
    }, "Expected one company, three documents, one link and no other application rows.")
    healthy_finding = _check_document(document, storage, Outcome.HEALTHY)
    missing_finding = _check_document(recoverable, storage, Outcome.MISSING)
    mismatch_finding = _check_document(mismatched, storage, Outcome.DIGEST_AND_LENGTH_MISMATCH)
    inventory = (
        healthy_finding, mismatch_finding,
        IntegrityFinding(Outcome.POTENTIAL_ORPHAN, "sha256", digest=candidate.identity.sha256_hex, key=candidate.key),
        IntegrityFinding(Outcome.STAGING_ARTIFACT, ".staging"),
        IntegrityFinding(Outcome.UNEXPECTED_PATH, "root"), IntegrityFinding(Outcome.UNEXPECTED_PATH, "root"),
    )
    _check_inventory(storage, factory, (*inventory, missing_finding))
    _verify_artifacts(root, storage, artifacts, absent=(missing.key,))
    _require(_snapshot(connection) == tables, "Read-only inspection changed database fixture rows.")

    recovered = register_document(BytesIO(missing_bytes), **options)
    _require(recovered.document == recoverable and recovered.disposition == "reused",
             "Exact resubmission did not restore the original registered identity.")
    try:
        register_document(BytesIO(corrupt_bytes), **options)
    except ContentMismatchError:
        pass
    else:
        raise VerificationError("Registration unexpectedly accepted existing mismatched content.")
    artifacts[missing.key] = missing.identity
    _check_inventory(storage, factory, (*inventory, _check_document(recoverable, storage, Outcome.HEALTHY)))
    _require(_snapshot(connection) == tables, "Recovery or inspection changed database fixture rows.")
    return artifacts


def main(argv: list[str] | None = None) -> int:
    parser = _AuthorizationParser(description=__doc__, allow_abbrev=False)
    parser.add_argument("--allow-rollback-fixture-writes", action="store_true", required=True)
    parser.parse_args(argv)
    try:
        sandbox = load_migration_sandbox()
        _check_target(sandbox, committed=False)
        root, storage = _fixture_storage()
        _run_rollback(sandbox, root, storage, lambda connection, adapter: _exercise(connection, adapter, root),
                      _verify_artifacts)
    except (VerificationError, SandboxError) as error:
        print(f"Storage integrity verification failed. {error}", file=sys.stderr)
    except Exception:
        print("Storage integrity verification stopped during sandbox, storage or database work.", file=sys.stderr)
    else:
        print("Verified managed upload, integrity inventory and exact recovery. Fixtures rolled back. "
              "Revision 003 is unchanged and all 18 application tables are empty. Seven synthetic artifacts retained.")
        return 0
    return 1


if __name__ == "__main__":
    raise SystemExit(main())
