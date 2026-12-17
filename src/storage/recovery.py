"""Read-only inspection of registered originals and bounded local NTFS inventory."""

from collections import Counter
from dataclasses import dataclass
from enum import Enum
import os
import re
import stat

from sqlalchemy import select
from sqlalchemy.orm import Session, sessionmaker

from src.database.connection import DatabaseConnectionError, DatabaseSessionError, open_session
from src.database.document_registration import PersistedDocument
from src.database.models import Document
from src.storage.base import ManagedDocument, StorageError, UnsafeStoragePathError, UnsupportedStorageError
from src.storage.identity import (
    ContentIdentity, ContentMismatchError, DocumentIdentityError, StorageKeyError,
    digest_from_storage_key, storage_key,
)
from src.storage.local import LocalDocumentStorage, _reparse


class IntegrityOutcome(str, Enum):
    HEALTHY = "healthy"
    MISSING = "missing"
    DIGEST_MISMATCH = "digest_mismatch"
    LENGTH_MISMATCH = "length_mismatch"
    DIGEST_AND_LENGTH_MISMATCH = "digest_and_length_mismatch"
    INVALID_METADATA = "invalid_metadata"
    UNSUPPORTED_BACKEND = "unsupported_backend"
    UNSAFE_OBJECT = "unsafe_object"
    ACCESS_FAILURE = "access_failure"
    POTENTIAL_ORPHAN = "potential_orphan"
    UNEXPECTED_PATH = "unexpected_path"
    STAGING_ARTIFACT = "staging_artifact"


class AuditIssue(str, Enum):
    DATABASE_READ_FAILED = "database_read_failed"
    DOCUMENT_LIMIT = "document_limit"
    FILESYSTEM_TRAVERSAL_FAILED = "filesystem_traversal_failed"
    ENTRY_LIMIT = "entry_limit"
    DOCUMENT_ACCESS_FAILED = "document_access_failed"


_RECOVERY = {
    IntegrityOutcome.HEALTHY: "none",
    IntegrityOutcome.MISSING: "resubmit_exact_original",
    IntegrityOutcome.DIGEST_MISMATCH: "preserve_for_authorized_repair",
    IntegrityOutcome.LENGTH_MISMATCH: "preserve_for_authorized_repair",
    IntegrityOutcome.DIGEST_AND_LENGTH_MISMATCH: "preserve_for_authorized_repair",
    IntegrityOutcome.INVALID_METADATA: "investigate_metadata",
    IntegrityOutcome.UNSUPPORTED_BACKEND: "check_backend_configuration",
    IntegrityOutcome.UNSAFE_OBJECT: "investigate_filesystem_safety",
    IntegrityOutcome.ACCESS_FAILURE: "investigate_access",
    IntegrityOutcome.POTENTIAL_ORPHAN: "reconcile_in_fresh_session",
    IntegrityOutcome.UNEXPECTED_PATH: "inspect_path_without_mutation",
    IntegrityOutcome.STAGING_ARTIFACT: "inspect_publication_state",
}


@dataclass(frozen=True, slots=True)
class IntegrityFinding:
    outcome: IntegrityOutcome
    scope: str
    document_id: int | None = None
    digest: str | None = None
    key: str | None = None

    @property
    def recovery(self) -> str:
        return _RECOVERY[self.outcome]


@dataclass(frozen=True, slots=True)
class StorageAudit:
    findings: tuple[IntegrityFinding, ...]
    issues: tuple[AuditIssue, ...]

    @property
    def complete(self) -> bool:
        return not self.issues

    @property
    def counts(self) -> dict[IntegrityOutcome, int]:
        return dict(Counter(finding.outcome for finding in self.findings))


def inspect_document(document: PersistedDocument, *, storage: LocalDocumentStorage) -> IntegrityFinding:
    """Verify registered metadata and managed bytes without reparsing the PDF."""
    managed = document.managed
    if not isinstance(managed, ManagedDocument) or not isinstance(managed.identity, ContentIdentity):
        return IntegrityFinding(IntegrityOutcome.INVALID_METADATA, "document", document.id)
    digest = key = None
    try:
        identity = ContentIdentity(managed.identity.sha256_hex, managed.identity.byte_length)
        digest = identity.sha256_hex
        if digest_from_storage_key(managed.key) != digest:
            raise StorageKeyError("Managed locator disagrees with the registered digest.")
        key = managed.key
    except (DocumentIdentityError, StorageKeyError):
        outcome = IntegrityOutcome.INVALID_METADATA
    else:
        outcome = _inspect_bytes(storage, managed)
    return IntegrityFinding(outcome, "document", document.id, digest, key)


def _inspect_bytes(storage: LocalDocumentStorage, managed: ManagedDocument) -> IntegrityOutcome:
    if managed.backend != "local":
        return IntegrityOutcome.UNSUPPORTED_BACKEND
    try:
        storage._directory([])
        try:
            storage.verify(managed)
        except FileNotFoundError:
            # A missing or unavailable root is an access failure, not evidence of an absent PDF.
            storage._directory([])
            return IntegrityOutcome.MISSING
    except ContentMismatchError as error:
        if error.digest_mismatch and error.length_mismatch:
            return IntegrityOutcome.DIGEST_AND_LENGTH_MISMATCH
        return IntegrityOutcome.DIGEST_MISMATCH if error.digest_mismatch else IntegrityOutcome.LENGTH_MISMATCH
    except (UnsafeStoragePathError, UnsupportedStorageError):
        return IntegrityOutcome.UNSAFE_OBJECT
    except (OSError, StorageError):
        return IntegrityOutcome.ACCESS_FAILURE
    return IntegrityOutcome.HEALTHY


_HEX_PAIR = re.compile(r"[0-9a-f]{2}")


class _EntryLimit(Exception):
    pass


def _scan(storage: LocalDocumentStorage, max_entries: int) -> tuple[set[str], list[IntegrityFinding], list[AuditIssue]]:
    keys: set[str] = set()
    findings: list[IntegrityFinding] = []
    issues: list[AuditIssue] = []
    remaining = max_entries

    def walk(parts: tuple[str, ...]) -> None:
        nonlocal remaining
        scope = parts[0] if parts else "root"
        try:
            directory = storage._directory(list(parts))
            with os.scandir(directory) as entries:
                for entry in entries:
                    if not remaining:
                        raise _EntryLimit
                    remaining -= 1
                    item = (*parts, entry.name)
                    relative = "/".join(item)
                    try:
                        info = (directory / entry.name).lstat()
                        storage._check_volume(info)
                        if _reparse(info) or (stat.S_ISREG(info.st_mode) and info.st_nlink != 1):
                            raise UnsafeStoragePathError("Unsafe inventory entry.")
                    except (UnsafeStoragePathError, UnsupportedStorageError):
                        digest = _canonical_digest(relative)
                        findings.append(IntegrityFinding(
                            IntegrityOutcome.UNSAFE_OBJECT, scope, digest=digest,
                            key=relative if digest is not None else None,
                        ))
                        issues.append(AuditIssue.FILESYSTEM_TRAVERSAL_FAILED)
                        continue
                    if stat.S_ISDIR(info.st_mode) and (
                        (not parts and entry.name in {"sha256", ".staging"})
                        or (scope == "sha256" and len(parts) < 3 and _HEX_PAIR.fullmatch(entry.name))
                    ):
                        walk(item)
                    elif scope == ".staging" and stat.S_ISREG(info.st_mode):
                        findings.append(IntegrityFinding(IntegrityOutcome.STAGING_ARTIFACT, scope))
                    elif scope == "sha256" and stat.S_ISREG(info.st_mode) and _canonical_digest(relative) is not None:
                        keys.add(relative)
                    else:
                        findings.append(IntegrityFinding(IntegrityOutcome.UNEXPECTED_PATH, scope))
        except (UnsafeStoragePathError, UnsupportedStorageError):
            findings.append(IntegrityFinding(IntegrityOutcome.UNSAFE_OBJECT, scope))
            issues.append(AuditIssue.FILESYSTEM_TRAVERSAL_FAILED)
        except (OSError, StorageError):
            findings.append(IntegrityFinding(IntegrityOutcome.ACCESS_FAILURE, scope))
            issues.append(AuditIssue.FILESYSTEM_TRAVERSAL_FAILED)

    try:
        walk(())
    except _EntryLimit:
        issues.append(AuditIssue.ENTRY_LIMIT)
    return keys, findings, issues


def _canonical_digest(key: str) -> str | None:
    try:
        return digest_from_storage_key(key)
    except StorageKeyError:
        return None


def audit_storage(
    *, storage: LocalDocumentStorage, session_factory: sessionmaker[Session],
    max_documents: int = 10_000, max_entries: int = 50_000,
) -> StorageAudit:
    """Compare a bounded local namespace scan with one database statement."""
    if type(max_documents) is not int or not 1 <= max_documents <= 100_000:
        raise ValueError("Document limit must be an integer from 1 to 100000.")
    if type(max_entries) is not int or not 1 <= max_entries <= 500_000:
        raise ValueError("Entry limit must be an integer from 1 to 500000.")
    keys, findings, issues = _scan(storage, max_entries)
    try:
        with open_session(session_factory) as session:
            rows = session.execute(
                select(Document.id, Document.content_sha256, Document.byte_length, Document.storage_backend,
                       Document.storage_key).order_by(Document.id).limit(max_documents + 1)
            ).all()
    except (DatabaseConnectionError, DatabaseSessionError):
        return StorageAudit(tuple(findings), tuple(dict.fromkeys([*issues, AuditIssue.DATABASE_READ_FAILED])))
    if len(rows) > max_documents:
        issues.append(AuditIssue.DOCUMENT_LIMIT)
    if issues:
        return StorageAudit(tuple(findings), tuple(dict.fromkeys(issues)))

    referenced: set[str] = set()
    for document_id, raw_digest, length, backend, key in rows:
        canonical_digest = _canonical_digest(key)
        if backend == "local" and canonical_digest is not None:
            referenced.add(key)
        if isinstance(raw_digest, bytes) and len(raw_digest) == 32:
            # A conflicting locator or invalid length still has a registered digest.
            referenced.add(storage_key(raw_digest.hex()))
        try:
            identity = ContentIdentity.from_digest(raw_digest, length)
        except DocumentIdentityError:
            findings.append(IntegrityFinding(IntegrityOutcome.INVALID_METADATA, "document", document_id))
            continue
        finding = inspect_document(PersistedDocument(document_id, ManagedDocument(backend, key, identity)),
                                   storage=storage)
        findings.append(finding)
        if finding.outcome in (IntegrityOutcome.ACCESS_FAILURE, IntegrityOutcome.UNSAFE_OBJECT):
            issues.append(AuditIssue.DOCUMENT_ACCESS_FAILED)

    if issues:
        findings = [finding for finding in findings if finding.outcome != IntegrityOutcome.HEALTHY]
    else:
        findings.extend(
            IntegrityFinding(IntegrityOutcome.POTENTIAL_ORPHAN, "sha256", digest=_canonical_digest(key), key=key)
            for key in sorted(keys - referenced)
        )
    return StorageAudit(tuple(findings), tuple(dict.fromkeys(issues)))
