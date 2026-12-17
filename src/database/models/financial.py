"""Financial assembly snapshots and materialized interpretation history."""

from datetime import date
from decimal import Decimal
from typing import TYPE_CHECKING

from sqlalchemy import BigInteger, CheckConstraint, Index, Numeric, Text, UniqueConstraint, text
from sqlalchemy.dialects.postgresql import ARRAY
from sqlalchemy.orm import Mapped, mapped_column, relationship

from src.database.base import Base
from src.database.models._schema import (
    ExecutionColumns, IdentityKey, JSONArray, JSONObject, RecordedTime, array_shape,
    execution_checks, finite, fk, json_shape,
)
from src.database.models.ingestion import IngestionRun, TableCell

if TYPE_CHECKING:
    from src.database.models.validation import ValidationResult


class FinancialExtractionRun(ExecutionColumns, Base):
    __tablename__ = "financial_extraction_runs"
    __table_args__ = (
        fk("ingestion", ["ingestion_run_id"], ["ingestion_runs.id"]),
        *execution_checks(),
        CheckConstraint("btrim(source_locator) <> ''", name="source_locator"),
        CheckConstraint("build_id IS NULL OR btrim(build_id) <> ''", name="build_id"),
        CheckConstraint(
            "status IN ('completed', 'completed_with_warnings', 'no_statements', 'no_eligible_cells', "
            "'partial', 'ingestion_failed', 'financial_extraction_failed')",
            name="status",
        ),
        CheckConstraint("ingestion_run_id IS NOT NULL OR status = 'ingestion_failed'", name="ingestion_required"),
        CheckConstraint(
            "status NOT IN ('completed', 'completed_with_warnings', 'no_eligible_cells') "
            "OR financial_snapshot IS NOT NULL",
            name="snapshot_required",
        ),
        CheckConstraint(
            "status NOT IN ('no_statements', 'ingestion_failed') OR financial_snapshot IS NULL",
            name="snapshot_absent",
        ),
        json_shape("financial_stage", "object"),
        json_shape("metrics", "object"),
        json_shape("pipeline_errors", "array"),
        json_shape("financial_snapshot", "object", nullable=True),
    )

    id: Mapped[IdentityKey]
    ingestion_run_id: Mapped[int | None] = mapped_column(BigInteger)
    source_locator: Mapped[str] = mapped_column(Text)
    status: Mapped[str] = mapped_column(Text)
    build_id: Mapped[str | None] = mapped_column(Text)
    financial_stage: Mapped[JSONObject]
    metrics: Mapped[JSONObject]
    pipeline_errors: Mapped[JSONArray]
    financial_snapshot: Mapped[JSONObject | None]

    ingestion: Mapped[IngestionRun | None] = relationship(viewonly=True)


Index(
    "ix_financial_extraction_runs_ingestion_history",
    FinancialExtractionRun.ingestion_run_id,
    FinancialExtractionRun.recorded_at.desc(),
    FinancialExtractionRun.id.desc(),
)


class FinancialRecord(Base):
    __tablename__ = "financial_records"
    __table_args__ = (
        fk("cell", ["cell_id"], ["table_cells.id"]),
        fk("extraction", ["extraction_run_id"], ["financial_extraction_runs.id"]),
        fk("company", ["reporting_company_id"], ["companies.id"]),
        fk("predecessor", ["cell_id", "supersedes_id"], ["financial_records.cell_id", "financial_records.id"]),
        # Group 3 installs these after the validation tables exist.
        fk("producer_input", ["validation_run_id", "validation_input_ordinal", "extraction_run_id"],
           ["validation_run_inputs.validation_run_id", "validation_run_inputs.input_ordinal",
            "validation_run_inputs.extraction_run_id"], use_alter=True),
        fk("producer_result", ["validation_run_id", "producing_result_no", "validation_input_ordinal", "cell_id"],
           ["validation_results.validation_run_id", "validation_results.result_no",
            "validation_results.input_ordinal", "validation_results.cell_id"], use_alter=True),
        UniqueConstraint("cell_id", "version_no"),
        UniqueConstraint("cell_id", "id"),
        UniqueConstraint("supersedes_id"),
        CheckConstraint(
            "version_no > 0 AND validation_input_ordinal > 0 AND producing_result_no > 0",
            name="positive_ordinals",
        ),
        CheckConstraint(
            "(version_no = 1 AND supersedes_id IS NULL) OR "
            "(version_no > 1 AND supersedes_id IS NOT NULL AND supersedes_id <> id)",
            name="predecessor",
        ),
        CheckConstraint("review_status = 'needs_review'", name="core_review_status"),
        CheckConstraint(
            "btrim(method_version) <> '' AND btrim(actor_ref) <> '' AND btrim(change_reason) <> ''",
            name="change_provenance",
        ),
        json_shape("interpretation", "object"),
        array_shape("review_reasons"),
        CheckConstraint("scope IN ('standalone', 'consolidated', 'unknown')", name="scope"),
        CheckConstraint(
            "mapping_status IN ('unmapped', 'mapped', 'ambiguous', 'unsupported') AND "
            "(mapping_status <> 'mapped' OR (account_code IS NOT NULL AND btrim(account_code) <> ''))",
            name="mapping_status",
        ),
        CheckConstraint(
            "fiscal_status IN ('verified', 'unverified', 'partial', 'unresolved', 'conflicting')",
            name="fiscal_status",
        ),
        CheckConstraint("(period_kind IS NULL OR period_kind IN ('instant', 'interval')) AND "
                        "(period_kind IS DISTINCT FROM 'instant' OR period_start IS NULL)", name="period_kind"),
        CheckConstraint(
            "(period_start IS NULL OR isfinite(period_start)) AND (period_end IS NULL OR isfinite(period_end)) AND "
            "(period_start IS NULL OR period_end IS NULL OR period_start <= period_end)",
            name="period_dates",
        ),
        CheckConstraint("column_context IS NULL OR column_context IN ('current', 'comparative')", name="column_context"),
        CheckConstraint(
            "instant_role IS NULL OR (instant_role IN ('as_of', 'opening_instant', 'closing_instant') "
            "AND period_kind IS NOT DISTINCT FROM 'instant')",
            name="instant_role",
        ),
        CheckConstraint(
            "metric_kind IS NULL OR metric_kind IN ('monetary', 'per_share', 'share_count', 'percentage', 'ratio')",
            name="metric_kind",
        ),
        CheckConstraint(
            "(currency_code IS NULL OR currency_code ~ '^[A-Z]{3}$') AND "
            "(NOT currency_verified OR currency_code IS NOT NULL)",
            name="currency",
        ),
        *(CheckConstraint(f"{column} IS NULL OR {finite(column)}", name=f"finite_{column}")
          for column in ("reported_amount", "normalized_amount", "unit_multiplier")),
        CheckConstraint("unit_multiplier IS NULL OR unit_multiplier > 0", name="positive_multiplier"),
        CheckConstraint("reported_scale IS NULL OR reported_scale >= 0", name="reported_scale"),
        Index(None, "extraction_run_id"),
        Index(None, "validation_run_id", "producing_result_no"),
    )

    id: Mapped[IdentityKey]
    cell_id: Mapped[int] = mapped_column(BigInteger)
    version_no: Mapped[int]
    supersedes_id: Mapped[int | None] = mapped_column(BigInteger)
    extraction_run_id: Mapped[int] = mapped_column(BigInteger)
    validation_run_id: Mapped[int] = mapped_column(BigInteger)
    validation_input_ordinal: Mapped[int]
    producing_result_no: Mapped[int]
    reporting_company_id: Mapped[int | None] = mapped_column(BigInteger)
    original_account_label: Mapped[str | None] = mapped_column(Text)
    account_code: Mapped[str | None] = mapped_column(Text)
    mapping_status: Mapped[str] = mapped_column(Text)
    scope: Mapped[str] = mapped_column(Text)
    period_kind: Mapped[str | None] = mapped_column(Text)
    period_start: Mapped[date | None]
    period_end: Mapped[date | None]
    fiscal_status: Mapped[str] = mapped_column(Text)
    column_context: Mapped[str | None] = mapped_column(Text)
    instant_role: Mapped[str | None] = mapped_column(Text)
    metric_kind: Mapped[str | None] = mapped_column(Text)
    currency_code: Mapped[str | None] = mapped_column(Text)
    currency_verified: Mapped[bool] = mapped_column(server_default=text("false"))
    reported_unit: Mapped[str | None] = mapped_column(Text)
    unit_multiplier: Mapped[Decimal | None] = mapped_column(Numeric)
    reported_amount: Mapped[Decimal | None] = mapped_column(Numeric)
    reported_scale: Mapped[int | None]
    normalized_amount: Mapped[Decimal | None] = mapped_column(Numeric)
    normalized_unit: Mapped[str | None] = mapped_column(Text)
    units_verified: Mapped[bool] = mapped_column(server_default=text("false"))
    normalization_convention_version: Mapped[str | None] = mapped_column(Text)
    review_status: Mapped[str] = mapped_column(Text, server_default=text("'needs_review'"))
    review_reasons: Mapped[list[str]] = mapped_column(ARRAY(Text))
    interpretation: Mapped[JSONObject]
    method_version: Mapped[str] = mapped_column(Text)
    actor_ref: Mapped[str] = mapped_column(Text)
    change_reason: Mapped[str] = mapped_column(Text)
    created_at: Mapped[RecordedTime]

    source_cell: Mapped[TableCell] = relationship(viewonly=True)
    extraction: Mapped[FinancialExtractionRun] = relationship(viewonly=True)
    producer: Mapped["ValidationResult"] = relationship("ValidationResult", viewonly=True)
    predecessor: Mapped["FinancialRecord | None"] = relationship(
        "FinancialRecord",
        viewonly=True,
        remote_side=lambda: (FinancialRecord.cell_id, FinancialRecord.id),
        foreign_keys=lambda: (FinancialRecord.cell_id, FinancialRecord.supersedes_id),
    )


Index(
    "ix_financial_records_company_account_period",
    FinancialRecord.reporting_company_id, FinancialRecord.account_code, FinancialRecord.period_end.desc(),
)
