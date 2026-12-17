# Task 7.5.8 · End-to-end managed storage verification

**Task 7.5.8 and the Task 7.5 managed document storage and identity milestone are complete at the implemented MVP scope.** The authorized run passed on PostgreSQL 18.7 in the existing isolated sandbox on port `55433`.

> Verified managed upload, integrity inventory and exact recovery. Fixtures rolled back. Revision 003 is unchanged and all 18 application tables are empty. Seven synthetic artifacts retained.

The run verified exact upload reuse and recovery of an absent managed file by resubmitting the original bytes. It also verified that inspection preserved the database rows and filesystem evidence during the exercise. The final catalog parity check passed, and the outer transaction rolled back every database fixture row.

The seven artifacts remain in `C:\Users\saniya\AppData\Local\DueDilly\integrity-rollback-4dd7c3c2d1e64cfcae1362483cf626fa`. The directory ACLs restrict access to the operator, SYSTEM and Administrators. The manifest includes the healthy registered PDF, the recovered PDF, the unregistered synthetic PDF, intentionally mismatched bytes at a canonical key, two held originals and a staging artifact. The harness checked each retained artifact against its own expected digest and length.

The full offline suite finished with **732 passed and two skipped**, with SQLAlchemy warnings treated as errors. Opt-in PostgreSQL connectivity and unavailable Windows symbolic-link creation accounted for the skips. `pip check` passed.

## Authorized rollback-only run

Use the existing marked PostgreSQL sandbox on port `55433` at revision `003`, with all application tables empty. Close other sandbox clients. Prepare a **new empty private local NTFS directory** and restrict its ACLs to the operator, SYSTEM and authorized administrators. Run from the repository root. Replace the example storage path with the prepared directory and enter the existing dedicated sandbox credential at the private prompt.

```powershell
$integritySandboxSecret = $null
try {
    $env:DUEDILLY_MIGRATION_SANDBOX_ID = '651294fc74254526ba2d491ec7212690'
    $env:DUEDILLY_MIGRATION_SANDBOX_PORT = '55433'
    $env:DUEDILLY_DOCUMENT_STORAGE_ROOT = 'C:\DueDillyPrivate\storage-integrity-rollback'
    $integritySandboxSecret = Read-Host 'Existing disposable sandbox login password' -AsSecureString
    $env:DUEDILLY_MIGRATION_SANDBOX_PASSWORD = [System.Net.NetworkCredential]::new('', $integritySandboxSecret).Password

    .\.venv\Scripts\python.exe -m src.database.verify_storage_integrity --allow-rollback-fixture-writes
    if ($LASTEXITCODE -ne 0) { throw 'Storage integrity verification failed. Preserve the sandbox and fixture root.' }
} finally {
    Remove-Item Env:DUEDILLY_MIGRATION_SANDBOX_PASSWORD, Env:DUEDILLY_MIGRATION_SANDBOX_ID, Env:DUEDILLY_MIGRATION_SANDBOX_PORT, Env:DUEDILLY_DOCUMENT_STORAGE_ROOT -ErrorAction SilentlyContinue
    if ($null -ne $integritySandboxSecret) { $integritySandboxSecret.Dispose() }
    Remove-Variable integritySandboxSecret -ErrorAction SilentlyContinue
}
```

The existing admission safeguards verify sandbox identity, role, marker, isolation, catalog parity and application-table emptiness under the advisory lock. The harness uses an outer rollback transaction with savepoint-joined service sessions. One synthetic company, three documents and one association are expected during the exercise. The upload creates the initial link and exact replay reuses it. Repository lookup and fresh reconciliation must agree with the staged identity and canonical key. The association must retain a null predecessor, and all other application tables must stay empty.

Before recovery, the audit must report one healthy registered PDF, one missing registered PDF, one with mismatched digest and length, one potential orphan, one staging artifact and two unexpected paths. Both affected originals are first moved to separate files in the private fixture root. The mismatch is created by an exclusive write to the vacated canonical path. Exact resubmission restores the absent file and reuses its document ID. Resubmission for the corrupt fixture must fail while the mismatched bytes remain intact. The second audit expects two healthy registered PDFs and the same mismatch, candidate, staging artifact and unexpected paths. Table snapshots and artifact verification check that inspection preserves database rows and file contents.

After rollback, the harness rechecks revision `003`, catalog parity and all 18 empty application tables. It checks the exact retained manifest and full digest and byte length of each of seven files:

- Four canonical entries containing the healthy PDF, recovered PDF, unregistered synthetic PDF and intentionally mismatched bytes.
- `held-recovery-original.pdf` and `held-corrupt-original.pdf`, the two originals retained outside the canonical namespace.
- `.staging/document-synthetic.part`, the intentional staging artifact.

Preserve the entire root after either success or failure. A failure exits nonzero with a credential-safe diagnostic. Verify revision and emptiness independently before retrying with a fresh root. An orphan candidate has no abandonment or deletion authorization. Cleanup requires separate approval.

## Task 7.5 completion matrix

All eight subtasks are complete at their implemented MVP scopes.

| Task | Implemented capability | Offline evidence | Live evidence and remaining boundary |
|---|---|---|---|
| 7.5.1 | Content-addressed local NTFS design, coordinated recovery and authority boundaries | Design and contract review | Private ACLs and coordinated backup remain operator responsibilities. |
| 7.5.2 | Streaming SHA-256, exact byte length and canonical keys | Identity and key tests | Component live registration and lifecycle runs used these identities. |
| 7.5.3 | Protected read access and atomic no-overwrite publication | NTFS publication and parser-read tests | Synthetic PDFs published in prior live runs. Windows symbolic-link creation and power-loss durability remain unverified. |
| 7.5.4 | Global registration and digest reuse | Transaction and conflict regression coverage | Rollback-only registration and actual committed digest contention passed. |
| 7.5.5 | Explicit companies and company-document links | Link identity, replay and conflict coverage | Rollback-only association passed. Committed association contention remains unverified. |
| 7.5.6 | Upload orchestration, reconciliation and structural lineage | NTFS and mocked transaction coverage | Rollback-only lifecycle passed. Independent committed lifecycle and actual acknowledgement loss remain unverified. |
| 7.5.7 | Read-only integrity and bounded recovery inventory | NTFS fixtures and injected database, access and traversal failures. Limits, unsupported backends and unsafe objects are covered. | Task 7.5.8 verified actual PostgreSQL inventory findings, exact recovery and preservation of mismatched evidence. |
| 7.5.8 | Integrated storage verification through the public interfaces | Offline harness regressions and existing component tests | Authorized rollback-only run passed. Revision `003` remained intact, all 18 application tables were empty and seven filesystem artifacts were retained. |

Independent committed lifecycle behavior, committed association concurrency and network-level commit acknowledgement loss remain unverified. Power-loss durability remains unverified. Production object storage, coordinated backup and restore, retention and recovery policies, production append-only permissions and authorized repair remain deployment work. Local storage requires operator-managed ACLs. Source authenticity, reviewed company identity and financial approval remain independent of storage integrity. Potential orphan findings carry no deletion authority. Authorized revision writes require a separately reviewed evidence and audit contract. [Storage design](document_storage_design.md) · [Known limitations](known_limitations.md)

## Task 7.6 handoff

Task 7.6.1 implements the protected loader and extractor handoff for existing registered documents. [Protected managed ingestion](managed_ingestion.md)

The managed storage interfaces are ready for Task 7.6 ingestion evidence persistence. The pipeline must open one `storage.resolve(document.managed)` context around both text loading and table extraction. Use that same managed path for `load_pdf()` and for the table extractor's pdfplumber and PyMuPDF readers. Match the loader's digest to the registered identity and close all readers before releasing the guard. Keep the sanitized original locator separately as provenance and cite the registered document and persisted run, page and cell identities. Preserve existing parser behavior, coordinates and evidence links. Ingestion persistence remains future work. [Ingestion integration contract](document_storage_design.md#ingestion-integration-and-compatibility)
