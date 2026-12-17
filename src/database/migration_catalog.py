"""Inspect and compare PostgreSQL migration results inside the sandbox."""

from sqlalchemy import inspect, text
from sqlalchemy.engine import Connection
from sqlalchemy.schema import AddConstraint, CreateIndex, CreateTable

from src.database.migration_sandbox import SandboxError
from src.database.models import Base

SOURCE = (
    "companies", "documents", "company_documents", "ingestion_runs", "run_pages", "statement_sets",
    "statements", "statement_detections", "table_blocks", "table_rows", "table_columns", "table_cells",
)
FINANCIAL = ("financial_extraction_runs", "financial_records")
VALIDATION = ("validation_runs", "validation_run_inputs", "validation_results", "validation_result_records")
TABLES = {None: (), "001": SOURCE, "002": SOURCE + FINANCIAL, "003": SOURCE + FINANCIAL + VALIDATION}
PRODUCER_KEYS = {"fk_financial_records_producer_input", "fk_financial_records_producer_result"}
INDEX_COUNTS = {None: 0, "001": 10, "002": 14, "003": 23}

# A fresh template0 database has only the default public schema and plpgsql.
# Include namespace dependencies as well as database-wide objects with no schema.
UNEXPECTED_OBJECTS = text("""
    SELECT EXISTS (
        SELECT 1 FROM pg_namespace WHERE nspname NOT IN ('pg_catalog', 'information_schema', 'pg_toast', 'public')
        UNION ALL SELECT 1 FROM pg_class WHERE relnamespace = 'public'::regnamespace
        UNION ALL SELECT 1 FROM pg_depend
            WHERE refclassid = 'pg_namespace'::regclass AND refobjid = 'public'::regnamespace
        UNION ALL SELECT 1 FROM pg_extension WHERE extname <> 'plpgsql'
        UNION ALL SELECT 1 FROM pg_event_trigger
        UNION ALL SELECT 1 FROM pg_foreign_data_wrapper
        UNION ALL SELECT 1 FROM pg_foreign_server
        UNION ALL SELECT 1 FROM pg_publication
        UNION ALL SELECT 1 FROM pg_subscription
            WHERE subdbid = (SELECT oid FROM pg_database WHERE datname = current_database())
        UNION ALL SELECT 1 FROM pg_largeobject_metadata
        UNION ALL SELECT 1 FROM pg_cast WHERE oid >= 16384
        UNION ALL SELECT 1 FROM pg_transform WHERE oid >= 16384
        UNION ALL SELECT 1 FROM pg_default_acl
    )
""")


def verify_empty(connection: Connection) -> None:
    if connection.execute(UNEXPECTED_OBJECTS).scalar_one():
        raise SandboxError("Sandbox contains unexpected objects. Leave it intact and provision a fresh database.")


# PostgreSQL deparses both the migration and reference objects with the same
# server rules. This handles implicit casts, parentheses and catalog formatting.
COLUMNS = """
    SELECT a.attname, format_type(a.atttypid, a.atttypmod), a.attnotnull, a.attidentity,
           pg_get_expr(d.adbin, d.adrelid), seq.seqstart, seq.seqincrement,
           seq.seqmin, seq.seqmax, seq.seqcache, seq.seqcycle
    FROM pg_attribute a
    LEFT JOIN pg_attrdef d ON (d.adrelid, d.adnum) = (a.attrelid, a.attnum)
    LEFT JOIN pg_depend dep ON dep.refclassid = 'pg_class'::regclass
        AND dep.classid = 'pg_class'::regclass AND dep.refobjid = a.attrelid
        AND dep.refobjsubid = a.attnum AND dep.deptype = 'i'
    LEFT JOIN pg_sequence seq ON seq.seqrelid = dep.objid
    WHERE a.attrelid = :oid AND a.attnum > 0 AND NOT a.attisdropped
    ORDER BY a.attnum
"""
CONSTRAINTS = """
    SELECT c.conname, c.contype, c.conkey, c.confkey, target.relname,
           target.relnamespace = owner.relnamespace AS target_in_same_schema,
           c.confupdtype, c.confdeltype, c.confmatchtype, c.condeferrable,
           c.condeferred, c.convalidated, c.conenforced, pg_get_expr(c.conbin, c.conrelid)
    FROM pg_constraint c
    JOIN pg_class owner ON owner.oid = c.conrelid
    LEFT JOIN pg_class target ON target.oid = c.confrelid
    WHERE c.conrelid = :oid
    ORDER BY c.conname
"""
INDEXES = """
    SELECT idx.relname, i.indisunique, am.amname, i.indisvalid, i.indisready,
           i.indnullsnotdistinct, pg_get_expr(i.indpred, i.indrelid),
           substring(pg_get_indexdef(i.indexrelid) FROM ' USING .*$')
    FROM pg_index i
    JOIN pg_class idx ON idx.oid = i.indexrelid
    JOIN pg_am am ON am.oid = idx.relam
    WHERE i.indrelid = :oid AND NOT EXISTS (
        SELECT FROM pg_constraint c WHERE c.conindid = i.indexrelid AND c.contype IN ('p', 'u', 'x')
    )
    ORDER BY idx.relname
"""


def catalog(connection: Connection, schema: str, name: str):
    oid = connection.execute(text("""
        SELECT c.oid FROM pg_class c JOIN pg_namespace n ON n.oid = c.relnamespace
        WHERE c.relname = :name AND (
            (CAST(:temporary AS boolean) AND n.oid = pg_my_temp_schema()) OR
            (NOT CAST(:temporary AS boolean) AND n.nspname = 'public')
        )
    """), {"name": name, "temporary": schema == "pg_temp"}).scalar_one()
    return {
        label: {row[0]: tuple(row[1:]) for row in connection.execute(text(query), {"oid": oid})}
        for label, query in (("columns", COLUMNS), ("constraints", CONSTRAINTS), ("explicit indexes", INDEXES))
    }


def verify_stage(connection: Connection, revision: str | None) -> tuple[int, int]:
    expected = TABLES[revision]
    inspector = inspect(connection)
    actual = set(inspector.get_table_names(schema="public"))
    has_version = "alembic_version" in actual
    if actual - {"alembic_version"} != set(expected):
        missing = sorted(set(expected) - actual)
        unexpected = len(actual - set(expected) - {"alembic_version"})
        raise SandboxError(f"Expected {len(expected)} application tables; missing={missing}, unexpected count={unexpected}.")
    if revision is not None and not has_version:
        raise SandboxError("Alembic version table is missing.")
    heads = connection.execute(text("SELECT version_num FROM public.alembic_version")).scalars().all() if has_version else []
    if heads != ([revision] if revision else []):
        raise SandboxError("Alembic version differs from the expected head.")

    # Compile the approved ORM independently of the revisions into session-local
    # temporary tables. Roll back the savepoint before running the next revision.
    reference = connection.begin_nested()
    try:
        for name in expected:
            table = Base.metadata.tables[name]
            ddl = str(CreateTable(table).compile(dialect=connection.dialect))
            connection.exec_driver_sql(ddl.replace("CREATE TABLE ", "CREATE TEMPORARY TABLE ", 1))
            for index in sorted(table.indexes, key=lambda item: item.name):
                connection.execute(CreateIndex(index))
        if revision == "003":
            for fk in Base.metadata.tables["financial_records"].foreign_key_constraints:
                if fk.use_alter:
                    connection.execute(AddConstraint(fk))

        index_count = 0
        for name in expected:
            live, model = catalog(connection, "public", name), catalog(connection, "pg_temp", name)
            for category, entries in model.items():
                if entries != live[category]:
                    differences = sorted(key for key in entries if entries[key] != live[category].get(key))
                    extras = len(live[category].keys() - entries.keys())
                    raise SandboxError(f"{name}: {category} differ; expected entries affected={differences}, extras={extras}.")
            if name == "financial_records":
                present = PRODUCER_KEYS.intersection(live["constraints"])
                if present != (PRODUCER_KEYS if revision == "003" else set()):
                    raise SandboxError("Financial producer foreign keys differ from the expected revision.")
            index_count += len(live["explicit indexes"])
    finally:
        reference.rollback()
    if index_count != INDEX_COUNTS[revision]:
        raise SandboxError(f"Expected {INDEX_COUNTS[revision]} explicit indexes; found {index_count}.")
    return len(expected), index_count
