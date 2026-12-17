# Task 7.5.5 · Company-document associations

**Task 7.5.5 is complete at the implemented MVP scope.** Internal company records and company-document links use the existing schema. Both the offline suite and the authorized live rollback-only check passed. [Database design](database_design.md) · [Document registration](document_registration.md)

## Identity and authority

Creating a company explicitly allocates an internal ID. The legal name is a caller-supplied catalog label. Exact-name search can return several records, and the caller must select the intended internal ID before linking a document. Company creation is separate from association. A retry of an association never creates or merges companies. Repeating company creation itself allocates another ID.

A link connects an existing internal company to an existing global document. Its identity is the pair `(company_id, document_id)`. Multiple companies can link to the same document and each company can link to multiple documents. The link keeps a caller-supplied display label. Duplicate uploads can reuse their global document without changing the label on an existing link.

| Relationship | Meaning |
|---|---|
| `issuer` | The caller designates this company as the issuer for application catalog use. |
| `related` | The caller records an association without designating that company as issuer. |

Neither role authenticates the PDF, establishes an external legal identity or a verified reporting entity or scope, or satisfies the financial readiness gate's reviewed `CompanyBinding`. That contract requires independent evidence linking the source issuer to an internal company. Links confer no financial approval or report revision authority. [Financial review and approval readiness](financial_validation.md#financial-review-and-approval-readiness)

## Interfaces and transaction ownership

| Interface | Result and ownership |
|---|---|
| `CompanyRepository(session).create(legal_name)` | Inserts one company and returns a detached `CompanyRef` with ID, legal name and creation time. Use within an explicit caller-owned transaction. |
| `CompanyRepository(session).get_by_id(company_id)`, `.find_by_legal_name(legal_name)` | Return a company or absence, or all exact-name matches ordered by ID. |
| `CompanyDocumentRepository(session).get(company_id, document_id)`, `.list_for_company(company_id)`, `.list_for_document(document_id)` | Return detached `CompanyDocumentRef` values. Each contains both IDs, role, display name, predecessor if stored and link time. Lists are ordered by the other ID. Callers can use that ID for further metadata lookups. |
| `CompanyDocumentRepository(session).associate_verified(company_id, document, relationship=…, display_name=…)` | Takes a `PersistedDocument` and returns `AssociationResult(association, disposition)`. The caller owns an active PostgreSQL READ COMMITTED transaction with autocommit disabled and must keep verified access to the same managed reference through finalization. The repository checks the current document metadata and performs the insert. |
| `associate_document(company_id, document_id, relationship=…, display_name=…, storage=…, session_factory=…)` | Standalone operation. Uses a fresh metadata read session, closes it, then verifies full digest and length with `storage.open_verified()`. With the protective access still held, opens the write transaction and checks the stored reference again. The write transaction commits on success or rolls back on failure. |

Use `open_session(factory)` for metadata reads and `transaction(factory)` for caller-owned writes. Repositories never commit. An insert that fails with a database error requires rollback of its transaction or enclosing savepoint. Metadata-only reads make no filesystem integrity claim. The standalone association operation requires readable, verified managed bytes and never stages, copies or repairs a PDF. Storage ACLs are operator-managed. The standalone registration and association calls own separate transactions. If linking fails after registration succeeds, keep the registered document and PDF and retry the link by the same IDs. [Registration transaction boundary](document_registration.md#interfaces-and-transaction-boundary)

## Exact replay, conflicts and recovery

The insert uses `ON CONFLICT (company_id, document_id) DO NOTHING RETURNING`. PostgreSQL's composite primary key arbitrates concurrent writes. If the insert returns no row, a separate READ COMMITTED SELECT checks the winner's exact role, display label and null predecessor. A match returns `reused` and retains the original link time. An incompatible row raises `AssociationConflict`. The insert never updates an existing row. A missing document fails lookup, and the existing FK constraints reject missing parents on insertion. Positive `bigint` IDs, the two schema role values and nonblank text are validated before standalone work begins.

If transaction finalization fails after the write result is obtained, `AssociationCommitUncertain` carries the typed association. Check the pair in a fresh session. Compare its immutable fields with the requested intent and verify managed access before relying on the content. An exact retry is safe whether the first write committed or rolled back. If finalization succeeded and releasing the guard failed, the service reports that the association committed. Database commit and filesystem publication have independent failure boundaries.

The association service writes a null predecessor. It reads any pre-existing predecessor for inspection and rejects reuse of that link for a null-predecessor request. The upload workflow preserves the registered document and PDF on a failed association. Its reconciliation uses the same exact role, label and predecessor comparison as the writer. Task 7.5.6 adds read-only structural lineage inspection. Revision writes require a separately approved evidence and audit contract. Filenames, reporting periods, upload times and changed digests provide no revision authority. [Upload and revision boundaries](document_lifecycle.md)

## Authorized live verification

Run only after explicit authorization. Use the existing marked migration and integrity sandbox on port `55433`, at revision `003`, with all application tables empty. Close other sandbox clients and prepare a **new, empty, private directory on local NTFS** with restricted Windows ACLs. The module checks the existing run ID and port, sandbox marker, dedicated role, client isolation, revision, catalog parity and emptiness. It takes the cooperating-runner advisory lock and uses synthetic PDFs only.

From the repository root, enter the dedicated sandbox login password at the private prompt. Replace the storage path with the prepared directory.

```powershell
$associationSandboxSecret = $null
try {
    $env:DUEDILLY_MIGRATION_SANDBOX_ID = '651294fc74254526ba2d491ec7212690'
    $env:DUEDILLY_MIGRATION_SANDBOX_PORT = '55433'
    $env:DUEDILLY_DOCUMENT_STORAGE_ROOT = 'C:\DueDillyPrivate\association-rollback'
    $associationSandboxSecret = Read-Host 'Existing disposable sandbox login password' -AsSecureString
    $env:DUEDILLY_MIGRATION_SANDBOX_PASSWORD = [System.Net.NetworkCredential]::new('', $associationSandboxSecret).Password

    .\.venv\Scripts\python.exe -m src.database.verify_company_documents --allow-rollback-fixture-writes
    if ($LASTEXITCODE -ne 0) { throw 'Association verification failed. Retain the sandbox and fixture root for inspection.' }
} finally {
    Remove-Item Env:DUEDILLY_MIGRATION_SANDBOX_PASSWORD, Env:DUEDILLY_MIGRATION_SANDBOX_ID, Env:DUEDILLY_MIGRATION_SANDBOX_PORT, Env:DUEDILLY_DOCUMENT_STORAGE_ROOT -ErrorAction SilentlyContinue
    if ($null -ne $associationSandboxSecret) { $associationSandboxSecret.Dispose() }
    Remove-Variable associationSandboxSecret -ErrorAction SilentlyContinue
}
```

The command inserts and reads two same-name companies with distinct IDs, associates both with one registered document, checks lookup and listing, and verifies exact reuse and role conflict rejection. Independent savepoints check the named composite PK (`23505`) and both parent FKs (`23503`). The outer transaction rolls back all fixture rows, then a fresh transaction verifies catalog parity, revision `003`, and emptiness of all 18 application tables. One verified synthetic PDF remains in the fixture root. PostgreSQL identity sequence advances may survive rollback. A failure returns a nonzero exit code. Preserve the fixture root and inspect the sandbox before reuse. Cleanup requires separate authorization.

If a committed association race needs live coverage, use a newly provisioned marked instance with a new run ID, separate port and empty NTFS root. Hold the coordinator lock, verify every worker connection, observe that the second association INSERT waits for the first, and require one created result and one reused result for the same pair. Retain the committed fixtures for separately authorized cleanup. The occupied registration concurrency sandbox remains reserved for its existing evidence.

## Verification results

The authorized rollback-only run passed on PostgreSQL 18.7 in the existing isolated sandbox on port `55433`. It verified company and association writes and reads, separate internal IDs for companies with the same legal name, and links from both companies to one registered document. An exact association replay reused the existing link. A replay with a conflicting role was rejected. PostgreSQL enforced the composite primary key and both parent foreign keys.

> Verified companies, association reuse, conflict rejection and PostgreSQL constraints. Fixtures rolled back. Revision 003 is unchanged, all 18 application tables are empty and one synthetic PDF was retained.

The registration concurrency sandbox on port `55434` was untouched. The earlier concurrency run exercised competing inserts on the global document digest. Committed concurrent insertion of the same company-document pair remains unverified. [Live registration results](document_registration.md#verification-results)

The latest offline baseline is **662 passed and two skipped**, with SQLAlchemy warnings treated as errors. The skips were opt-in PostgreSQL connectivity and unavailable Windows symbolic-link creation. `pip check` found no broken requirements. Offline coverage compiles the PostgreSQL insert and exercises conflict handling, transaction exits, uncertain-commit retry, and safe diagnostics with test doubles. The NTFS integration test uses a real synthetic managed PDF with mocked database sessions.
