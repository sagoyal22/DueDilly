# Task 7.5.4 · Document metadata registration

Task 7.5.4 registers one global identity per verified PDF using the existing `documents` table. The published original stays on local NTFS. Company links, issuer authority, revisions, ingestion runs and financial facts remain separate. [Managed storage design](document_storage_design.md) · [Database design](database_design.md)

## Interfaces and transaction boundary

Construct the local backend explicitly with an existing, private absolute NTFS root and supply a session factory built from the existing engine helpers. The caller owns that configuration, the source stream and the submitted locator. The service has no implicit storage root or database target and performs no work on import.

```python
from src.database.document_registration import register_document
from src.storage.local import LocalDocumentStorage

storage = LocalDocumentStorage(r"C:\DueDillyPrivate\managed-documents")
with open("source.pdf", "rb") as source:
    result = register_document(
        source, storage=storage, session_factory=session_factory, submitted_locator="source.pdf",
    )
```

1. The storage adapter hashes the staged bytes, publishes without overwrite, and verifies the result. The staging context closes before the database transaction begins.
2. The service acquires and holds verified, protected access to the published file. It applies the unchanged PDF loader policy and checks the loader digest against the managed reference. The loader still buffers the PDF and extracts its page text during this check. Load results are discarded. No pipeline or ingestion run starts.
3. The service owns the transaction via `transaction(session_factory)`. It holds the guarded read access until commit and session cleanup finish. The factory must provide fresh sessions.
4. The repository maps the raw 32-byte digest to `content_sha256`, the exact length to `byte_length`, and the backend and relative key to `storage_backend` and `storage_key`. The database supplies the generated ID and creation time. The service returns `DocumentRegistration(document, disposition)` with a detached `PersistedDocument(id, managed)` and a `created` or `reused` disposition.

`DocumentRepository(session)` also exposes `get_by_sha256(raw_digest)` and `get_by_id(document_id)`. These read metadata only. Use `open_session()` or `transaction()` for the credential-safe session boundary. Direct `register_verified()` callers must hold verified access, apply PDF policy, and own an active PostgreSQL READ COMMITTED transaction with autocommit disabled.

## Duplicate and recovery behavior

Registration issues `INSERT ... ON CONFLICT (content_sha256) DO NOTHING RETURNING id`. PostgreSQL's digest uniqueness decides the winner. If the insert returns no row, a separate READ COMMITTED SELECT can see the committed winner. Reuse requires exact agreement on digest, length, backend and key. The caller is holding verified access to precisely that object. A conflicting locator or backend fails without changing the stored row. [PostgreSQL transaction isolation](https://www.postgresql.org/docs/18/transaction-iso.html)

| Condition | Result |
|---|---|
| Staging, publication, full-content verification or PDF loading fails | No metadata transaction starts. A file already published remains a recovery candidate. |
| Existing object is corrupt, or the protected source is missing | Stop before registering or returning an ID. Corrupt objects stay untouched. A fresh verified submission can publish at an absent canonical key. It cannot replace an existing object. Presence after submission alone cannot establish when the object first went missing or whether a concurrent upload won the race. |
| PostgreSQL connection, insert or transaction entry fails | Report a sanitized failure. Storage preserves the published object for retry. |
| Digest winner has incompatible metadata, or a different digest owns the canonical locator | Raise `DocumentMetadataConflict` and abort the transaction. A backend relocation needs its own authorized workflow. |
| Commit or session finalization fails after the repository returns | Raise `DocumentCommitUncertainError` with the verified managed reference. A rollback attempt cannot prove the server did not commit. |

After an uncertain commit, look up the raw digest in a fresh session. If a row exists, compare metadata and reverify its object before relying on it. Retrying registration with the same original bytes safely reuses matching published content and the committed row if present. If the first commit did not take effect, the retry can create the row. This is convergent content registration across two independent systems. It gives no exactly-once guarantee for an individual request.

`DocumentRegistrationDatabaseError.managed` carries the verified managed reference when a database-stage failure follows publication. The upload workflow uses the same registration service, then links to a selected company in a separate transaction. Its reconciliation can check both the digest and company-document pair. [Upload recovery](document_lifecycle.md#recovery-and-reconciliation)

## Authorized live verification

Both commands use synthetic, in-memory PDFs. Run them from the repository root only after authorizing the selected mode. The two flags are mutually exclusive. Neither command provisions PostgreSQL, runs migrations or removes published files.

The coordinator reuses the integrity harness admission check. It verifies the database, login and effective role, IPv4 loopback endpoint, provisioned marker, dedicated role privileges, isolation and exclusive client access. It acquires the same transaction-scoped advisory lock as the migration and integrity harnesses, then confirms revision `003`, catalog parity and empty application tables. Catalog parity uses session-local reference tables in a rolled-back savepoint. The lock coordinates cooperating runners. Close other database clients and exclude administrator activity for the duration.

Before each run, create a new empty directory on a fixed local NTFS volume. Configure its Windows ACLs so only the verification operator and authorized administrators have access. Reserve it exclusively for that run. The harness requires an explicit absolute root, uses the managed storage adapter's filesystem and path checks, and refuses a nonempty root. Privacy and exclusive access to the fixture directory are provisioning requirements.

### Rollback-only verification on the existing sandbox

Keep the existing sandbox at `127.0.0.1:55433`, at revision `003`. Enter the dedicated sandbox login password at the private prompt. Replace the storage path with the directory prepared for this run.

```powershell
$registrationSandboxSecret = $null
try {
    $env:DUEDILLY_MIGRATION_SANDBOX_ID = '651294fc74254526ba2d491ec7212690'
    $env:DUEDILLY_MIGRATION_SANDBOX_PORT = '55433'
    $env:DUEDILLY_DOCUMENT_STORAGE_ROOT = 'C:\DueDillyPrivate\registration-rollback'
    $registrationSandboxSecret = Read-Host 'Existing disposable sandbox login password' -AsSecureString
    $env:DUEDILLY_MIGRATION_SANDBOX_PASSWORD = [System.Net.NetworkCredential]::new('', $registrationSandboxSecret).Password

    .\.venv\Scripts\python.exe -m src.database.verify_document_registration --allow-rollback-fixture-writes
    if ($LASTEXITCODE -ne 0) { throw 'Rollback-only verification failed. Retain the sandbox and fixture root for inspection.' }
} finally {
    Remove-Item Env:DUEDILLY_MIGRATION_SANDBOX_PASSWORD, Env:DUEDILLY_MIGRATION_SANDBOX_ID, Env:DUEDILLY_MIGRATION_SANDBOX_PORT, Env:DUEDILLY_DOCUMENT_STORAGE_ROOT -ErrorAction SilentlyContinue
    if ($null -ne $registrationSandboxSecret) { $registrationSandboxSecret.Dispose() }
    Remove-Variable registrationSandboxSecret -ErrorAction SilentlyContinue
}
```

The expected result is a rejection of the conflicting metadata with the published file intact. After rolling back the conflicting row, the service registers the same physical file, reuses its ID on the repeat call, and returns the expected digest, length, backend and key. The repository returns matching metadata by digest and ID. PostgreSQL rejects a duplicate digest under SQLSTATE `23505` and `uq_documents_content_sha256`. The outer fixture transaction rolls back, then a fresh admission confirms revision `003`, catalog parity and all 18 application tables empty. The command verifies the retained PDF's digest and length. PostgreSQL identity sequence advancement can survive rollback.

### Committed concurrency verification on a separately provisioned sandbox

1. Obtain separate authorization to provision a new disposable PostgreSQL instance and bring its schema to revision `003`. Use a separate data directory and IPv4 loopback port, for example `55434`. Keep ports `5433` and `55433` outside this workflow.
2. Generate and record a new identifier with `[Guid]::NewGuid().ToString('N')`. Follow the manual provisioning procedure using that identifier and the new port in the connection command and SQL port guard. Verify the new instance's data directory as administrator before any provisioning. Use the matching dedicated database, login, database marker and restricted privileges. Set a unique password privately. On the new sandbox only, the migration runbook's authorized seven-stage command can prepare and verify revision `003`. Leave the resulting application tables empty and disconnect the administrator. [Manual sandbox provisioning and migration verification](database_migrations.md#disposable-migration-verification)
3. Create a separate private empty local NTFS directory for committed fixtures. Obtain explicit authorization for the two workers to commit the synthetic fixture in the new sandbox. The harness refuses the existing migration/integrity sandbox's ID or port, even when the other setting differs.
4. Use the recorded values and the dedicated password below. If you chose a different approved port or root, use that exact value.

```powershell
$registrationSandboxSecret = $null
try {
    $env:DUEDILLY_MIGRATION_SANDBOX_ID = '<new sandbox run ID recorded at provisioning>'
    $env:DUEDILLY_MIGRATION_SANDBOX_PORT = '55434'
    $env:DUEDILLY_DOCUMENT_STORAGE_ROOT = 'C:\DueDillyPrivate\registration-concurrency'
    $registrationSandboxSecret = Read-Host 'New disposable sandbox login password' -AsSecureString
    $env:DUEDILLY_MIGRATION_SANDBOX_PASSWORD = [System.Net.NetworkCredential]::new('', $registrationSandboxSecret).Password

    .\.venv\Scripts\python.exe -m src.database.verify_document_registration --allow-committed-concurrency-fixtures
    if ($LASTEXITCODE -ne 0) { throw 'Committed concurrency verification failed. Retain all state for inspection.' }
} finally {
    Remove-Item Env:DUEDILLY_MIGRATION_SANDBOX_PASSWORD, Env:DUEDILLY_MIGRATION_SANDBOX_ID, Env:DUEDILLY_MIGRATION_SANDBOX_PORT, Env:DUEDILLY_DOCUMENT_STORAGE_ROOT -ErrorAction SilentlyContinue
    if ($null -ne $registrationSandboxSecret) { $registrationSandboxSecret.Dispose() }
    Remove-Variable registrationSandboxSecret -ErrorAction SilentlyContinue
}
```

Each worker uses its own PostgreSQL connection and transaction and repeats identity, marker, role and database isolation checks on that connection. The coordinator verifies exclusivity before starting the two workers and holds the advisory lock until both finish. A connection-local SQLAlchemy callback pauses the first worker after its document INSERT executes and before it commits. The second worker attempts the same INSERT with the same PDF bytes. The coordinator waits for PostgreSQL to report the first backend as a blocker of the second before releasing the first worker to commit. The harness applies deadlines to synchronization and completion and sets server-side statement, lock and idle-transaction timeouts on worker connections. These controls bound the test's database waits. An operating-system I/O stall can delay thread shutdown. [PostgreSQL blocking backend inspection](https://www.postgresql.org/docs/18/functions-info.html)

The expected result is one `created` and one `reused` result with the same ID and metadata. A fresh statement on the coordinator finds exactly one committed document row. Repository lookups match the returned ID and exact metadata. The storage root contains exactly one canonical PDF with the expected digest and length and an empty staging directory. The workers' commits survive the coordinator's rollback. Keep the row and the published file for inspection.

### Failure handling and cleanup

A nonzero exit indicates a failed check or an infrastructure error. Diagnostics identify the class of failure without echoing credentials, connection strings or raw driver messages. After a rollback-only failure, inspect the sandbox before reuse and independently confirm its revision and empty-table status. Keep any published synthetic PDF. After any committed-mode failure, inspect the dedicated sandbox and fixture root before retrying. A worker can have committed even when the final verification fails. Use a newly prepared empty root for a new run.

Cleanup of the committed row, sandbox database and role, disposable instance, and either fixture storage root requires separate authorization after inspection. Follow the migration runbook's identity and data-directory checks for the exact disposable instance and recorded run ID before database or role cleanup. [Sandbox failure recovery and cleanup](database_migrations.md#failure-recovery-and-cleanup)

## Verification results

**Task 7.5.4 is complete.** Both authorized live modes passed, based on the independently observed terminal results below.

### Rollback-only result

The existing migration and integrity sandbox ran PostgreSQL 18.7 on port `55433` at revision `003`, with private NTFS fixture storage. The harness verified conflicting metadata rejection, retention and reuse of the published PDF, repository lookups and PostgreSQL digest uniqueness enforcement.

> Verified registration, reuse, digest uniqueness and fixture rollback. Revision 003 is unchanged, all 18 application tables are empty and the synthetic PDF was retained and verified.

### Committed concurrency result

The separate disposable instance on port `55434` used sandbox ID `92f6b472b07d4ca1b9ea279075a10e14` and a private NTFS fixture root with restricted Windows ACLs. All seven migration verification stages passed before registration. The instance was at revision `003` with 18 application tables and 23 explicit indexes.

PostgreSQL reported the second worker's INSERT waiting on the first worker's transaction before the coordinator allowed the first worker to commit. Both workers returned the same document ID and metadata. The committed synthetic row and verified managed PDF remain available for inspection. Cleanup requires separate authorization.

> Verified competing PostgreSQL inserts: one created, one reused, one committed row and one verified canonical PDF. Committed fixtures retained.

### Offline baseline and remaining limitations

The latest offline suite finished with **625 passed and two skipped**, with SQLAlchemy warnings treated as errors. The skipped cases were opt-in PostgreSQL connectivity and unavailable Windows symbolic-link creation. `pip check` found no broken requirements.

PostgreSQL and NTFS have independent commit and publication boundaries. A failed metadata write can leave a verified file available for reconciliation. When commit acknowledgement is uncertain, look up the digest in a fresh session and reverify the managed object before relying on the row. Operators manage storage ACLs. Persistence of Windows directory metadata after power loss remains unverified, and production append-only protection requires role separation and verification under those roles.

Company identity and report revision authority still require reviewed evidence. Managed ingestion must use the verified original throughout loading and extraction and preserve the submitted locator separately. [Managed storage design](document_storage_design.md) · [Known limitations](known_limitations.md)
