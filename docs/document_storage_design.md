# Task 7.5.1 · Managed document storage design

**Finalized architecture · Task 7.5.1.** The single-user MVP uses immutable, content-addressed local storage on Windows NTFS. Stream each submission into private staging, publish with a same-volume no-overwrite rename, and verify the published bytes before committing PostgreSQL metadata. The storage boundary handles bytes and verified references. Financial interpretation, account mapping, company identity, and approval remain outside it. A private S3 adapter is deferred. The existing PostgreSQL schema and ingestion contracts are preserved. [Database design](database_design.md) · [Schema review](database_schema_review.md) · [Migration revisions](database_migrations.md) · [Integrity verification](database_integrity_verification.md)

## Existing architecture audit

| Existing component | Reuse and confirmed gap |
|---|---|
| `src/ingestion/pdf_loader.py` | `load_pdf()` reads the whole file into memory, parses that byte buffer and hashes the same buffer with SHA-256. Reuse the lowercase hex `PDFDocument.file_id`, PDF validity and encryption/repair checks, page text and one-based numbering. The parser currently buffers the PDF. Bounded storage I/O alone will not make extraction bounded-memory. |
| `src/ingestion/pipeline.py` and `table_extractor.py` | Reuse the existing stage orchestration and provenance. The table extractor opens `PDFDocument.source_path` again with pdfplumber and PyMuPDF. If the submission changes between reads, geometry can come from bytes other than those originally hashed. Current ingestion serializes both the outer and nested source paths. |
| `src/database/models/documents.py` and revision `001` | Reuse the unique `documents.content_sha256` (32-byte `bytea`), positive `byte_length`, and unique `(storage_backend,storage_key)`. Use the existing company-document pair key and same-company predecessor FK. Neither schema key establishes issuer authority. |
| `src/database/models/ingestion.py` and revision `001` | Reuse `ingestion_runs.document_id`, attempt `source_locator`, request UUID/fingerprint and structured diagnostics. Preserve the distinction between a nullable document link for a failed load and a valid registered document. |
| `src/database/config.py` and `connection.py` | Reuse explicit target selection and the existing engine/session transaction boundary. Storage-root configuration should be independent of connection settings and loaded explicitly. |
| Existing fixtures and tests | `test_pdf_loader.py` already verifies byte-derived identity across renamed PDFs and PDF rejection rules. `test_pipeline.py` checks serialized identity and partial outcomes. Extraction tests cover original geometry, continuation and source evidence. Database model and integrity tests establish the current schema constraints. Add small synthetic fixtures for storage failures and races. |

The repository's other SHA-256 calls identify validation findings, output names or request material. They cannot substitute for hashing the original PDF bytes. The existing `.gitignore` covers `instance/`, raw input and generated outputs. It does not cover an arbitrary `data/managed/` root. [Known limitations](known_limitations.md) · [Future improvements](future_improvements.md)

## Identity and ownership

| Identity | Contract |
|---|---|
| Uploaded filename | User-supplied display information. Sanitize for display and diagnostics. It can differ between attempts and never determines a managed path, issuer, revision or document ID. |
| Submitted source locator | Original input location or opaque upload reference, stored as sanitized attempt provenance. Strip URI credentials, signed query strings and sensitive diagnostics. It may stop resolving after registration. |
| Content identity | SHA-256 over the original octets, with exact positive byte length checked separately. Use the existing lowercase 64-character hex at Python and serialized boundaries and convert to 32 bytes for PostgreSQL. A same-digest length or verification mismatch is an integrity incident. |
| Database document ID | Generated `documents.id` for one global content identity, independent of company or backend. Identical bytes reuse the same row across filenames and attempts. Changed bytes receive a separate identity regardless of filename. |
| Backend and key | Locator for the durable copy. `storage_backend` selects the adapter and `storage_key` is a relative canonical key. Neither records a local absolute path, bucket URL or expiring URL. |
| Company-document association | Explicit link to an existing company under the current composite key. Display name and relationship are caller intent. Verified reporting-company identity is a separate evidence decision. |
| Report revision | Explicit reviewed predecessor link for the same company, supported by evidence such as a reviewed issuer correction or authoritative filing record. Different hashes, filenames, upload dates, fiscal periods and comparative discrepancies are insufficient evidence of supersession. Preserve every prior original and document row. Linking reports confers no automatic company verification, source preference or financial approval. |
| Ingestion attempt | A new intentional extraction has its own ingestion run and request UUID. A retry reuses the request UUID and checks its fingerprint. Existing Python `IngestionResult.document_id` denotes a content hash. The identically named database FK denotes `documents.id`. |

## Storage and registration contracts

Tasks 7.5.2 through 7.5.5 implement content identity, local staging and publication, verified access, global document registration and company-document association persistence. Managed ingestion integration remains a design contract. The frozen `ContentIdentity(sha256_hex: str, byte_length: int)` carries verification facts before a database row exists. Its digest is the existing `file_id` value. A managed reference carries that identity with the existing backend and key fields. [Document registration](document_registration.md) · [Company-document associations](company_document_associations.md)

| Operation | Input → output and guarantees | Owner and failures |
|---|---|---|
| `compute_identity(stream)` | Binary read stream at its current position → content identity. Count and hash the same bounded chunks until EOF. Leave stream closure to the caller. To identify the whole document, supply the stream at its beginning. | Shared identity utility. Reject empty input, lengths beyond PostgreSQL `bigint`, invalid stream input and read failures. Upload size policy belongs to staging. |
| `stage(stream)` | Submitted stream → context-managed staging handle with content identity. Hash and count the chunks actually written into a privately created file. Successful return requires a complete, closed write; the handle owns staging cleanup. | Local adapter. Reject unsafe inputs, short writes, full disk and I/O errors. Never expose a partially written target. |
| `publish(staged)` | Sealed staged handle → verified managed reference, with a published/reused disposition. Derive the key, attempt exclusive publication and verify the destination by full digest and length on both paths. | Adapter. Fail on unsafe path, unavailable primitive, corruption, or digest/length mismatch. A competing publication is a duplicate only after verification. |
| `resolve(reference)` | Backend/key/identity → read-only context-managed access to a verified source. Local mode supplies an immutable path usable for the entire parser lifetime. A future remote adapter can supply a verified private local snapshot for path-based parsers. | Adapter. Reject missing objects, unsupported backends, noncanonical keys and integrity failures. A successful verification requires the same sealed bytes throughout the consumer's context. |
| `verify(reference)` | Managed reference → verified content identity or an integrity error. Derive and compare the expected key and check exact byte length and full digest through one read handle. | Adapter. Classify missing, corrupted, unsafe and unreadable separately. Existence, matching size and modification time are insufficient. |
| `register_document(source, storage=…, session_factory=…)` | Submitted stream → a detached persisted document reference and a created/reused disposition. Stage, publish, verify and apply the existing PDF loading policy before metadata writes. | The service owns the transaction and keeps protected access through commit. It never writes company or ingestion rows. |
| `DocumentRepository(session).register_verified(reference)` | Verified managed reference → existing or newly inserted metadata and a created/reused disposition. Match digest, byte length, backend and key on conflict. | The caller owns commit and must maintain verified access to the accepted PDF. Separate mismatched locators and ambiguous commit from storage errors. |
| `associate_document(company_id, document_id, relationship=…, display_name=…, storage=…, session_factory=…)` | Existing IDs and explicit role and display name → created/reused typed link. Predecessor stays unset. | Standalone service verifies the managed bytes before starting the write and holds guarded access through commit. Exact link replays preserve the first label. A different requested label, role or stored predecessor causes a conflict. |
| `upload_document(source, company_id=…, relationship=…, display_name=…, storage=…, session_factory=…)` | Verified original and explicit company/link intent → separate registration and association dispositions. | Composes the existing services with independent transactions. Retains a successful registration and its managed PDF if linking fails. [Document lifecycle](document_lifecycle.md) |

Report operation and safe identity in operator diagnostics. Keep credentials, confidential filenames and unredacted locators out of logs. The adapter manages bytes; it has no database session or company policy. The service validates metadata and coordinates the transaction. Parsing continues to own the decision that the content is a usable PDF.

### Implemented identity API

`src.storage.identity` uses the standard library. The digest is exactly 64 lowercase hex characters at application boundaries. `ContentIdentity.from_digest(raw, length)` accepts exactly 32 bytes and preserves leading zeros. The `digest` property returns those bytes for PostgreSQL `BYTEA`. A document length must be an integer from 1 through `2^63 - 1`, with booleans excluded. The constructor validates the representation. Verification establishes whether both fields match actual bytes.

```python
from pathlib import Path

from src.storage.identity import (
    compute_file_identity,
    digest_from_storage_key,
    storage_key,
    verify_file,
)

path = Path("example.pdf")
expected = compute_file_identity(path)
key = storage_key(expected.sha256_hex)
assert digest_from_storage_key(key) == expected.sha256_hex
verify_file(path, expected)
```

- `hash_stream()` returns the lowercase digest and byte count, including for an empty stream. `compute_identity()` requires a nonempty document. `verify_content()` reads through EOF and returns the expected identity only when both fields match it. Stream functions advance from the current position and leave caller-owned handles open on success or failure. The file wrappers open at the beginning in binary mode and close their handles.
- Reads use 1 MiB chunks by default. The caller may select an integer size from one byte through 8 MiB. The utility handles short reads until EOF without decoding bytes or changing newlines. Task 7.5.3 must compute identity while copying the exact chunks written to staging. A separate read of a mutable path after hashing is insufficient.
- `ContentMismatchError` exposes independent `digest_mismatch` and `length_mismatch` flags. Missing sources, inaccessible sources and read failures raise `SourceMissingError`, `SourceInaccessibleError` and `SourceReadError`. Invalid streams or value types fail with `TypeError` or validation errors. Messages omit the source path, content and raw OS error. The functions do not write or repair any file.
- `storage_key()` derives the relative key from a validated digest. `digest_from_storage_key()` returns that digest or raises `StorageKeyError` for a noncanonical key. The key carries no byte length. Validation checks the exact lowercase grammar, matching directory pairs and forward slashes, with no absolute paths, drive or UNC prefixes, traversal, or extra components. The parser performs lexical validation. Filesystem containment, file type and reparse checks remain part of the local adapter.
- Byte identity establishes neither PDF validity nor authenticity or verified issuer identity. A file extension has no role in hashing. The current PDF loader continues to apply PDF-specific checks and produces the same SHA-256. A digest describes the bytes read during that pass. It cannot guarantee immutability or make a later read of a mutable source safe.

### Task 7.5.2 verification

The default offline suite finished with **550 passed and one skipped**. The skipped test was the opt-in PostgreSQL connectivity test. `pip check` reported no broken requirements. Synthetic tests cover bounded and short reads, identity and key validation, file-handle ownership, byte mismatches, missing and unreadable sources, and compatibility with the unchanged PDF loader.

Read-only checks on the two local public Mold-Tek annual reports matched all 64 digest characters from the current loader. Both byte counts matched file size, and streaming verification succeeded. The default suite does not depend on the ignored local reports.

| Report | SHA-256 prefix | Verified bytes |
|---|---|---:|
| FY 2023–24 | `ba467f889c84` | 23,914,272 |
| FY 2024–25 | `b5eafe3bbbac` | 21,392,502 |

## Local layout and publication

Resolve managed keys against an absolute `DUEDILLY_DOCUMENT_STORAGE_ROOT`. The local default is the absolute path to `<repo>/instance/managed-documents/`, already Git-ignored. A configured root within the repository must be ignored and outside tracked paths. Keep development storage distinct from integration fixtures, which use temporary roots. Require a local Windows NTFS volume for both staging and final publication. Network shares, FAT/exFAT, cloud-synchronized folders, and other platforms or filesystems are out of scope.

```text
<root>/
  .staging/<exclusive randomly generated name>.part
  sha256/<first hex pair>/<second hex pair>/<full lowercase digest>.pdf
```

The key is backend-independent and always serialized with forward slashes. For a digest beginning `abcd`, the path starts with `sha256/ab/cd/`. The registered `storage_backend` is `local` for the MVP. Both fields already fit the schema as non-null `TEXT` with unique `(storage_backend, storage_key)`. The backend CHECK allows `local` and reserves `s3`. The unique 32-byte digest and positive byte-length constraints are independent of the storage key grammar. The adapter enforces that grammar and checks both directory pairs against the full digest. No schema change is needed. This key format supersedes the earlier illustrative path in the database design. [Document columns and constraints](database_design.md#2-documents)

- Create staging exclusively on the destination's NTFS volume. Stream fixed-size chunks while counting and hashing. Flush application buffers, call `os.fsync()` on the staged file descriptor, and treat any flush or sync failure as a publication failure. Close all write handles before publication. On normal cleanup, remove only staging files owned by the current operation. Report crash leftovers for review.
- Use Windows `os.rename(staged_path, final_path)` as the atomic **no-overwrite** publication operation on the same NTFS volume. A destination collision triggers full verification and reuse only when the object matches. Reject a configuration whose filesystem, locality, or same-volume status cannot be established. Fail on unsupported operations or unexpected publication errors. `os.replace()`, precheck-then-copy, and cross-volume or non-atomic copy fallbacks are prohibited. Test the rename and collision behavior on the supported Windows NTFS configuration. [Python rename and fsync semantics](https://docs.python.org/3.11/library/os.html#os.rename)
- **Atomic visibility** means readers see a complete candidate when the final name appears. **Application-crash recovery** verifies the final name or retries publication from a newly verified stage. It can also report an unreferenced object after an interrupted DB write. **Power-loss durability** needs filesystem-specific evidence. Syncing the staged file flushes its content through the supported API. This design establishes no Windows directory metadata synchronization guarantee for persistence of the final name or the rename across power loss. Repeat full SHA-256 and length verification at the published key before committing metadata. A missing or corrupt object after recovery is an incident. [Windows file buffer flushing](https://learn.microsoft.com/en-us/windows/win32/api/fileapi/nf-fileapi-flushfilebuffers)
- Validate the exact canonical key grammar and derive it again from the digest. Reject absolute names, drive/UNC prefixes, traversal, extra separators, Windows alternate streams and unexpected file types. Do not use arbitrary caller components in the managed path. Inspect existing components for symlinks, Windows junctions and other reparse points before access. Deny link-like or unexpected objects, including untrusted hard-linked inputs at the managed destination where detectable. A resolved-path prefix check alone cannot prevent substitution during I/O. Protect the root, staging and parents with OS permissions so untrusted principals cannot rename or write there. The MVP trusts the local owner and filesystem. Supporting hostile local users would require handle-based or service-level isolation. [Python Windows stat behavior](https://docs.python.org/3.11/library/os.html#os.stat)
- The future private S3 adapter uses the same hash key and verified reference contract, with an atomic conditional create and verified full-object SHA-256. ETags do not establish the original digest. It will need scoped credentials, authorization, and backup/version-retention policies. [Managed PDF storage and recovery](database_design.md#managed-pdf-storage-and-recovery)

### Implemented local adapter

Provision an existing private Windows directory before constructing `LocalDocumentStorage`. Pass an absolute root explicitly, set `DUEDILLY_DOCUMENT_STORAGE_ROOT` in the process environment, or use the Git-ignored default `<repo>/instance/managed-documents`. Inside a Git checkout the adapter accepts only the ignored DueDilly storage root and its descendants. It reads no dotenv file and creates no directories on import. The adapter checks the configured path and each ancestor for unexpected filesystem objects, uses Windows volume APIs to require fixed local NTFS, and verifies that staging and destination stay on that volume. It rejects mapped network volumes, UNC/device paths, directory junctions, reparse points, and managed hard links. It rejects configured OneDrive roots. Other synchronization software cannot be reliably detected, so use an operator-controlled unsynchronized root.

Protect the root and its ancestors with Windows ACLs before use. Only the trusted service account and authorized administrators should be able to write, replace or rename those directories or their contents. The implementation verifies filesystem attributes, path layout, volume, and open-handle identity. It does not audit ACLs or defend against privileged actors who can change the filesystem or permissions out of band.

```python
from pathlib import Path

from src.storage.local import LocalDocumentStorage

store = LocalDocumentStorage(r"C:\DueDillyPrivate\managed-documents")
with Path("submission.pdf").open("rb") as source:
    with store.stage(source, submitted_locator="submission.pdf") as staged:
        result = store.publish(staged)

with store.resolve(result.document) as verified_path:
    # Open all parser readers here and close them before leaving this block.
    ...
```

- `stage()` copies from the caller's current stream position in bounded chunks and leaves that stream open. The same chunks are hashed as they are successfully written. The adapter exclusively creates and owns the staging file. It flushes and syncs before yielding an opaque handle. The submitted locator travels separately on that handle and remains caller-supplied provenance. It does not affect the managed key or appear in the handle's representation.
- `publish()` accepts an unused handle from the active staging context of the same adapter. It rehashes the staged file, then uses the Windows same-volume no-overwrite rename. It returns a verified `ManagedDocument` with a `published` or `reused` disposition. A rename error permits reuse only when the final file exists and verifies by full digest and length. If a rename may have completed before the error, the verified destination is reported as reused because the publisher cannot establish which operation created it.
- `open_verified()` returns a read-only stream at byte zero. `resolve()` returns a path under the same protection for compatible parsers. Both keep a Windows handle opened with `GENERIC_READ` and `FILE_SHARE_READ` for the full context, which denies ordinary concurrent write and delete access. Readers must close before leaving the context. The adapter checks the opened object's attributes and identity against the inspected path. `verify()` runs the same full-content check and closes the guard.
- Invalid key or identity, missing source, inaccessible source, read failure and content mismatch retain their identity-layer error categories. The adapter also reports unsupported roots, unsafe objects, invalid staging handles, staging and publication failures, and cleanup failures. A failure after publication leaves the published file in place. Cleanup only unlinks an owned staging path whose file identifier matches. If cleanup also fails, it preserves the primary error and appends a sanitized note. Crash leftovers and suspect published objects remain for operator review.
- Staged-file flush and NTFS rename provide complete-file publication on the supported configuration. They establish no guarantee that Windows directory metadata survives power loss. Verify and reconcile the filesystem against metadata after recovery.

### Task 7.5.3 verification

The full default suite finished with **581 passed and two skipped**, and `pip check` reported no broken requirements. Real Windows NTFS tests used disposable roots and synthetic bytes. They verified same-volume publication, concurrent publishers converging on one verified file, preservation of an existing corrupt object, rejection of junctions and hard links, and bounded-memory staging. Both PyMuPDF and pdfplumber read the same protected synthetic PDF. Ordinary writes, renames and deletion were denied while the guard was held, and an existing writer blocked guarded open.

Tests injected creation, source-read, write, flush, sync, cleanup and rename failures. The ambiguous-rename test used a real rename followed by an injected failure. Unsupported-platform and filesystem refusal also use test doubles. Windows symbolic-link creation was unavailable in the test environment, so the leaf symlink case was skipped. The separate live PostgreSQL connectivity test remained disabled. Power loss and operation on other filesystems were outside this verification.

## Registration and recovery

1. Accept the submission and authorize the requested association separately. Stream to staging, compute identity and seal the staged bytes. Publish or verify an existing destination. Extract only from the verified managed source. A PDF that fails validation cannot register as a usable document. If it has already been published, handle it as an unreferenced candidate.
2. Complete verification outside the PostgreSQL write transaction. The local adapter's immutability and restricted root keep the verified object stable through commit. If this assumption cannot be enforced, stop before registering a pointer. The filesystem and database have independent failure boundaries.
3. Use the existing `transaction()` boundary. Insert the document with `ON CONFLICT (content_sha256) DO NOTHING RETURNING id`. Under READ COMMITTED, use a separate SELECT if the insert lost the race, so the winning row is visible to that statement. Verify the winning row, including backend and key. A locator uniqueness conflict with a different digest fails as an integrity incident. A duplicate with a differing backend is an explicit storage migration decision. Do not change the locator automatically. Insert requested links and the ingestion run and children in the same transaction where the API promises a single registration-and-ingestion result. Keep standalone metadata registration explicit. [PostgreSQL transaction isolation](https://www.postgresql.org/docs/18/transaction-iso.html)
4. Apply the existing ingestion request UUID and v1 fingerprint contract, including sanitized locator, verified digest/length, build/options and material association intent. A matching retry returns the recorded run, and a conflicting fingerprint fails safely. Same bytes from a different filename can reuse the document while preserving a separate attempt and its submitted locator. Retry the whole DB transaction on retryable failure and verify the published object again on a new registration attempt. Reconcile an uncertain commit by request ID before reporting an outcome. [Execution identities](database_design.md#execution-identities-and-transaction-boundaries)

| Failure or race | Recovery |
|---|---|
| Stage write or process fails before publication | No DB reference exists. Report partial private staging for inspection. Before any manual removal verify ownership and that no process is using it. |
| Process stops during publication | In an application crash, inspect the canonical name and verify any candidate fully before reuse. If absent, retry from verified bytes. After power loss, check both stores for missing, incomplete or corrupt content before committing or consuming references. |
| Two uploads publish identical bytes | One wins exclusive publication. Others verify and reuse. The DB uniqueness key separately selects one document row. A retry must never remove the winner's file. |
| Publication succeeds and DB write fails | The verified file may remain unreferenced. Keep it for retry. Roll back DB work and reconcile any ambiguous commit. |
| DB row exists but file is missing or corrupt | Stop ingestion and document serving for that reference. Report digest/key and incident type. Restore the exact verified bytes through separate approved repair. Preserve the document ID, history and citations. Normal publication cannot replace suspect bytes. |
| Managed file has no matching row | Keep it as a recovery candidate. A transaction may still be in flight. Inventory both stores and recheck under coordinated review. Automated deletion is prohibited. |
| Backup or restore divergence | Require a coordinated backup of PostgreSQL and the complete managed store. Quiesce MVP writers and capture an associated backend/key and digest/length manifest. Restore both stores into an isolated environment, verify every referenced object by full digest and exact length, and report unreferenced files separately before reopening writes. Backup schedules and retention periods depend on deployment requirements. |

## Ingestion integration and compatibility

The current loader and table extractor reopen the supplied pathname independently. A concurrent change can attach coordinates to the wrong bytes. In managed mode, the registered managed copy is authoritative for `load_pdf()` and both table parsers. Before parsing, validate the full managed SHA-256 and length against the verified reference and registered document identity where one exists. Compare `PDFDocument.file_id` to the registered SHA-256, or to the verified pending identity on initial ingestion before committing any metadata. A mismatch aborts the attempt. Geometric extraction never reopens the submission path.

Task 7.6.1 implements the protected path for existing registered documents through `src.ingestion.managed.ingest_managed_document()`. It closes the metadata session before file access and returns detached ingestion evidence with the canonical key and separate submitted locator. [Protected managed ingestion](managed_ingestion.md)

Keep managed bytes stable from pre-parse verification through closure of both parser libraries. Restrict write and rename rights on the root and parents, and give parsers read-only access. On Windows, require a guard read handle that permits other reads while denying shared write and delete access for that lifetime. Fail safely if an incompatible handle is already open or a parser cannot reopen under those restrictions. Reparse checks and protected ancestor directories prevent path substitution. A content-addressed name alone provides no protection against changing the bytes behind it. Validate handle compatibility on NTFS when implementing ingestion integration. [Windows file-sharing modes](https://learn.microsoft.com/en-us/windows/win32/api/fileapi/nf-fileapi-createfilew)

Separately carry the sanitized submitted locator into the run and audit representation. `PDFDocument.source_path` currently serves as a parser input and is also serialized. Preserve its existing behavior for legacy callers; define an explicit managed-mode serialization contract before changing the meaning of exported `source_path`. Never serialize a temporary parser cache path as the permanent citation. Cite stored run, page and cell identities, with the immutable original digest and managed locator available to authorized readers. Keep one-based pages, original MediaBox coordinates, statement-set ownership, cell ancestry and explicit run selection. For identical bytes, use existing fixture baselines to compare all stage data apart from declared provenance fields and timings. Preserve current parser rejection and partial-result behavior. Profile file-backed PDF parsing as separate work because the present loader reads all bytes into memory.

## Implementation sequence

Each row defines a work boundary. Tests use synthetic PDFs and isolated paths. Persistence integration tests require explicitly identified disposable PostgreSQL and independent authorization.

| Task | Proposed files and dependencies | Tests and acceptance criteria | Risk to check |
|---|---|---|---|
| 7.5.2 Content hashing and identity | `src/storage/identity.py`, `tests/test_document_identity.py`; standard library and current hex contract. | Vectors, bounded reads, exact lengths, renamed and changed bytes, interrupted reads, empty and oversized input. Hash the same stream that staging will write. | Loss of leading zeros, reading a different file after hashing, memory growth. |
| 7.5.3 Immutable local storage | `src/storage/local.py`, `tests/test_local_document_storage.py`; identity utility, Windows local filesystem. | Configured isolated roots, safe key/path tests, reparse and file-type rejection, staging cleanup, injected flush failure, concurrent no-overwrite publication and corrupt winner refusal. | Filesystem durability, permissions and check/open races. |
| 7.5.4 Document metadata persistence · complete | `src/database/document_registration.py`, `src/database/verify_document_registration.py` and offline registration tests. | Both live modes passed. Rollback-only verified digest uniqueness and fixture rollback. Separate workers competed on the same digest and converged on one committed row and one verified PDF. | Commit uncertainty and the publication-to-database gap still require reconciliation. |
| 7.5.5 Company-document associations · complete at MVP scope | `src/database/company_documents.py`, `src/database/verify_company_documents.py`, and offline tests. | The live rollback-only check verified distinct internal company IDs, association writes, exact replay, role conflict rejection, and composite PK and parent FK enforcement. | Catalog issuer designation and reviewed company binding have separate authority requirements. Report supersession requires independent evidence. |
| 7.5.6 Duplicates, retries and revisions · complete at MVP scope | Upload orchestration, read-only reconciliation and structural predecessor inspection. | The authorized live rollback-only check passed for upload, reuse, conflicts, partial completion, reconciliation and structural lineage. | Independent committed lifecycle behavior, committed association contention and network-level commit acknowledgement loss remain unverified. |
| 7.5.7 Integrity and failure recovery | `src/storage/recovery.py` reuses protected local verification and a bounded read-only metadata projection. | Verify registered identities and report potential orphans, staging residue, unexpected paths and incomplete evidence. | Concurrent publication can produce transient orphan candidates. Coordinated backup and restore remain deployment responsibilities. |
| 7.5.8 End-to-end managed storage verification · complete at MVP scope | Focused rollback-only companion harness using existing registration, association and inventory interfaces. | Offline suite and authorized live PostgreSQL verification passed, including exact recovery and preservation of the seven fixture artifacts. | Independent commits, association concurrency and acknowledgement loss remain unverified. |

## Deferred implementation and acceptance gates

- Task 7.5.4 is complete. The rollback-only run left revision `003` with all 18 application tables empty and a retained, verified synthetic PDF. The separate committed run verified actual PostgreSQL insert contention and retained its one synthetic row and one canonical PDF for inspection. [Live registration results](document_registration.md#verification-results)
- Task 7.5.5 is complete at the implemented MVP scope. The PostgreSQL 18.7 rollback-only run on port `55433` left revision `003` unchanged, all 18 application tables empty, and one synthetic PDF available for inspection. The registration concurrency sandbox on port `55434` was untouched. Committed concurrent association inserts remain unverified. [Association verification](company_document_associations.md#verification-results)
- Task 7.5.6 is complete at the implemented MVP scope. The PostgreSQL 18.7 run on port `55433` used an outer rollback transaction and savepoint-based service sessions. It left revision `003` unchanged, all 18 application tables empty and three verified canonical PDFs retained. Structural inspection carries no supersession authority, financial approval or verified company binding. Revision writes require durable reviewed evidence, reviewer identity, reason, timestamp and immutable decision history. [Document lifecycle verification](document_lifecycle.md#verification-and-remaining-work)
- Local storage requires an operator-provisioned private NTFS root and restricted Windows ACLs. Production append-only database permissions remain separate deployment work. Power-loss durability and additional filesystems remain unverified. The Windows symbolic-link platform case was skipped because link creation was unavailable. [Known limitations](known_limitations.md#managed-document-storage-and-registration)
- Managed ingestion holds the verified guard across both parser stages and checks the loader's SHA-256 against the registered identity. Persisting run, page, statement and cell evidence and defining the durable audit representation remain subsequent work. Overall upload size limits and file-backed parsing optimization remain follow-up work. [Protected managed ingestion](managed_ingestion.md)
- Deployment still needs backup schedules, retention and recovery targets, operator approval procedures for repair and reviewed revision evidence, and production permissions. Other filesystems, cloud storage, cross-tenant deduplication and automatic orphan cleanup remain deferred.
- Read-only inventory distinguishes verified bytes from unavailable evidence and potential orphans. Operators reconcile candidates through existing registration and recovery interfaces. [Storage integrity](storage_integrity.md)
- All eight Task 7.5 subtasks are complete at their implemented MVP scopes. The storage interfaces are ready for Task 7.6 ingestion evidence persistence. Both parsing stages must consume the same managed PDF under one protected read context. [Completion matrix and handoff](managed_storage_verification.md)
