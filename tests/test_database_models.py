"""Inspect and compile PostgreSQL metadata without a database connection."""

import os
import subprocess
import sys
import warnings
from collections import Counter

from sqlalchemy import JSON, CheckConstraint, Numeric, UniqueConstraint
from sqlalchemy.dialects import postgresql
from sqlalchemy.exc import SAWarning
from sqlalchemy.orm import configure_mappers
from sqlalchemy.schema import AddConstraint, CreateIndex, CreateTable, sort_tables_and_constraints

from src.database.models import Base, FinancialRecord, ValidationResultRecord


CORE_TABLES = {
    "companies", "documents", "company_documents", "ingestion_runs", "run_pages",
    "statement_sets", "statements", "statement_detections", "table_blocks", "table_rows",
    "table_columns", "table_cells", "financial_extraction_runs", "financial_records",
    "validation_runs", "validation_run_inputs", "validation_results", "validation_result_records",
}

MIGRATION_GROUPS = (
    (
        "companies", "documents", "company_documents", "ingestion_runs", "run_pages",
        "statement_sets", "statements", "statement_detections", "table_blocks", "table_rows",
        "table_columns", "table_cells",
    ),
    ("financial_extraction_runs", "financial_records"),
    ("validation_runs", "validation_run_inputs", "validation_results", "validation_result_records"),
)


def test_model_import_does_not_load_settings_or_open_database_connections():
    env = {key: os.environ[key] for key in os.environ if not key.startswith("DUEDILLY_DB_")}
    script = """
import sys
from unittest.mock import patch

def forbidden(*args, **kwargs):
    raise AssertionError("Model registration touched database settings or a connection")

with (
    patch("dotenv.dotenv_values", side_effect=forbidden),
    patch("sqlalchemy.create_engine", side_effect=forbidden),
    patch("psycopg.connect", side_effect=forbidden),
):
    from src.database.models import Base
    assert len(Base.metadata.tables) == 18
    assert "src.database.config" not in sys.modules
    assert "src.database.connection" not in sys.modules
"""
    subprocess.run([sys.executable, "-W", "error", "-c", script], env=env, check=True)


def test_core_tables_register_and_mappers_configure_without_warnings():
    with warnings.catch_warnings():
        warnings.simplefilter("error", SAWarning)
        configure_mappers()
    assert set(Base.metadata.tables) == CORE_TABLES
    mappers = Base.registry.mappers
    assert len(mappers) == len(CORE_TABLES)
    assert all(mapper.local_table.metadata is Base.metadata for mapper in mappers)
    assert all(
        link.viewonly and not link.cascade.delete
        for mapper in mappers
        for link in mapper.relationships
    )
    assert FinancialRecord.predecessor.property.uselist is False
    assert ValidationResultRecord.basis_result.property.local_columns == {
        ValidationResultRecord.__table__.c[column]
        for column in ("validation_run_id", "basis_result_no", "input_ordinal", "cell_id")
    }


def test_column_types_nullability_and_server_defaults():
    tables = Base.metadata.tables
    records = tables["financial_records"].c
    for name in ("reported_amount", "normalized_amount", "unit_multiplier"):
        column = records[name]
        assert isinstance(column.type, Numeric)
        assert column.type.asdecimal and column.type.precision is None and column.type.scale is None
        assert column.nullable
    assert records.reported_scale.nullable
    assert not records.producing_result_no.nullable
    assert records.supersedes_id.nullable
    assert str(records.review_status.server_default.arg) == "'needs_review'"
    assert str(records.currency_verified.server_default.arg) == "false"
    assert records.created_at.type.timezone
    assert records.id.identity is not None and records.id.identity.always is False

    extraction = tables["financial_extraction_runs"].c
    assert isinstance(extraction.request_fingerprint.type, postgresql.BYTEA)
    assert isinstance(extraction.persistence_key.type.dialect_impl(postgresql.dialect()), postgresql.UUID)
    assert str(extraction.fingerprint_version.server_default.arg) == "1"
    assert extraction.ingestion_run_id.nullable
    assert extraction.financial_snapshot.nullable
    assert isinstance(extraction.financial_snapshot.type, postgresql.JSONB)
    assert extraction.financial_snapshot.type.none_as_null
    assert extraction.financial_snapshot.default is None
    assert not extraction.financial_stage.nullable
    assert isinstance(tables["table_cells"].c.bbox.type.item_type, postgresql.DOUBLE_PRECISION)
    assert tables["table_cells"].c.eligible.nullable


def test_scoped_foreign_keys_and_primary_keys():
    tables = Base.metadata.tables

    def foreign_keys(name):
        return {
            tuple(constraint.column_keys): tuple(element.target_fullname for element in constraint.elements)
            for constraint in tables[name].foreign_key_constraints
        }

    assert foreign_keys("validation_result_records") == {
        ("validation_run_id", "result_no"): ("validation_results.validation_run_id", "validation_results.result_no"),
        ("validation_run_id", "input_ordinal"): (
            "validation_run_inputs.validation_run_id", "validation_run_inputs.input_ordinal",
        ),
        ("validation_run_id", "basis_result_no", "input_ordinal", "cell_id"): (
            "validation_results.validation_run_id", "validation_results.result_no",
            "validation_results.input_ordinal", "validation_results.cell_id",
        ),
        ("cell_id",): ("table_cells.id",),
        ("cell_id", "financial_record_id"): ("financial_records.cell_id", "financial_records.id"),
    }
    assert foreign_keys("table_cells") == {
        ("block_id", "row_id"): ("table_rows.block_id", "table_rows.id"),
        ("block_id", "column_id"): ("table_columns.block_id", "table_columns.id"),
    }
    assert foreign_keys("statement_detections")[("run_id", "set_id", "statement_id")] == (
        "statements.run_id", "statements.set_id", "statements.id",
    )
    assert foreign_keys("statement_detections")[("run_id", "page_number")] == (
        "run_pages.run_id", "run_pages.page_number",
    )
    assert foreign_keys("table_blocks") == {
        ("run_id", "statement_id"): ("statements.run_id", "statements.id"),
        ("run_id", "page_number"): ("run_pages.run_id", "run_pages.page_number"),
    }
    assert foreign_keys("statements") == {
        ("run_id", "set_id"): ("statement_sets.run_id", "statement_sets.id"),
    }
    assert foreign_keys("financial_records")[("cell_id", "supersedes_id")] == (
        "financial_records.cell_id", "financial_records.id",
    )
    assert foreign_keys("financial_records")[
        ("validation_run_id", "producing_result_no", "validation_input_ordinal", "cell_id")
    ] == ("validation_results.validation_run_id", "validation_results.result_no",
          "validation_results.input_ordinal", "validation_results.cell_id")
    assert foreign_keys("financial_records")[
        ("validation_run_id", "validation_input_ordinal", "extraction_run_id")
    ] == ("validation_run_inputs.validation_run_id", "validation_run_inputs.input_ordinal",
          "validation_run_inputs.extraction_run_id")
    for name, columns in {
        "company_documents": ("company_id", "document_id"),
        "run_pages": ("run_id", "page_number"),
        "validation_run_inputs": ("validation_run_id", "input_ordinal"),
        "validation_results": ("validation_run_id", "result_no"),
        "validation_result_records": ("validation_run_id", "result_no", "role", "ordinal"),
    }.items():
        assert tuple(tables[name].primary_key.columns.keys()) == columns


def test_optional_foreign_keys_allow_only_the_documented_nullable_components():
    expected = {
        "fk_company_documents_predecessor": ("supersedes_document_id",),
        "fk_ingestion_runs_document": ("document_id",),
        "fk_statement_sets_company": ("reporting_company_id",),
        "fk_statement_detections_statement": ("statement_id",),
        "fk_financial_extraction_runs_ingestion": ("ingestion_run_id",),
        "fk_financial_records_company": ("reporting_company_id",),
        "fk_financial_records_predecessor": ("supersedes_id",),
        "fk_validation_run_inputs_extraction": ("extraction_run_id",),
        "fk_validation_results_input": ("input_ordinal",),
        "fk_validation_results_cell": ("cell_id",),
        "fk_validation_results_statement_set": ("statement_set_id",),
        "fk_validation_results_company": ("reporting_company_id",),
        "fk_validation_results_parent": ("parent_result_no",),
        "fk_validation_result_records_financial_record": ("financial_record_id",),
    }
    optional = {}
    for table in Base.metadata.tables.values():
        for fk in table.foreign_key_constraints:
            nullable = tuple(column.name for column in fk.columns if column.nullable)
            if nullable:
                assert fk.match == "SIMPLE"
                optional[fk.name] = nullable
    assert optional == expected


def test_jsonb_bind_values_keep_sql_null_json_null_and_empty_containers_distinct():
    dialect = postgresql.dialect()
    column = Base.metadata.tables["financial_extraction_runs"].c.financial_snapshot
    bind = column.type.bind_processor(dialect)
    assert bind(None) is None
    assert bind(JSON.NULL) == "null"
    assert bind({}) == "{}"
    assert bind([]) == "[]"
    assert bind({"evidence": None}) == '{"evidence": null}'


def test_postgresql_ddl_and_late_foreign_keys_compile_without_a_database():
    dialect = postgresql.dialect()
    metadata = Base.metadata
    with warnings.catch_warnings():
        warnings.simplefilter("error", SAWarning)
        plan = sort_tables_and_constraints(metadata.tables.values())
        tables = {
            table.name: str(CreateTable(table, include_foreign_key_constraints=inline).compile(dialect=dialect))
            for table, inline in plan if table is not None
        }
        late = [fk for table, constraints in plan if table is None for fk in constraints]
        late_ddl = [str(AddConstraint(fk).compile(dialect=dialect)) for fk in late]
        indexes = {
            index.name: str(CreateIndex(index).compile(dialect=dialect))
            for table in metadata.tables.values() for index in table.indexes
        }
    assert set(tables) == CORE_TABLES
    assert {fk.name for fk in late} == {
        "fk_financial_records_producer_input", "fk_financial_records_producer_result",
    }
    assert all("ALTER TABLE financial_records ADD CONSTRAINT" in statement for statement in late_ddl)
    assert "GENERATED BY DEFAULT AS IDENTITY" in tables["companies"]
    assert "CHECK (review_status = 'needs_review')" in tables["financial_records"]
    assert "IS TRUE" in tables["table_cells"] and "array_lower(bbox, 1)" in tables["table_cells"]
    assert "bbox[4] IS NOT NULL" in tables["table_cells"]
    assert "status IN ('reported', 'zero') AND cardinality(exclusion_reasons) = 0" in tables["table_cells"]
    assert "accepted_content_sha256 IS NOT NULL AND octet_length(accepted_content_sha256) = 32" in (
        tables["validation_run_inputs"]
    )
    assert "period_kind IS NOT DISTINCT FROM 'instant'" in tables["financial_records"]
    assert "normalized_amount NOT IN ('NaN', 'Infinity', '-Infinity')" in tables["financial_records"]
    assert "WHEN 'entity' THEN outcome IS NOT NULL" in tables["validation_results"]
    assert "(parent_result_no IS NOT NULL) = (family = 'comparative_pair')" in tables["validation_results"]
    assert "(input_ordinal IS NOT NULL) = (family IN ('observation', 'entity'))" in tables["validation_results"]
    assert "financial_snapshot IS NULL OR jsonb_typeof(financial_snapshot) = 'object'" in (
        tables["financial_extraction_runs"]
    )
    assert "CASE WHEN cardinality(source_pages) = 0" in tables["statements"]
    assert "WHERE family = 'observation'" in indexes["ix_validation_results_observation_anchor"]
    assert indexes["ix_validation_results_observation_anchor"].startswith("CREATE UNIQUE INDEX")
    assert "recorded_at DESC, id DESC" in indexes["ix_ingestion_runs_document_history"]
    assert "WHERE eligible IS FALSE" in indexes["ix_table_cells_source_review"]
    assert len(indexes) == sum(len(table.indexes) for table in metadata.tables.values())

    for table in metadata.tables.values():
        names = Counter(constraint.name for constraint in table.constraints)
        assert None not in names and max(names.values()) == 1
        assert any(isinstance(constraint, CheckConstraint) for constraint in table.constraints)
        if table.name == "validation_run_inputs":
            assert ("validation_run_id", "accepted_content_sha256") in {
                tuple(constraint.columns.keys()) for constraint in table.constraints
                if isinstance(constraint, UniqueConstraint)
            }
        for fk in table.foreign_key_constraints:
            assert (fk.match, fk.onupdate, fk.ondelete, fk.deferrable) == ("SIMPLE", "RESTRICT", "RESTRICT", False)


def test_documented_migration_order_has_all_foreign_key_targets_available():
    dialect = postgresql.dialect()
    metadata = Base.metadata
    created = {}
    delayed = []

    def check_target_key(fk):
        target = fk.referred_table
        columns = tuple(element.column.name for element in fk.elements)
        keys = {tuple(target.primary_key.columns.keys())}
        keys.update(
            tuple(constraint.columns.keys())
            for constraint in target.constraints
            if isinstance(constraint, UniqueConstraint)
        )
        assert columns in keys, fk.name

    for group in MIGRATION_GROUPS:
        for name in group:
            table = metadata.tables[name]
            inline = []
            for fk in table.foreign_key_constraints:
                if fk.use_alter:
                    delayed.append(fk)
                else:
                    assert fk.referred_table is table or fk.referred_table.name in created, fk.name
                    check_target_key(fk)
                    inline.append(fk)
            created[name] = str(CreateTable(table, include_foreign_key_constraints=inline).compile(dialect=dialect))
            for fk in inline:
                assert fk.name in created[name]
            for index in table.indexes:
                str(CreateIndex(index).compile(dialect=dialect))
    assert set(created) == CORE_TABLES
    assert {fk.referred_table.name for fk in delayed} == {"validation_run_inputs", "validation_results"}
    assert len(delayed) == 2
    for fk in delayed:
        assert fk.table.name == "financial_records" and fk.referred_table.name in created
        assert fk.name not in created[fk.table.name]
        check_target_key(fk)
        ddl = str(AddConstraint(fk).compile(dialect=dialect))
        assert "ON DELETE RESTRICT ON UPDATE RESTRICT NOT DEFERRABLE" in ddl
