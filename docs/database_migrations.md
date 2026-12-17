# DueDilly initial PostgreSQL migrations

Task 7.4.2 implements three linear Alembic revisions. The revision files use explicit Alembic operations and local PostgreSQL column definitions, defaults, constraints and indexes. They can be rendered independently of future ORM changes. The shared metadata in the Alembic environment remains available for drift checks. [Database design](database_design.md)

## Revision chain

| Revision | Predecessor | Application tables introduced | Cumulative application tables |
|---|---|---|---:|
| [001](../alembic/versions/001_source_and_ingestion.py) | Base | `companies`, `documents`, `company_documents`, `ingestion_runs`, `run_pages`, `statement_sets`, `statements`, `statement_detections`, `table_blocks`, `table_rows`, `table_columns`, `table_cells` | 12 |
| [002](../alembic/versions/002_financial_interpretation.py) | `001` | `financial_extraction_runs`, `financial_records` | 14 |
| [003](../alembic/versions/003_validation_infrastructure.py) | `002` | `validation_runs`, `validation_run_inputs`, `validation_results`, `validation_result_records` | 18 |

`003` adds `fk_financial_records_producer_input` and `fk_financial_records_producer_result` after their target tables and scoped unique keys exist. The constraints are immediate, with restrictive update and deletion behavior. Keep materialization disabled at `002`; enable it only after both keys are installed and the controlled writer exists. The financial record review CHECK admits only `needs_review`. The historical baseline of 404 withheld observations and zero approvals is unchanged by these schema definitions.

The complete application schema includes 23 explicit indexes. PostgreSQL supplies additional indexes for primary and unique keys. The revisions preserve native JSONB, ARRAY, UUID, BYTEA, unconstrained NUMERIC and timezone-aware types, plus the documented defaults and NULL checks. PostgreSQL built-ins cover all CHECK expressions. No helper functions or extensions are prerequisites. Alembic manages its own `alembic_version` table separately from the application count.

Downgrades reverse table order. `003` removes both producer FKs before dropping validation tables, `002` then removes financial tables, and `001` removes ingestion and document tables. Each downgrade uses explicit drops without `CASCADE`. PostgreSQL removes a dropped table's own indexes along with it. These downgrades destroy the removed tables' data and are intended for explicitly authorized disposable database testing. Production recovery needs a separately reviewed recovery plan.

## Offline verification

Run from the repository root in PowerShell. These commands emit SQL without loading database settings or opening a connection. Generated SQL is not bound to a database by the target flag.

```powershell
.\.venv\Scripts\python.exe -m alembic -x target=testing upgrade base:001 --sql
.\.venv\Scripts\python.exe -m alembic -x target=testing upgrade 001:002 --sql
.\.venv\Scripts\python.exe -m alembic -x target=testing upgrade 002:003 --sql
.\.venv\Scripts\python.exe -m alembic -x target=testing upgrade head --sql
.\.venv\Scripts\python.exe -m alembic -x target=testing -x allow_downgrade=yes downgrade head:base --sql
```

The three upgrade previews create 12, two and four application tables and 10, four and nine explicit indexes respectively. The full preview creates all 18 and 23 explicit indexes, with both late FKs after the validation tables. The downgrade preview removes both FKs and reverses all 18 table creations. The tests check the single linear history, absence of deferred tables and destructive upgrade statements, target safeguards, and the named PostgreSQL table, index, and late FK definitions against ORM metadata. No ORM discrepancies were identified. No SQL was executed against PostgreSQL.

The default suite finished with 438 passed and one skipped in 13.09 seconds, with SQLAlchemy warnings treated as errors. The skipped test was the opt-in PostgreSQL connectivity test. `pip check` reported no broken requirements.

## Disposable migration verification

Task 7.4.3 supplies a harness for a separate, freshly initialized PostgreSQL 18 instance. Use a separate data directory and a loopback-only IPv4 listener, for example on 55433, with SCRAM authentication set on that instance. Obtain authorization to start the instance and provision its role and database. The existing server on 5433 and its security configuration are outside this workflow.

### Manual provisioning after approval

Choose and record one lowercase hex ID for each run. For example, `[Guid]::NewGuid().ToString('N')` generates 32 characters. Connect to the separate instance as its administrator using `psql -X -h 127.0.0.1 -p 55433 -U postgres -d postgres -W`. Independently confirm the instance uses the intended disposable data directory with `SHOW data_directory;`. In `psql`, replace the placeholder ID below with the recorded ID. Run the commands outside an explicit transaction.

```sql
\set ON_ERROR_STOP on
\set run_id REPLACE_WITH_32_LOWERCASE_HEX_CHARACTERS
SELECT inet_server_port() = 55433
       AND :'run_id' ~ '^[0-9a-f]{32}$'
       AND NOT EXISTS (SELECT FROM pg_database WHERE datname IN ('duedilly_dev', 'duedilly_test'))
       AS isolated_instance \gset
\if :isolated_instance
\else
    \echo Refusing provisioning on this instance or with this run ID.
    \quit
\endif
SELECT 'duedilly_migration_' || :'run_id' AS sandbox_db,
       'duedilly_migrator_' || :'run_id' AS sandbox_role,
       'duedilly-migration-sandbox:' || :'run_id' AS sandbox_marker \gset

CREATE ROLE :"sandbox_role" LOGIN NOINHERIT NOSUPERUSER NOCREATEDB NOCREATEROLE NOREPLICATION NOBYPASSRLS;
SET password_encryption = 'scram-sha-256';
\password :sandbox_role
CREATE DATABASE :"sandbox_db" WITH OWNER = :"sandbox_role" TEMPLATE = template0;
COMMENT ON DATABASE :"sandbox_db" IS :'sandbox_marker';
REVOKE ALL ON DATABASE :"sandbox_db" FROM PUBLIC;
REVOKE CONNECT ON DATABASE postgres, template1 FROM PUBLIC;
\connect :sandbox_db
REVOKE CREATE ON SCHEMA public FROM PUBLIC;
\quit
```

Use a fresh unique password and do not grant memberships or extra privileges to the login. Ownership supplies the rights needed to migrate the disposable database and use temporary tables. PUBLIC CONNECT on other databases is revoked only on the isolated instance. The harness checks effective CONNECT, including PUBLIC and any grants, on every other connectable database, and checks role flags and membership directly. It also checks both connected roles, database name, server port and address, the administrator's database comment, and exclusive client use before proceeding. The marker documents provisioning intent. The separate cluster, credential, ACL and identity checks are independent safeguards. Administrator intervention during a run is outside the harness's protection.

### Run after provisioning

In PowerShell, use the same run ID and the port of the isolated instance. For the password prompt below, enter the password assigned with `\password`. The password is passed in the child process environment, with local variable cleanup in the shell. Keep it out of logs and source control.

```powershell
$env:DUEDILLY_MIGRATION_SANDBOX_ID = '<provisioned 32-character hex ID>'
$env:DUEDILLY_MIGRATION_SANDBOX_PORT = '55433'
$sandboxSecret = Read-Host 'Disposable migration login password' -AsSecureString
$env:DUEDILLY_MIGRATION_SANDBOX_PASSWORD = [System.Net.NetworkCredential]::new('', $sandboxSecret).Password
try {
    .\.venv\Scripts\python.exe -m src.database.verify_migrations --allow-destructive-migration-verification
} finally {
    Remove-Item Env:DUEDILLY_MIGRATION_SANDBOX_PASSWORD -ErrorAction SilentlyContinue
    $sandboxSecret.Dispose()
}
```

The harness reads only these dedicated process settings. It requires the explicit destructive authorization flag before opening a connection. Initial inspection rejects existing application tables, additional schemas, and unexpected user objects, including routines, views, extensions and database-level objects. It leaves those objects untouched. The harness takes a transaction-scoped advisory lock and uses one verified connection and one outer transaction for the round trip. The dedicated login and exclusive-instance procedure are still required because an advisory lock coordinates cooperating runners only.

| Step | Revision after step | Application tables | Explicit indexes | Producer FKs |
|---|---|---:|---:|---:|
| Upgrade to `001` | `001` | 12 | 10 | 0 |
| Upgrade to `002` | `002` | 14 | 14 | 0 |
| Upgrade to `003` | `003` | 18 | 23 | 2 |
| Downgrade to `002` | `002` | 14 | 14 | 0 |
| Downgrade to `001` | `001` | 12 | 10 | 0 |
| Downgrade to base | Base | 0 | 0 | 0 |
| Upgrade directly to head | `003` | 18 | 23 | 2 |

The harness reports the table and index counts and Alembic revision at each step. Alembic's version table is checked separately, and no migration-owned helper functions are expected. SQLAlchemy inspection checks application table names. Catalog comparisons check columns, defaults, identities, key and FK column order, constraints and explicit indexes. PostgreSQL deparses both the live expressions and the approved ORM reference expressions from session-local temporary tables. Those tables exist only within a savepoint that is rolled back before the next migration step. This handles normalized expressions without weakening checks to a text search. [PostgreSQL catalog information functions](https://www.postgresql.org/docs/18/functions-info.html)

### Failure recovery and cleanup

A failure stops the sequence and aborts the outer transaction. Keep the step and credential-free diagnostic, verify the isolated database state independently, and fix the underlying configuration or schema discrepancy. If an object remains or the database is no longer demonstrably empty, leave it intact and provision another fresh sandbox. A successful run commits at `003` and retains the database for Task 7.4.4.

Cleanup requires separate authorization after inspection and testing. Reconnect to `postgres` on the **same isolated port** as the administrator and use the same recorded `run_id`. Verify the data directory again, then run the following outside a transaction. The drop uses normal PostgreSQL behavior, so active connections cause it to fail instead of being terminated.

```sql
\set ON_ERROR_STOP on
\set run_id REPLACE_WITH_32_LOWERCASE_HEX_CHARACTERS
SELECT 'duedilly_migration_' || :'run_id' AS sandbox_db,
       'duedilly_migrator_' || :'run_id' AS sandbox_role \gset
SELECT inet_server_port() = 55433 AND :'run_id' ~ '^[0-9a-f]{32}$'
       AND NOT EXISTS (SELECT FROM pg_database WHERE datname IN ('duedilly_dev', 'duedilly_test'))
       AND EXISTS (
           SELECT FROM pg_database d JOIN pg_roles r ON r.oid = d.datdba
           WHERE d.datname = :'sandbox_db' AND r.rolname = :'sandbox_role'
             AND shobj_description(d.oid, 'pg_database') = 'duedilly-migration-sandbox:' || :'run_id'
       ) AS safe_cleanup \gset
\if :safe_cleanup
    DROP DATABASE :"sandbox_db";
    DROP ROLE :"sandbox_role";
\else
    \echo Refusing cleanup because the disposable identity did not match.
\endif
```

## Task 7.4 completion

The independently observed PostgreSQL 18.7 sandbox run passed all seven stages in the table above. Revision `003` finished with 18 application tables, 23 explicit indexes, and both late producer foreign keys verified.

Live integrity verification accepted 45 valid synthetic fixtures and verified 59 expected PostgreSQL rejections. The fixture transaction rolled back, revision `003` stayed in place, and all 18 application tables were empty afterward. The integrity report records the PostgreSQL 18 SQLSTATE correction and the successful rerun. [Integrity verification report](database_integrity_verification.md)

The latest offline baseline is **483 passed and one skipped**, and `pip check` passed. Offline checks cover emitted DDL and ordering. The isolated live runs verified migration execution, catalog parity, and enforcement for the synthetic cases. Persistence-service invariants and production append-only grants remain separate work.
