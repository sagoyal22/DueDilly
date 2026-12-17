# Task 7.6.5 · End-to-end ingestion persistence verification

**Task 7.6.5 and the Task 7.6 ingestion evidence persistence milestone are complete at the implemented MVP scope.** Both authorized live modes, synthetic and Mold-Tek, passed on PostgreSQL 18.7 in the existing isolated sandbox on port `55433`. Service sessions used savepoints inside an outer rollback transaction. Committed ingestion contention and network-level commit acknowledgement loss remain unverified.

The full offline suite finished with **800 passed and two skipped** after the output correction, with SQLAlchemy warnings treated as errors. The skips were opt-in PostgreSQL connectivity and unavailable Windows symbolic-link creation. `pip check` passed. Both local report digests matched the saved baselines during harness preparation.

## Authorized runbook

Use the existing sandbox on port `55433` at revision `003`. Close other clients and prepare a new, empty, private NTFS directory for each run. Restrict access to the operator, SYSTEM and authorized administrators. From the repository root, choose one mode in the following PowerShell block and supply the existing private credential when prompted. Keep the two fixture roots separate.

```powershell
$ingestionSandboxSecret = $null
try {
    $env:DUEDILLY_MIGRATION_SANDBOX_ID = '651294fc74254526ba2d491ec7212690'
    $env:DUEDILLY_MIGRATION_SANDBOX_PORT = '55433'
    $ingestionSandboxSecret = Read-Host 'Existing disposable sandbox login password' -AsSecureString
    $env:DUEDILLY_MIGRATION_SANDBOX_PASSWORD = [System.Net.NetworkCredential]::new('', $ingestionSandboxSecret).Password

    # Synthetic-only mode
    $env:DUEDILLY_DOCUMENT_STORAGE_ROOT = 'C:\DueDillyPrivate\ingestion-synthetic-rollback'
    .\.venv\Scripts\python.exe -m src.database.verify_ingestion_persistence --allow-rollback-fixture-writes

    # For a separately authorized Mold-Tek run, replace the two lines above with these:
    # $env:DUEDILLY_DOCUMENT_STORAGE_ROOT = 'C:\DueDillyPrivate\ingestion-moldtek-rollback'
    # .\.venv\Scripts\python.exe -m src.database.verify_ingestion_persistence --allow-rollback-fixture-writes --allow-moldtek-report-registration

    if ($LASTEXITCODE -ne 0) { throw 'Ingestion verification failed. Preserve the sandbox and fixture root for inspection.' }
} finally {
    Remove-Item Env:DUEDILLY_MIGRATION_SANDBOX_PASSWORD, Env:DUEDILLY_MIGRATION_SANDBOX_ID, Env:DUEDILLY_MIGRATION_SANDBOX_PORT, Env:DUEDILLY_DOCUMENT_STORAGE_ROOT -ErrorAction SilentlyContinue
    if ($null -ne $ingestionSandboxSecret) { $ingestionSandboxSecret.Dispose() }
    Remove-Variable ingestionSandboxSecret -ErrorAction SilentlyContinue
}
```

The report mode checks exact local paths and full report digests against saved evidence before opening PostgreSQL. It reads the two public reports in `data/raw/moldtek` and uses opaque submitted locators for ingestion. File bytes are processed locally. No company association is required for either mode.

### Verified synthetic results

The harness registers one synthetic document. It verifies exact replay, UUID conflict rejection, a second intentional run, deterministic history and retrieval, and a partial run retaining loaded pages and detections after a simulated extraction-stage failure. A missing registered ID creates a failed attempt with no accepted PDF evidence. The late failure injects a malformed reported cell during flush and checks that no rows from its attempt remain. A separately scoped page mutation checks that a graph seal rejects inconsistent stored evidence. Rolling back that savepoint restores the original successful graph.

Before the final rollback, the synthetic mode verified one document, four ingestion runs, three pages, three statement sets, two statements, three detections, two blocks, four rows, six columns and twelve cells. The two complete runs contained table evidence. The harness also verified exact replay, conflict rejection, rollback after a late write failure, partial and failed outcomes, and detection of a broken graph seal.

### Verified Mold-Tek results

The report mode verified two document rows and two baseline ingestion runs, one per report. Both protected captures matched saved extraction evidence after elapsed timings were excluded and both display path fields were normalized to the registered logical key. Exact replay in synthetic mode checked the original captured measurements.

| Report | Pages | Sets | Statements | Detections | Blocks | Rows | Columns | Value slots | Eligible | Ineligible | Label and note cells | Total cells |
|---|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|
| FY 2023–24 | 198 | 1 | 4 | 52 | 10 | 174 | 48 | 567 | 205 | 362 | 244 | 811 |
| FY 2024–25 | 202 | 1 | 4 | 53 | 10 | 159 | 47 | 451 | 199 | 252 | 228 | 679 |
| **Total** | **400** | **2** | **8** | **105** | **20** | **333** | **95** | **1,018** | **404** | **614** | **472** | **1,490** |

Detection, row and column counts come from the saved source results and are recomputed by the harness. Round-trip checks compare page text, scope evidence, source ordering, parent IDs, cell text and classification, original geometry and rotation, warnings and eligibility. Every value, label and note cell must retain its exact run-scoped `CellIdentity` mapping.

### Observed Mold-Tek output correction

The successful Mold-Tek run checked **1,018 value slots, 404 eligible, 614 ineligible, 472 label and note cells, and 1,490 total cells** against the retrieved PostgreSQL graphs before printing the summary. Its formatter labeled the total value slots as eligible and the eligible count as ineligible. The formatter now prints all three value counts using named fields. The per-cell round-trip comparison and aggregate baseline assertion already ran on the correct fields. The run also reported successful rollback, revision `003`, all 18 application tables empty and retained PDFs verified. The reporting fix requires no live rerun.

### Final state

Both modes rolled back all database fixture rows and confirmed revision `003`, catalog parity and all 18 empty application tables in a fresh transaction. The synthetic run retained one managed PDF and the report run retained two. The harness verified the retained manifest, empty staging and the full SHA-256 and byte length of each retained PDF. Filesystem publication survives database rollback. Both sandboxes and all retained artifacts were preserved. Any cleanup requires separate authorization.

## Task 7.6 completion matrix

All five subtasks are complete at their implemented MVP scopes.

| Task | Implemented boundary | Verification evidence |
|---|---|---|
| 7.6.1 | One protected managed PDF for the loader and table readers | Offline NTFS guard and parser lifecycle tests. Live protected capture matched saved evidence for both reports. |
| 7.6.2 | Run, page, set, statement and detection mappings | Offline mapping tests and live PostgreSQL round trips in both modes. |
| 7.6.3 | Table, row, column and cell mappings | Offline mapping coverage and live retrieval parity for all 1,490 Mold-Tek cells. |
| 7.6.4 | Complete transaction, UUID replay, graph seal and retrieval | Offline commit uncertainty simulation and live savepoint-based replay, conflict, rollback and seal checks. |
| 7.6.5 | Executable synthetic and public-report verification | Both authorized live modes passed. The reporting correction has offline regression coverage. |

## Task 7.7 handoff

The sealed ingestion graph is ready as input to Task 7.7. Use the selected run ID and its reconstructed `CellIdentity` map to resolve each exact persisted cell. Preserve the immutable source graph, raw values, exclusions and review indicators. Store derived financial interpretations as versioned records linked to their exact source cells. Validation lineage must preserve the precise financial version or immutable draft and the evidence used by each result. Company binding and financial approval require their separate evidence and authorized review workflows. [Database design](database_design.md)
