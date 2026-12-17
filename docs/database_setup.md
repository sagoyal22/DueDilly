# Local PostgreSQL setup

Task 7.1 verified PostgreSQL 18.7 on Windows. Both application connections were authenticated again after a PostgreSQL restart.

| Setting | Verified value |
|---|---|
| TCP endpoint | `127.0.0.1:5433` |
| Server listener | `listen_addresses = 'localhost'` |
| Authentication | Local TCP rules in `pg_hba.conf` use `scram-sha-256` |
| Development database | `duedilly_dev` |
| Integration test database | `duedilly_test` |
| Application login and owner of both databases | `duedilly_app` |

The application role has login and database ownership. It cannot act as a superuser, create databases, or create roles. Both databases currently share this role, so development and test credentials have the same reach. Separate roles with database-specific grants and a dedicated migration owner are follow-up work before production.

For a fresh Windows setup, install PostgreSQL 18 with PostgreSQL Server and Command Line Tools. Use port 5433 and a data directory outside the repository. Keep the listener on localhost, configure local TCP authentication with SCRAM-SHA-256, and provision the application role and databases as a separate administrator. The Windows x64 installer runs under Windows 11 x64 emulation on this ARM64 workstation. [PostgreSQL Windows installers](https://www.postgresql.org/download/windows/)

## Install dependencies

Run from the repository root with the existing Python virtual environment.

```powershell
.\.venv\Scripts\python.exe -m pip install -r requirements.txt
```

SQLAlchemy 2.0 provides the synchronous engine, pool and sessions. Psycopg 3 implements the PostgreSQL protocol. The binary extra bundles its client libraries for the Windows x64 Python environment. Greenlet is a pinned SQLAlchemy dependency. python-dotenv parses the existing private file, and the existing Pydantic dependency provides `SecretStr` for masked settings representations.

## Configure credentials

Use the existing ignored `.env` at the repository root. If it is absent, use `.env.example` as the template and enter the application password locally. Keep the password out of shell arguments, source control, diagnostics and screenshots. Process environment variables override the file, including empty values. The loader leaves process environment variables untouched and disables dotenv interpolation so literal dollar expressions in passwords survive. Use dotenv quoting where needed, such as for whitespace or comment characters.

The loader requires a host, port, development database, username and password. Testing also requires a separate test database name. Use lowercase unquoted PostgreSQL identifiers with at most 63 ASCII characters for database and role names. The test target rejects the configured development name and the established local development name `duedilly_dev`.

## Alembic migration configuration

Install the pinned requirements with the existing virtual environment. Alembic 1.20.1 supports the pinned SQLAlchemy 2.0.59. Mako 1.4.3 renders revision templates, and MarkupSafe 3.0.4 is Mako's required dependency. Check the environment with `./.venv/Scripts/python.exe -m pip check`. [Alembic package metadata](https://pypi.org/project/alembic/1.20.1/)

`alembic.ini` configures paths only. The environment imports `src.database.models.Base.metadata`, which registers the 18 core tables. The initial chain is `001` (source and ingestion), `002` (financial interpretation), and `003` (validation and late producer foreign keys). The revision files use frozen definitions and can be reviewed offline. [Migration revisions](database_migrations.md)

Run from the repository root. Global `-x` arguments precede the command. Every command that enters the migration environment requires exactly one `-x target=development` or `-x target=testing`. Unknown and repeated arguments are rejected.

```powershell
# Offline preview. Use only as SQL output for review.
.\.venv\Scripts\python.exe -m alembic -x target=testing upgrade head --sql

# Read-only online revision status.
.\.venv\Scripts\python.exe -m alembic -x target=development current
```

Offline preview uses the PostgreSQL dialect to render SQL without loading database settings or connecting. The target flag does not bind an exported script to a database. Verify its destination independently before applying any exported SQL. The full script includes SQL for Alembic's version table as well as application DDL. Initial-schema downgrades drop application tables and their data. Use them only during explicitly authorized disposable-database testing.

For online commands, settings come from the existing environment loader. The engine uses a structured Psycopg URL internally. Before handing the connection to Alembic, the environment checks the server-reported database, current and authenticated roles, and server port on that same connection in the migration transaction. The testing target rejects the configured development database as well as `duedilly_dev`. Type comparison is enabled. Server-default comparison is disabled pending a reviewed drift policy because PostgreSQL's default comparison can evaluate server expressions. Review every generated revision for defaults, checks, partial indexes and operations that remove data.

The supported database CLI operations are `current`, `check`, `revision --autogenerate`, `upgrade`, and `downgrade`. Pure revision listing commands can run without database access. The environment blocks `stamp` and unidentified programmatic invocations. A downgrade requires a separate `-x allow_downgrade=yes` for either target, including offline previews. Choosing `testing` does not authorize a downgrade or any data deletion. When executing a reviewed revision in a later task, the command form is `python -m alembic -x target=testing -x allow_downgrade=yes downgrade <revision>` using the virtual environment's Python.

The migration transaction assumes transactional PostgreSQL DDL. Revision authors must avoid explicit commits and separately design any operation that requires autocommit. Create the source, extraction/version and validation tables in the documented groups. Install the two financial-record producer foreign keys after their validation input and result targets and unique keys exist. Remove those keys before reversing the referenced tables. Current CHECKs use PostgreSQL built-ins and require no extension or helper function. [Migration groups](database_design.md#migration-groups)

### Task 7.4.3 disposable database

Use a separate, freshly initialized PostgreSQL 18 instance bound to IPv4 localhost on a dedicated port such as 55433, with a separate data directory and instance-specific SCRAM authentication. Leave the existing server on port 5433 and its ACLs and authentication settings intact. A dedicated role on a shared instance could still connect through PUBLIC grants or role membership. The harness rejects the regular database names and rejects a cluster containing either of the existing DueDilly databases. It checks effective CONNECT privileges on other connectable databases, role membership, login flags, sandbox ownership, and a provisioned marker before running migrations.

After human approval, use the manual provisioning procedure in [Disposable migration verification](database_migrations.md#disposable-migration-verification). The verification command uses the separate `DUEDILLY_MIGRATION_SANDBOX_*` process settings. The development and regular testing targets retain their existing configuration.

The existing local databases share one owner, so the name guard does not provide role isolation. Before production, use separately managed migration credentials with only the schema ownership and grants needed for DDL, separate application credentials, and independent development and testing roles.

## Verify connectivity

```powershell
.\.venv\Scripts\python.exe -m src.database.verify development
.\.venv\Scripts\python.exe -m src.database.verify testing
```

Each command authenticates, runs a read-only SELECT, and compares the database, current and login roles, and server port with the selected configuration. The connection returns to the pool and the engine is disposed. Output includes the verified database, role and port. A failure exits with code 1 and a credential-free message.

For a server reachability check, use `pg_isready`. Authentication and identity are verified by the Python commands above.

```powershell
& 'C:\Program Files\PostgreSQL\18\bin\pg_isready.exe' -h 127.0.0.1 -p 5433
```

## Use the connection layer

- `load_database_settings(DatabaseTarget.DEVELOPMENT)` or `load_database_settings(DatabaseTarget.TESTING)` loads validated settings explicitly. `DatabaseSettings.sqlalchemy_url()` passes a structured URL to SQLAlchemy and masks the password in its default string and representation. Treat the URL and settings as sensitive objects.
- `create_database_engine(settings)` creates a lazy engine. Keep one per target and process as needed. Return active connections and close sessions before calling `engine.dispose()`. The `database_engine(settings)` context manager owns disposal for short-lived commands and tests.
- The queue pool keeps up to two connections and permits two temporary overflow connections for small concurrent bursts. Five-second pool and connection timeouts limit waits on local pool exhaustion and connection establishment. Pre-ping checks reused connections before checkout. It cannot recover an interrupted transaction.
- `create_session_factory(engine)` binds new sessions to that engine. `open_session(factory)` gives the caller commit ownership. Exiting closes the session and rolls back unfinished work. `transaction(factory)` owns the commit, rollback and close. Leave commit and rollback to that context when using it. Use one session per unit of work and avoid sharing sessions across threads.
- Connection failures and SQLAlchemy failures at the managed session boundary produce sanitized application errors. Application exceptions propagate after cleanup. SQL statement parameter logging is disabled for these engines.

## Run automated tests

```powershell
.\.venv\Scripts\python.exe -m pytest -q
$env:DUEDILLY_RUN_POSTGRES_TESTS = '1'
try {
    .\.venv\Scripts\python.exe -m pytest -q tests/test_postgresql_integration.py
} finally {
    Remove-Item Env:DUEDILLY_RUN_POSTGRES_TESTS
}
```

The default suite needs no PostgreSQL service. The integration fixture requires the process-level opt-in and verifies the server-reported identity before the test body runs. Its check uses a read-only SELECT and fails on missing settings or a mismatched target.
