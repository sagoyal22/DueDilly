"""Synthetic fixtures and expected PostgreSQL failures for the integrity harness."""

from dataclasses import dataclass
from datetime import date
from decimal import Decimal
from uuid import UUID

from sqlalchemy import JSON, literal_column
from sqlalchemy.sql import Executable

from src.database.models import Base

TABLES = Base.metadata.tables
AMOUNT = Decimal("12345678901234567890.123456789012345678901234567890")
BOX = [0.0, 0.0, 10.0, 10.0]


def execution(number):
    return dict(persistence_key=UUID(int=number), request_fingerprint=bytes([number]) * 32,
                request_manifest={}, payload_schema_version=1, metrics={})


def source_rows(number):
    digest = bytes([number]) * 32
    locator = f"synthetic/report-{number}.pdf"
    return {
        "companies": dict(id=number, legal_name=f"Synthetic company {number}"),
        "documents": dict(id=number, content_sha256=digest, byte_length=1,
                          storage_backend="local", storage_key=locator),
        "company_documents": dict(company_id=number, document_id=number,
                                  relationship="issuer", display_name="Synthetic report"),
        "ingestion_runs": dict(id=number, document_id=number, source_locator=locator,
                               status="completed", configuration={}, pdf_metadata={}, page_count=number,
                               stages=[], errors=[], **execution(number)),
        "run_pages": dict(run_id=number, page_number=number, page_text="", needs_ocr=True),
        "statement_sets": dict(id=number, run_id=number, set_ordinal=1, source_set_key="set-1",
                               scope="standalone", scope_evidence=[], ambiguity=[]),
        "statements": dict(id=number, run_id=number, set_id=number, statement_ordinal=1,
                           source_statement_key="statement-1", statement_type="balance_sheet",
                           reporting_scope="standalone", source_pages=[number], continuations=[], warnings=[]),
        "statement_detections": dict(id=number, run_id=number, set_id=number, detection_ordinal=1,
                                     page_number=number, statement_id=number, statement_type="balance_sheet",
                                     scope="standalone", heading="Synthetic", body_evidence="", scope_evidence=[],
                                     ambiguity=[]),
        "table_blocks": dict(id=number, run_id=number, statement_id=number, page_number=number, block_ordinal=1,
                             source_block_key="block-1", method="coordinates", rotation_applied=0, bbox=BOX,
                             header_fragments=[], currency_unit_evidence=[], raw_words=[], excluded_lines=[], warnings=[]),
        "table_rows": dict(id=number, block_id=number, row_ordinal=1, source_row_key="row-1",
                           kind="account", raw_text="Synthetic balance", bbox=BOX, label_fragments=[], warnings=[]),
        "table_columns": dict(id=number, block_id=number, column_ordinal=1, source_column_key="value_1", role="value"),
        "table_cells": dict(id=number, block_id=number, row_id=number, column_id=number, raw_text=str(AMOUNT),
                            bbox=BOX, status="reported", eligible=True, exclusion_reasons=[], review_indicators=[]),
        "financial_extraction_runs": dict(
            id=number, ingestion_run_id=number, source_locator=locator, status="completed",
            financial_stage={"status": "completed"}, pipeline_errors=[],
            financial_snapshot={
                "records": [{"cell_id": number, "value": {"reported_amount": str(AMOUNT)}}],
                "exclusions": [], "failures": [], "summary": {"assembled": 1}, "by_statement_type": {},
            },
            **execution(number),
        ),
    }


def validation_input(batch, ordinal, source):
    return dict(validation_run_id=batch, input_ordinal=ordinal, extraction_run_id=source,
                source_locator=f"synthetic/report-{source}.pdf", disposition="accepted",
                accepted_content_sha256=bytes([source]) * 32, diagnostics=[])


def observation_result(batch, result_no, ordinal, cell):
    return dict(validation_run_id=batch, result_no=result_no, family="observation",
                result_key=f"{ordinal}/{cell}", input_ordinal=ordinal, cell_id=cell, outcome="withheld",
                payload={"review": {"outcome": "withheld"}, "normalized_amount": str(AMOUNT)})


def fixture_rows():
    """Insertion order respects the actual foreign-key graph."""
    first, second = source_rows(1), source_rows(2)
    for name, row in first.items():
        yield name, row
        if name == "run_pages":
            yield name, dict(run_id=2, page_number=1, page_text="", needs_ocr=True)
        yield name, second[name]
    yield "statement_detections", {
        **first["statement_detections"], "id": 3, "detection_ordinal": 2, "statement_type": "notes", "statement_id": None,
    }
    yield "financial_extraction_runs", {
        **first["financial_extraction_runs"], **execution(3), "id": 3, "ingestion_run_id": None,
        "status": "ingestion_failed", "financial_snapshot": None,
    }
    for batch in (1, 2):
        yield "validation_runs", dict(
            id=batch, status="completed_with_unresolved", comparison_status="multi_document" if batch == 1 else "single_document",
            policy_manifest={}, effective_evidence={}, stages=[], warnings=[], errors=[], **execution(batch),
        )
    for batch, ordinal, source in ((1, 1, 1), (1, 2, 2), (2, 3, 1)):
        yield "validation_run_inputs", validation_input(batch, ordinal, source)
        yield "validation_results", observation_result(batch, ordinal, ordinal, source)
    yield "validation_run_inputs", dict(validation_run_id=1, input_ordinal=3, disposition="unavailable",
                                        source_locator="synthetic/unavailable.pdf", diagnostics=[])
    yield "validation_results", dict(validation_run_id=1, result_no=4, family="comparative_group",
                                     result_key="fixture-group", payload={})
    yield "validation_results", dict(validation_run_id=1, result_no=5, family="comparative_pair",
                                     result_key="fixture-pair", parent_result_no=4,
                                     outcome="cross_report_agreement", payload={})
    for cell in (1, 2):
        yield "financial_records", financial_record(cell)
    yield "financial_records", {**financial_record(1), "id": 3, "version_no": 2, "supersedes_id": 1}
    yield "validation_result_records", participant(1)
    yield "validation_result_records", {**participant(2), "financial_record_id": 2}


def financial_record(cell):
    return dict(id=cell, cell_id=cell, version_no=1, extraction_run_id=cell, validation_run_id=1,
                validation_input_ordinal=cell, producing_result_no=cell, original_account_label="Synthetic balance",
                account_code="synthetic_balance", mapping_status="mapped", scope="standalone",
                fiscal_status="verified", period_kind="instant", period_end=date(2025, 3, 31),
                instant_role="as_of", metric_kind="monetary", currency_code="USD", currency_verified=True,
                reported_unit="USD", unit_multiplier=Decimal(1), reported_amount=AMOUNT, reported_scale=30,
                normalized_amount=AMOUNT, normalized_unit="USD", units_verified=True,
                normalization_convention_version="fixture", review_reasons=[], interpretation={"value": str(AMOUNT)},
                method_version="fixture", actor_ref="synthetic", change_reason="Integrity test fixture")


def participant(cell):
    # A finding may pin an existing record or refer only to an immutable batch draft.
    return dict(validation_run_id=1, result_no=5, role="left" if cell == 1 else "right", ordinal=1,
                basis_result_no=cell, input_ordinal=cell, cell_id=cell, financial_record_id=None)


@dataclass(frozen=True)
class Rejection:
    label: str
    statement: Executable
    sqlstate: str
    constraint: str | tuple[str, ...] | None = None
    column: str | None = None


def rejection_cases():
    def insert(name, row, constraint, sqlstate="23514", *, column=None, label=None):
        return Rejection(label or constraint or f"{name}.{column}", TABLES[name].insert().values(**row),
                         sqlstate, constraint, column)

    def change(name, key, suffix, sqlstate="23514", **values):
        table = TABLES[name]
        return Rejection(
            f"{name}.{suffix}", table.update().where(table.c.id == key).values(**values), sqlstate, suffix,
        )

    src = source_rows(1)
    yield insert("companies", src["companies"], "pk_companies", "23505")
    yield insert("companies", dict(id=90, legal_name=None), None, "23502", column="legal_name")
    yield insert("documents", {**src["documents"], "id": 90, "storage_key": "synthetic/duplicate.pdf"},
                 "uq_documents_content_sha256", "23505")
    yield change("documents", 1, "ck_documents_hash_length", content_sha256=b"short")
    yield insert("company_documents", {**src["company_documents"], "document_id": 2, "supersedes_document_id": 2},
                 "ck_company_documents_no_self_revision")
    yield insert("company_documents", {**src["company_documents"], "document_id": 2, "supersedes_document_id": 99},
                 "fk_company_documents_predecessor", "23503")
    yield change("ingestion_runs", 1, "ck_ingestion_runs_loaded_document", page_count=None)
    yield change("ingestion_runs", 1, "ck_ingestion_runs_status", status="invalid")
    yield change("ingestion_runs", 1, "ck_ingestion_runs_configuration_shape", configuration=[])
    yield insert("run_pages", dict(run_id=1, page_number=0, page_text="", needs_ocr=True), "ck_run_pages_page_number")
    yield insert("statement_sets", {**src["statement_sets"], "id": 90, "set_ordinal": 9},
                 "uq_statement_sets_run_id_source_set_key", "23505")
    yield change("statement_sets", 1, "ck_statement_sets_no_source_company_binding", reporting_company_id=1)
    yield insert("statements", {**src["statements"], "id": 90, "set_id": 2, "statement_ordinal": 9,
                                "source_statement_key": "wrong-run"},
                 "fk_statements_set", "23503")
    yield change("statements", 1, "ck_statements_positive_source_pages", source_pages=[])
    for field, new, suffix, code in (
        ("page_number", 2, "fk_statement_detections_page", "23503"),
        ("statement_id", 2, "fk_statement_detections_statement", "23503"),
        ("statement_type", "notes", "ck_statement_detections_notes_unlinked", "23514"),
    ):
        yield insert("statement_detections", {**src["statement_detections"], "id": 90, "detection_ordinal": 9, field: new},
                     suffix, code)
    yield insert("table_blocks", {**src["table_blocks"], "id": 90, "statement_id": 2, "block_ordinal": 9,
                                  "source_block_key": "wrong-run"}, "fk_table_blocks_statement", "23503")
    yield change("table_blocks", 1, "ck_table_blocks_rotation", rotation_applied=45)
    yield change("table_rows", 1, "ck_table_rows_bbox_rectangle", bbox=[5.0, 0.0, 1.0, 2.0])
    yield change("table_rows", 1, "ck_table_rows_label_fragments_shape", label_fragments=JSON.NULL)
    yield change("table_columns", 1, "ck_table_columns_role", role="unknown")
    yield change("table_columns", 1, "ck_table_columns_paired_header", period_header_text="Unpaired")
    for field, suffix in (("row_id", "row"), ("column_id", "column")):
        yield insert("table_cells", {**src["table_cells"], "id": 90, field: 2}, f"fk_table_cells_{suffix}", "23503")
    yield change("table_cells", 1, "ck_table_cells_eligible_value", exclusion_reasons=["withheld"])
    yield change("table_cells", 1, "ck_table_cells_absent_eligibility", eligible=None, review_indicators=["unexpected"])
    yield change("table_cells", 1, "ck_table_cells_bbox_rectangle", bbox=[0.0, 1.0, 2.0])
    yield change("table_cells", 1, "ck_table_cells_bbox_rectangle", bbox=[0.0, 0.0, float("inf"), 1.0])
    yield change("table_cells", 1, "ck_table_cells_bbox_rectangle",
                 bbox=literal_column("'[0:3]={0,0,1,1}'::double precision[]"))
    yield change("financial_extraction_runs", 1, "ck_financial_extraction_runs_snapshot_required", financial_snapshot=None)
    yield change("financial_extraction_runs", 3, "ck_financial_extraction_runs_financial_snapshot_shape",
                 status="partial", ingestion_run_id=1, financial_snapshot=JSON.NULL)
    yield change("validation_runs", 1, "ck_validation_runs_comparison_status", comparison_status="invalid")
    yield change("validation_runs", 1, "ck_validation_runs_stages_shape", stages={})
    yield insert("validation_run_inputs", {**validation_input(1, 8, 1), "accepted_content_sha256": b"short"},
                 "ck_validation_run_inputs_accepted_identity")
    yield insert("validation_run_inputs", validation_input(1, 8, 1),
                 "uq_validation_run_inputs_validation_run_id_accepted_content_sha256", "23505")
    yield insert("validation_results", observation_result(1, 9, 9, 1), "fk_validation_results_input", "23503")
    yield insert("validation_results", dict(validation_run_id=1, result_no=9, family="comparative_pair",
                                           result_key="missing-parent", outcome="cross_report_agreement", payload={}),
                 "ck_validation_results_parent_result")
    yield insert("validation_results", dict(validation_run_id=1, result_no=9, family="reconciliation",
                                           result_key="no-outcome", rule_id="fixture", outcome=None, payload={}),
                 "ck_validation_results_family_outcome")
    for field, value, constraint in (
        ("extraction_run_id", 2, "producer_input"),
        ("producing_result_no", 2, "producer_result"),
        ("supersedes_id", 2, "predecessor"),
    ):
        yield insert("financial_records", {**financial_record(1), "id": 90, "version_no": 9, "supersedes_id": 3, field: value},
                     f"fk_financial_records_{constraint}", "23503")
    yield insert("financial_records", {**financial_record(1), "id": 90},
                 "uq_financial_records_cell_id_version_no", "23505")
    yield insert("financial_records", {**financial_record(1), "id": 90, "version_no": 9, "supersedes_id": 1},
                 "uq_financial_records_supersedes_id", "23505")
    for amount in ("NaN", "Infinity", "-Infinity"):
        yield change("financial_records", 1, "ck_financial_records_finite_normalized_amount", normalized_amount=Decimal(amount))
    yield change("financial_records", 1, "ck_financial_records_positive_multiplier", unit_multiplier=Decimal(0))
    yield change("financial_records", 1, "ck_financial_records_period_dates", period_end=literal_column("'infinity'::date"))
    yield change("financial_records", 1, "ck_financial_records_period_dates", instant_role=None, period_kind="interval",
                 period_start=date(2025, 4, 1))
    yield change("financial_records", 1, "ck_financial_records_core_review_status", review_status="approved")
    for changes, constraint in (
        ({"result_no": 9}, "result"),
        ({"basis_result_no": 3}, "basis_result"),
        ({"financial_record_id": 2}, "financial_record"),
    ):
        yield insert("validation_result_records", {**participant(1), "role": "member", **changes},
                     f"fk_validation_result_records_{constraint}", "23503")
    yield insert(
        "validation_result_records", {**participant(1), "role": "member", "input_ordinal": 9},
        ("fk_validation_result_records_input", "fk_validation_result_records_basis_result"),
        "23503", label="participant input outside its batch",
    )
    yield insert("validation_result_records", {**participant(1), "role": "unsupported"},
                 "ck_validation_result_records_role")
    yield insert("validation_result_records", {**participant(1), "ordinal": 2},
                 "ck_validation_result_records_singleton_role")
    # PostgreSQL 18 uses restrict_violation for referenced-parent RESTRICT
    # actions. Invalid child references still use foreign_key_violation.
    yield Rejection("referenced company delete", TABLES["companies"].delete().where(TABLES["companies"].c.id == 1),
                    "23001", "fk_company_documents_company")
    yield change("companies", 1, "fk_company_documents_company", "23001", id=90)
