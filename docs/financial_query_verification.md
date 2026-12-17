# Task 7.9.3 financial query verification

Task 7.9.3 and the Task 7.9 queries, indexes and retrieval milestone are complete at their implemented MVP scopes. The consolidated authorized PostgreSQL run passed on port 55433. It included synthetic historical-version checks and the Mold-Tek runtime and benchmark captures.

## Authorized execution

Use the running rollback-only sandbox on port 55433, run ID `651294fc74254526ba2d491ec7212690`, at revision 003. Prepare a fresh empty private NTFS directory for each invocation with access restricted to the operator, SYSTEM and authorized administrators. Supply the existing private sandbox password through the prompt. Use one command at a time from the repository root.

```powershell
$querySandboxSecret = $null
try {
    $env:DUEDILLY_MIGRATION_SANDBOX_ID = '651294fc74254526ba2d491ec7212690'
    $env:DUEDILLY_MIGRATION_SANDBOX_PORT = '55433'
    $querySandboxSecret = Read-Host 'Existing disposable sandbox login password' -AsSecureString
    $env:DUEDILLY_MIGRATION_SANDBOX_PASSWORD = [System.Net.NetworkCredential]::new('', $querySandboxSecret).Password

    # Synthetic-only verification
    $env:DUEDILLY_DOCUMENT_STORAGE_ROOT = 'C:\DueDillyPrivate\query-synthetic-rollback'
    .\.venv\Scripts\python.exe -m src.database.verify_financial_persistence --allow-rollback-fixture-writes --verify-queries

    # Consolidated synthetic and Mold-Tek verification. Replace the two lines above with these.
    # $env:DUEDILLY_DOCUMENT_STORAGE_ROOT = 'C:\DueDillyPrivate\query-moldtek-rollback'
    # .\.venv\Scripts\python.exe -m src.database.verify_financial_persistence --allow-rollback-fixture-writes --allow-moldtek-report-registration --verify-queries

    if ($LASTEXITCODE -ne 0) { throw 'Query verification failed. Preserve the sandbox state and fixture files for inspection.' }
} finally {
    Remove-Item Env:DUEDILLY_MIGRATION_SANDBOX_PASSWORD, Env:DUEDILLY_MIGRATION_SANDBOX_ID, Env:DUEDILLY_MIGRATION_SANDBOX_PORT, Env:DUEDILLY_DOCUMENT_STORAGE_ROOT -ErrorAction SilentlyContinue
    if ($null -ne $querySandboxSecret) { $querySandboxSecret.Dispose() }
    Remove-Variable querySandboxSecret -ErrorAction SilentlyContinue
}
```

Admission uses the existing marker, role, port, revision, catalog parity, empty-table checks and cooperating-runner lock. Synthetic rows are rolled back to a savepoint before either completion or Mold-Tek registration. The final outer rollback and fresh admission verify revision 003, catalog parity and all 18 empty application tables. File verification checks the full SHA-256, byte length, expected file inventory and empty staging. The consolidated mode retains one synthetic PDF and two managed Mold-Tek PDFs. Synthetic-only verification retains one synthetic PDF. Preserve all files and use separate authorization for cleanup.

On failure, retain terminal output and the fixture directory. The command still attempts the shared rollback, database final-state and file checks when it has admitted the sandbox. A persistence inventory printed before a later query failure does not establish successful query verification. Require exit status zero and the final public-query success line. Preserve the existing sandboxes and artifacts.

## Verified query results

- Synthetic history returns one current record and two exact historical versions. The older record retains its original producer and original normalized value. A normalized-only current query returns zero rows once the newer unresolved version is the head.
- Mold-Tek current pagination returns exactly 404 IDs across two documents, with one version per source cell. Exact record and current-cell lookups preserve the selected version. Document, ingestion, extraction, canonical account, statement and period queries agree with the fixture inventory. Fiscal coverage is 385 verified, 15 partial and four unresolved. Approved-only retrieval returns zero.
- All 404 citations and original producer lookups match the captured records, source identities, digest, reported precision and available geometry. Printed page labels remain null. The opt-in page-text read matches its exact stored page.
- Runtime and benchmark each return 875 findings and 1,779 draft participant relationships. Each retains four comparative discrepancies, two potential reclassifications and 60 reconciliations. A source-associated finding can cite the cell of a materialized record while its exact record participant ID stays null.

The terminal reported 404 current records, 404 exact source citations, 404 original producers, and 875 findings and 1,779 draft participant relationships per validation mode. The combined totals are 1,750 findings and 3,558 participant relationships. Runtime created 404 version-1 records and benchmark reused the same records. The harness also passed the synthetic historical-version assertions above.

The final checks confirmed rollback, unchanged revision 003, catalog parity, all 18 application tables empty, and verification of the retained managed PDFs. The query fixture root was `C:\Users\saniya\AppData\Local\DueDilly\query-rollback-c0a4111980e64e55a742ec7a5d79811c`. Its ACLs were restricted to the operator, SYSTEM and Administrators.

## Plan assessment

The command profiles the actual parameterized SELECTs issued by representative public reads and executes `EXPLAIN (ANALYZE, BUFFERS, FORMAT JSON)` inside the disposable fixture transaction. The consolidated mode profiles synthetic current-cell selection plus Mold-Tek current records, account and period, document, continuation page, citation, producer source and result joins, finding continuation and batch participant retrieval. Terminal lines prefixed `QUERY PLAN` retain planning and execution times, scan and join operators, estimated and actual rows and loops, sort method and space, buffer blocks, and the actual index names. SQL text, bound values, plan filters and output expressions are omitted.

| Query | Planning (ms) | Execution (ms) | Shared hit blocks |
|---|---:|---:|---:|
| Synthetic current cell | 6.560 | 1.166 | 31 |
| Current financial records | 73.980 | 167.725 | 8,824 |
| Account and period | 49.300 | 1.941 | 89 |
| Document | 69.497 | 97.407 | 9,861 |
| Current record pagination | 65.728 | 150.348 | 7,291 |
| Source citation | 3.838 | 0.496 | 24 |
| Producer source join | 1.658 | 0.423 | 24 |
| Exact validation producer | 0.558 | 0.416 | 7 |
| Validation finding pagination | 0.340 | 4.823 | 94 |
| Participant retrieval | 3.904 | 28.041 | 825 |

All ten plans reported zero shared-block disk reads and zero temporary-block reads or writes. These are individual cached PostgreSQL measurements from the rollback fixture. Application latency distributions and production capacity remain unmeasured. No table statistics refresh was performed, and estimates can diverge from actual rows for temporary fixtures.

The plans used existing primary-key, unique-constraint and explicit indexes. Exact citation and producer lookups used keyed access with 24 shared hits for the source join and seven for the exact producer. Current-head selection used the unique `(cell_id, version_no)` index. The summarized verification evidence identifies the observed index classes and the cell/version index. The timing table alone does not identify individual explicit index names by query.

Broad current, document and continuation queries showed cardinality estimation discrepancies and repeated joins. Document filtering produced 2,050 intermediate rows before narrowing to 205. Those paths are candidates for reviewing join order, early source narrowing and the cost of resolving current heads during pagination. Any rewrite must preserve head selection before mutable filters. Broad account and period filters still lack direct leading-key coverage in the company-led financial index. The selective account-and-period fixture executed in 1.941 ms, so the structural gap alone does not warrant an additional index.

## Revision 003 index coverage

This catalog and query-shape matrix identifies available coverage. The observed choices from the live run are summarized above. Primary and unique constraints supply indexes in addition to the 23 explicit indexes.

| Read path | Existing index coverage | Structural limits |
|---|---|---|
| Exact record, current head and history | Financial record primary key on `id`. Unique `(cell_id, version_no)` supports same-cell newer-version checks. Unique `(cell_id, id)` supports exact record-cell references. | Global current pagination uses record ID order and a separate same-cell check. The head key alone cannot satisfy the final global order. |
| Company association and document | Company-document primary key `(company_id, document_id)`, explicit reverse index, and ingestion run document-history index. | Company membership is a catalog link. The financial index led by `reporting_company_id` does not represent that membership. |
| Ingestion and extraction filters | Ingestion PK and extraction PK, extraction ingestion-history index, and financial-record extraction-run index. | The extraction predicate applies to the selected version. It cannot restrict which versions are considered in the same-cell head check. |
| Account, period and statement | `ix_financial_records_company_account_period` leads with reporting-company ID. Statements have `(run_id, set_id, statement_type)`. | Global account/period filters lack a leading-key match on the financial index. Standalone statement-type filtering cannot rely on the run/set-leading index. Skip scans or other plan choices require measured evidence. |
| Source citation | Source cell, row, column, block, statement, set and document PKs. Composite unique source ancestry keys and the run-page PK `(run_id, page_number)` support exact joined evidence. | Optional text intentionally reads one page. No complete PDF or extraction snapshot is loaded. |
| Producer | Validation result PK `(validation_run_id, result_no)` and its wider exact-anchor unique key. Input PK `(validation_run_id, input_ordinal)` and wider unique key including extraction. | Producer evidence is pinned to its stored run and result independently of later validation runs. |
| Finding pagination and filters | Validation result PK matches the cursor order. Explicit indexes include run/family/outcome/result number, cell/run, run/parent/result number, and the partial observation anchor. | A global family, outcome or rule filter has no leading match in the run-led index. JSONB nested check and blocker predicates have no GIN index. |
| Participant retrieval | Participant PK `(validation_run_id, result_no, role, ordinal)`, explicit run/basis and run/input indexes, partial exact financial-record index, and input extraction/run index. | The result-first key supports a bounded batch with ordered roles. A shared-cell predicate is broader than an exact record lookup. |

No index changes are required for MVP closure. Defer query and index optimization until representative application workloads and larger datasets establish the recurring costs of broad joins and pagination. Consider write and storage overhead before adding indexes.

## Completion and Task 7.10 handoff

| Task | MVP completion evidence |
|---|---|
| 7.9.1 Financial query interfaces and filtering | Complete. Offline regression coverage and live current, historical and filtered reads. |
| 7.9.2 Source lineage and validation evidence retrieval | Complete. Offline mapping and live exact citation, producer, finding and participant retrieval. |
| 7.9.3 Index review, query performance and verification | Complete. Consolidated rollback-only run passed and all ten representative plans were captured. |

Task 7.10 consolidated the existing end-to-end storage, ingestion, financial persistence and query evidence. The integration guide records the public workflow, recovery boundaries and Task 8 analytical input contract. Concurrent pagination and production-scale query performance remain unverified. [Persistence integration](persistence_integration.md)

## Offline verification

The full default suite passed 898 tests with two skips and SQLAlchemy warnings treated as errors. The skipped cases were opt-in PostgreSQL and unavailable Windows symbolic-link creation. `pip check` passed. Offline regressions cover pagination, original producer identities, bound plan capture, authorization, synthetic rollback ordering and final artifact checks.
