# Task 7.7.5 financial persistence verification

Task 7.7.5 and the Task 7.7 financial and validation persistence milestone are complete at their implemented MVP scopes. Both authorized live runs passed in the existing rollback-only PostgreSQL sandbox on port 55433.

## Run on the existing sandbox

Use the marked rollback-only sandbox on port 55433, run ID `651294fc74254526ba2d491ec7212690`, at revision 003. Close other clients. Prepare a fresh empty private NTFS directory for each mode with access restricted to the operator, SYSTEM and authorized administrators. Run one mode at a time from the repository root. Substitute the directory path for the mode being run.

```powershell
$financialSandboxSecret = $null
try {
    $env:DUEDILLY_MIGRATION_SANDBOX_ID = '651294fc74254526ba2d491ec7212690'
    $env:DUEDILLY_MIGRATION_SANDBOX_PORT = '55433'
    $financialSandboxSecret = Read-Host 'Existing disposable sandbox login password' -AsSecureString
    $env:DUEDILLY_MIGRATION_SANDBOX_PASSWORD = [System.Net.NetworkCredential]::new('', $financialSandboxSecret).Password

    # Synthetic mode
    $env:DUEDILLY_DOCUMENT_STORAGE_ROOT = 'C:\DueDillyPrivate\financial-synthetic-rollback'
    .\.venv\Scripts\python.exe -m src.database.verify_financial_persistence --allow-rollback-fixture-writes

    # Separately authorized Mold-Tek mode. Replace the two lines above with these.
    # $env:DUEDILLY_DOCUMENT_STORAGE_ROOT = 'C:\DueDillyPrivate\financial-moldtek-rollback'
    # .\.venv\Scripts\python.exe -m src.database.verify_financial_persistence --allow-rollback-fixture-writes --allow-moldtek-report-registration

    if ($LASTEXITCODE -ne 0) { throw 'Financial verification failed. Preserve the sandbox and fixture directory for inspection.' }
} finally {
    Remove-Item Env:DUEDILLY_MIGRATION_SANDBOX_PASSWORD, Env:DUEDILLY_MIGRATION_SANDBOX_ID, Env:DUEDILLY_MIGRATION_SANDBOX_PORT, Env:DUEDILLY_DOCUMENT_STORAGE_ROOT -ErrorAction SilentlyContinue
    if ($null -ne $financialSandboxSecret) { $financialSandboxSecret.Dispose() }
    Remove-Variable financialSandboxSecret -ErrorAction SilentlyContinue
}
```

The harness checks the sandbox marker, role, revision, catalog parity and empty application tables, and acquires the cooperating-runner lock before writing. Report mode verifies the full local PDF digests against the saved ingestion evidence. The report loader and table extractor use the protected managed copies. The benchmark helper opens the managed paths while storage guards are held. A fixture failure still triggers outer rollback and the final admission and retained-file checks. Keep all published artifacts even if a run fails. Cleanup requires separate authorization. Error output omits connection strings, SQL parameters and file contents.

## Verified synthetic result

The terminal reported successful lineage, replay, append and late rollback. The harness also checked both PostgreSQL producer foreign keys, stale-head rejection, retrieval of historical versions and exact replay after a later version existed. The append used a separate validation evaluation with an explicit empty unit declaration override. It preserved the reported amount and left normalization unresolved. The harness checked three validation runs, three ordered inputs, 57 validation results, 54 participant rows and two record versions for one source cell before rollback. These counts were harness assertions.

The verified synthetic PDF was retained under `C:\Users\saniya\AppData\Local\DueDilly\financial-rollback-09f95f9bd2124636b82f3f0ddf7f6159`.

## Verified Mold-Tek result

The terminal reported 400 pages, eight statements, 20 blocks and 1,490 cells. Of those cells, 1,018 were value slots (404 eligible and 614 ineligible) and 472 were label or note cells. It also reported 404 drafts, 614 exclusions, zero assembly failures, 875 validation results and 1,779 participant rows per mode, and 404 version-1 records created and reused.

The combined totals of 1,750 validation results and 3,558 participant relationships are derived from the per-mode counts. The harness also checked both totals against PostgreSQL before rollback. The remaining inventory figures below come from harness assertions.

| Table or evidence | Rows before fixture rollback |
|---|---:|
| Documents, ingestion runs, financial extraction runs | 2 each |
| Run pages | 400 |
| Statement sets | 2 |
| Statements | 8 |
| Detections | 105 |
| Table blocks | 20 |
| Table rows | 333 |
| Table columns | 95 |
| Table cells | 1,490 |
| Validation runs | 2 |
| Validation run inputs | 4 |
| Validation results | 1,750 |
| Validation result records | 3,558 |
| Financial records | 404 |
| Companies and company-document links | 0 each |

The 1,490 cells include 1,018 value slots (404 eligible and 614 ineligible) and 472 label and note cells. The extraction snapshots contain 404 drafts, 614 exclusions and zero assembly failures. Each validation mode has 875 results, 404 producers and 1,779 participant rows, including 60 reconciliation findings with 180 participant, 138 operand and 39 reported-term slots. Each mode has 404 normalized observations, 385 verified periods and 19 incomplete periods, 396 INR lakh conversions, eight INR-per-share observations, four discrepancies, two potential reclassifications and zero approvals.

Runtime created 404 version-1 records on distinct source cells. Benchmark-assisted validation persisted separate evidence and reused those exact 404 record IDs without adding any versions. The harness verified exact replay and null financial record references for draft participants. It verified both retained managed PDFs by full SHA-256 and byte length. The recovered terminal transcript records the Mold-Tek fixture root as `C:\Users\saniya\AppData\Local\DueDilly\financial-moldtek-rollback-a903b4cd0fad4507b009665fa200ab7f`. Its ACLs were restricted to the operator, SYSTEM and Administrators.

Both terminal summaries reported that the fixtures rolled back, revision 003 was unchanged, all 18 application tables were empty and the retained managed PDFs were verified. Final catalog parity and empty staging were also checked by the harness. Service sessions used savepoints inside an outer rollback transaction. Independent committed financial contention and network-level commit acknowledgement loss remain unverified.

## Task 7.7 completion matrix

| Task | Implemented scope | Verification status |
|---|---|---|
| 7.7.1 | Immutable extraction runs and draft snapshots | Complete. Offline mapping and live snapshot round trips. |
| 7.7.2 | Draft projection, source identity and version history | Complete. Live source verification and synthetic historical retrieval. |
| 7.7.3 | Validation inputs, results and exact producers | Complete. Live producer checks and participant coverage. |
| 7.7.4 | Atomic graph, materialization, replay and retrieval | Complete. Live savepoint-based append, replay and late rollback. |
| 7.7.5 | Executable rollback-only verification | Complete. Both authorized live modes passed. |

## Task 7.8 handoff

Audit and consolidate the transaction, idempotency and versioning behavior already implemented in Tasks 7.5–7.7. Use the existing evidence for document registration and reuse, upload reconciliation, ingestion graph seals, financial replay with pinned record IDs, append under cell locks and rollback after late failures. Distinguish the committed document-registration contention test from savepoint-based association, ingestion and financial verification. Review the remaining contention and commit-uncertainty gaps before proposing changes.

Carry forward immutable source evidence, exact validation and financial version identities, draft participant semantics and readiness blockers. Historical financial record evaluation inputs, reviewed company binding, authorized financial approval, historical import and production append-only permissions remain deferred. Supersession and certified retrieval remain outside the implemented scope.

## Offline verification

The final offline baseline was 861 tests passed and two skipped, with SQLAlchemy warnings treated as errors. The opt-in PostgreSQL and Windows symbolic-link cases were skipped. `pip check` passed. Both Mold-Tek modes also matched the saved evidence using offline source and financial mappings.
