# Task 7.4.4 · PostgreSQL integrity verification

## Verified results

**Task 7.4 is complete.** All seven migration stages passed on the isolated PostgreSQL 18.7 sandbox. Upgrades through `001`, `002` and `003` verified 12, 14 and 18 application tables and 10, 14 and 23 explicit indexes. Downgrades returned to 14, 12 and zero application tables. A direct upgrade restored 18 application tables and 23 explicit indexes, verified both late producer foreign keys, and committed at `003`.

The independently observed Task 7.4.4 run reported:

> Verified 45 valid fixtures and 59 expected PostgreSQL rejections. Fixtures rolled back. Revision 003 is unchanged and all 18 application tables are empty.

The latest offline baseline is **483 passed and one skipped**. The skipped test was the opt-in PostgreSQL connectivity test. `pip check` reported no broken requirements.

## Investigation of the referenced-company delete failure

The operator's follow-up run reported SQLSTATE `23001` and constraint `fk_company_documents_company` for the referenced-company deletion. PostgreSQL rejected the deletion as intended. The harness had expected the pre-18 SQLSTATE `23503` for this parent-side RESTRICT action. PostgreSQL 18 emits `23001` (`restrict_violation`) for parent-side `ON DELETE RESTRICT` and `ON UPDATE RESTRICT` rejections. Invalid child references still emit `23503` (`foreign_key_violation`). [PostgreSQL 18 error codes](https://www.postgresql.org/docs/18/errcodes-appendix.html) · [PostgreSQL documentation discussion](https://www.mail-archive.com/pgsql-docs%40lists.postgresql.org/msg07644.html)

The case deletes synthetic `companies.id = 1` and now expects SQLSTATE `23001` from `fk_company_documents_company`. The fixtures insert `company_documents(company_id=1, document_id=1)`. The ORM and migration revisions define four restrictive company FKs:

| Foreign key | Fixture references company 1 |
|---|---|
| `fk_company_documents_company` | Yes, through the synthetic document link. |
| `fk_statement_sets_company` | No. Source-set company IDs are SQL NULL by the core CHECK. |
| `fk_financial_records_company` | No. Synthetic financial records leave the company projection SQL NULL. |
| `fk_validation_results_company` | No. Synthetic observations leave the company projection SQL NULL. |

The document-link FK is the only applicable constraint for the delete and for the company ID update, which now also expects `23001`. These are the only parent-side RESTRICT cases among the 59 rejections. The PostgreSQL 18 harness checks one exact SQLSTATE per case. The participant-input rejection is a separate intentional overlap and accepts only `fk_validation_result_records_input` or `fk_validation_result_records_basis_result`, in either case with SQLSTATE `23503`. The other scoped FK rejection cases retain their individual expected constraints.

The harness reports structured SQLSTATE, constraint and column names when available, with format validation and credential-safe diagnostics. The delete still fails verification if PostgreSQL accepts it, reports another constraint, omits the expected constraint name, or returns a different SQLSTATE. Offline regression tests distinguish parent RESTRICT from invalid child references and verify outer rollback on a simulated mismatch. The authorized live rerun passed all 59 rejection checks with the corrected expectation.

## Run on the already migrated sandbox

Use the existing marked sandbox with ID `651294fc74254526ba2d491ec7212690` at `127.0.0.1:55433`. Set the existing sandbox ID, port and password variables in the same PowerShell process. Enter the password privately. Keep the regular development and testing databases on port 5433 outside this workflow.

```powershell
$env:DUEDILLY_MIGRATION_SANDBOX_ID = '651294fc74254526ba2d491ec7212690'
$env:DUEDILLY_MIGRATION_SANDBOX_PORT = '55433'
$sandboxSecret = Read-Host 'Disposable migration login password' -AsSecureString
$env:DUEDILLY_MIGRATION_SANDBOX_PASSWORD = [System.Net.NetworkCredential]::new('', $sandboxSecret).Password
try {
    .\.venv\Scripts\python.exe -m src.database.verify_integrity --allow-live-fixture-writes
} finally {
    Remove-Item Env:DUEDILLY_MIGRATION_SANDBOX_PASSWORD -ErrorAction SilentlyContinue
    $sandboxSecret.Dispose()
}
```

Close other sandbox clients first. The harness checks the existing marker, actual database and both roles, port and address, ownership, effective isolation and dedicated privileges. It takes the same transaction-scoped advisory lock as the migration harness. The catalog must match revision `003`, all 18 application tables, 23 explicit indexes and both late producer FKs. It compares types, defaults, identity settings and named constraints using the existing PostgreSQL catalog verifier. Any application row blocks fixture insertion. Catalog comparisons use temporary reference objects inside a rolled-back savepoint.

## Synthetic fixture coverage

The live run is configured for 45 valid synthetic rows and 59 expected rejections. Two source graphs share a synthetic validation batch. A third input in a second batch gives a distinct batch scope. The fixtures use explicit IDs, UUIDs, made-up locators and digests, the default `needs_review` state, and an exact Decimal with 30 fractional digits. An immutable-draft participant omits its record reference while another pins a same-cell version. The extraction failure supplies a SQL NULL snapshot. An explicit JSON null token is tried separately. Values exist only to exercise database constraints.

| Table | Accepted fixture and representative rejection checks |
|---|---|
| `companies` | Synthetic legal names. Reject duplicate PK, a null name, and deleting or updating a company ID still referenced by a document link. |
| `documents` | Separate synthetic binary digests. Reject duplicate content and a short hash. |
| `company_documents` | Issuer link with absent predecessor accepted. Reject self-revision and a missing same-company predecessor. |
| `ingestion_runs` | Loaded attempts with document, metadata and page count. Reject missing page count, invalid status, or array configuration where an object is required. |
| `run_pages` | Positive one-based pages, including empty page text. Reject page zero. |
| `statement_sets` | Run-local source keys can recur in another run. Reject a duplicate key in the same run and a company binding on a core source set. |
| `statements` | Scoped set and positive page array. Reject a set from another run and an empty page array. |
| `statement_detections` | Linked detections and a notes detection with null statement. Reject a page or statement from another run and linked notes. |
| `table_blocks` | Valid rectangle, page, rotation and statement. Reject a statement in another run and invalid rotation. |
| `table_rows` | Valid ordered rectangle and JSON array. Reject reversed corners and explicit JSON null where the evidence must be an array. |
| `table_columns` | Value role and an absent header pair. Reject unsupported role and a half-specified header. |
| `table_cells` | Same-block row and column with an eligible reported token. Reject cross-block parents, incompatible eligibility, wrong coordinate count or array lower bound, and nonfinite geometry. |
| `financial_extraction_runs` | Complete snapshot and failed extraction with SQL NULL snapshot. Reject absent completed snapshot and JSON null where a snapshot object or SQL NULL is required. |
| `financial_records` | First versions, an explicit same-cell successor, exact Decimal and `needs_review` default. Reject cross-cell predecessor, wrong extraction or observation producer, duplicate version or predecessor, NaN, both infinities, zero multiplier, infinite or reversed reporting dates, and `approved`. |
| `validation_runs` | Distinct synthetic batches, including a multi-document batch. Reject unsupported comparison status and wrong stage shape. |
| `validation_run_inputs` | Accepted inputs and an unavailable input without extraction. Reject wrong accepted digest length and duplicate accepted identity within a batch. |
| `validation_results` | Observation, comparative group and comparative pair. Reject missing input, pair without a parent, and reconciliation without an outcome. |
| `validation_result_records` | Exact observation anchors with and without record versions. Reject invalid owning result, batch input, basis or same-cell record, and invalid role or singleton ordinal. |

Expected SQLSTATEs are `23502` for NOT NULL, `23503` for invalid child references, `23001` for PostgreSQL 18 parent-side RESTRICT actions, `23505` for primary or unique keys, and `23514` for CHECK constraints. The harness also checks the expected constraint or required column. The invalid participant input can fail either of two specifically named FKs because both enforce its scope. Any unrelated error or accepted invalid row fails verification.

## Transaction and permission boundaries

Valid fixtures are inserted and read back in a savepoint inside an outer transaction. Each expected violation uses its own savepoint so PostgreSQL's failed-statement state does not interrupt subsequent checks. The fixture savepoint and outer transaction are always rolled back. The harness verifies emptiness and catalog parity again after successful execution and rollback. It uses neither blanket cleanup nor sequence resets. Explicit fixture IDs avoid consuming identity values. If a future fixture uses a sequence, its advancement may survive rollback.

PostgreSQL enforces physical relationships, CHECK predicates, exact numeric storage, restrictive FK actions and scoped uniqueness. The future controlled persistence service still owns source coverage and evidence matching, JSON draft membership, reconciliation of payload projections, verified company binding, retry fingerprints, and version-head locking and contiguity. The sandbox login owns its database, so this run cannot establish production append-only privileges. Read-only ORM relationships do not prevent direct SQL updates. Authorized human review remains deferred.
