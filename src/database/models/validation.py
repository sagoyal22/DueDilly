"""Validation batches, evidence results and exact participant references."""

from sqlalchemy import BigInteger, CheckConstraint, Index, Text, UniqueConstraint, text
from sqlalchemy.dialects.postgresql import BYTEA
from sqlalchemy.orm import Mapped, mapped_column, relationship

from src.database.base import Base
from src.database.models._schema import (
    ExecutionColumns, IdentityKey, JSONArray, JSONObject, execution_checks, fk, json_shape,
)
from src.database.models.financial import FinancialExtractionRun, FinancialRecord


class ValidationRun(ExecutionColumns, Base):
    __tablename__ = "validation_runs"
    __table_args__ = (
        *execution_checks(),
        CheckConstraint("build_id IS NULL OR btrim(build_id) <> ''", name="build_id"),
        CheckConstraint(
            "status IN ('completed', 'completed_with_unresolved', 'no_observations', 'partial', "
            "'financial_extraction_failed', 'validation_failed')",
            name="status",
        ),
        CheckConstraint(
            "comparison_status IN ('single_document', 'multi_document', 'not_evaluated')",
            name="comparison_status",
        ),
        *(json_shape(column, "object") for column in ("policy_manifest", "effective_evidence", "metrics")),
        *(json_shape(column, "array") for column in ("stages", "warnings", "errors")),
    )

    id: Mapped[IdentityKey]
    status: Mapped[str] = mapped_column(Text)
    comparison_status: Mapped[str] = mapped_column(Text)
    build_id: Mapped[str | None] = mapped_column(Text)
    policy_manifest: Mapped[JSONObject]
    effective_evidence: Mapped[JSONObject]
    stages: Mapped[JSONArray]
    warnings: Mapped[JSONArray]
    errors: Mapped[JSONArray]
    metrics: Mapped[JSONObject]

    inputs: Mapped[list["ValidationRunInput"]] = relationship(viewonly=True, order_by="ValidationRunInput.input_ordinal")
    results: Mapped[list["ValidationResult"]] = relationship(viewonly=True, order_by="ValidationResult.result_no")


Index("ix_validation_runs_history", ValidationRun.recorded_at.desc(), ValidationRun.id.desc())


class ValidationRunInput(Base):
    __tablename__ = "validation_run_inputs"
    __table_args__ = (
        fk("run", ["validation_run_id"], ["validation_runs.id"]),
        fk("extraction", ["extraction_run_id"], ["financial_extraction_runs.id"]),
        UniqueConstraint("validation_run_id", "input_ordinal", "extraction_run_id"),
        UniqueConstraint("validation_run_id", "accepted_content_sha256"),
        CheckConstraint("input_ordinal > 0", name="input_ordinal"),
        CheckConstraint("btrim(source_locator) <> ''", name="source_locator"),
        CheckConstraint("disposition IN ('accepted', 'unavailable', 'integrity_rejected')", name="disposition"),
        CheckConstraint(
            "(disposition = 'accepted' AND extraction_run_id IS NOT NULL AND "
            "accepted_content_sha256 IS NOT NULL AND octet_length(accepted_content_sha256) = 32) OR "
            "(disposition <> 'accepted' AND accepted_content_sha256 IS NULL)",
            name="accepted_identity",
        ),
        json_shape("diagnostics", "array"),
        Index(None, "extraction_run_id", "validation_run_id"),
    )

    validation_run_id: Mapped[int] = mapped_column(BigInteger, primary_key=True)
    input_ordinal: Mapped[int] = mapped_column(primary_key=True)
    extraction_run_id: Mapped[int | None] = mapped_column(BigInteger)
    source_locator: Mapped[str] = mapped_column(Text)
    disposition: Mapped[str] = mapped_column(Text)
    accepted_content_sha256: Mapped[bytes | None] = mapped_column(BYTEA)
    diagnostics: Mapped[JSONArray]

    extraction: Mapped[FinancialExtractionRun | None] = relationship(viewonly=True)


class ValidationResult(Base):
    __tablename__ = "validation_results"
    __table_args__ = (
        fk("run", ["validation_run_id"], ["validation_runs.id"]),
        fk("input", ["validation_run_id", "input_ordinal"],
           ["validation_run_inputs.validation_run_id", "validation_run_inputs.input_ordinal"]),
        fk("cell", ["cell_id"], ["table_cells.id"]),
        fk("statement_set", ["statement_set_id"], ["statement_sets.id"]),
        fk("company", ["reporting_company_id"], ["companies.id"]),
        fk("parent", ["validation_run_id", "parent_result_no"],
           ["validation_results.validation_run_id", "validation_results.result_no"]),
        UniqueConstraint("validation_run_id", "family", "result_key"),
        UniqueConstraint("validation_run_id", "result_no", "input_ordinal", "cell_id"),
        CheckConstraint(
            "result_no > 0 AND payload_version > 0 AND (input_ordinal IS NULL OR input_ordinal > 0)",
            name="positive_ordinals",
        ),
        CheckConstraint("btrim(result_key) <> ''", name="result_key"),
        CheckConstraint(
            "family IN ('observation', 'entity', 'comparative_group', 'comparative_pair', "
            "'comparative_withheld', 'comparative_repeated_reference', 'reclassification', 'reconciliation')",
            name="family",
        ),
        CheckConstraint(
            "(cell_id IS NOT NULL) = (family = 'observation') AND "
            "(statement_set_id IS NOT NULL) = (family = 'entity') AND "
            "(input_ordinal IS NOT NULL) = (family IN ('observation', 'entity')) AND "
            "(reporting_company_id IS NULL OR family = 'observation')",
            name="source_anchor",
        ),
        CheckConstraint(
            "(parent_result_no IS NOT NULL) = (family = 'comparative_pair') AND "
            "(parent_result_no IS NULL OR (parent_result_no > 0 AND parent_result_no < result_no))",
            name="parent_result",
        ),
        CheckConstraint(
            "(rule_id IS NOT NULL) = (family = 'reconciliation') AND "
            "(rule_id IS NULL OR btrim(rule_id) <> '')",
            name="rule",
        ),
        CheckConstraint(
            "CASE family "
            "WHEN 'observation' THEN outcome IS NULL OR outcome IN ('withheld', 'approval_ready') "
            "WHEN 'entity' THEN outcome IS NOT NULL AND outcome IN ('verified', 'unresolved', 'conflicting') "
            "WHEN 'comparative_pair' THEN outcome IS NOT NULL AND outcome IN "
            "('repeated_source_reference', 'incompatible_reporting_context', 'ambiguous_economic_equivalence', "
            "'cross_report_agreement', 'primary_supporting_agreement', 'equivalent_distinct_source', "
            "'source_confirmed_restatement', 'source_confirmed_revision', 'cross_report_discrepancy', "
            "'unresolved_discrepancy') "
            "WHEN 'reconciliation' THEN outcome IS NOT NULL AND outcome IN "
            "('exact', 'within_tolerance', 'discrepancy', 'missing', 'ambiguous', 'incompatible', "
            "'unresolved_period', 'not_applicable', 'execution_error') "
            "ELSE outcome IS NULL END",
            name="family_outcome",
        ),
        json_shape("payload", "object"),
        Index("ix_validation_results_observation_anchor", "validation_run_id", "input_ordinal", "cell_id",
              unique=True, postgresql_where=text("family = 'observation'")),
        Index(None, "validation_run_id", "family", "outcome", "result_no"),
        Index(None, "validation_run_id", "parent_result_no", "result_no"),
        Index(None, "cell_id", "validation_run_id"),
    )

    validation_run_id: Mapped[int] = mapped_column(BigInteger, primary_key=True)
    result_no: Mapped[int] = mapped_column(primary_key=True)
    family: Mapped[str] = mapped_column(Text)
    result_key: Mapped[str] = mapped_column(Text)
    input_ordinal: Mapped[int | None]
    cell_id: Mapped[int | None] = mapped_column(BigInteger)
    statement_set_id: Mapped[int | None] = mapped_column(BigInteger)
    reporting_company_id: Mapped[int | None] = mapped_column(BigInteger)
    parent_result_no: Mapped[int | None]
    outcome: Mapped[str | None] = mapped_column(Text)
    rule_id: Mapped[str | None] = mapped_column(Text)
    payload_version: Mapped[int] = mapped_column(server_default=text("1"))
    payload: Mapped[JSONObject]

    source_input: Mapped[ValidationRunInput | None] = relationship(viewonly=True)
    participants: Mapped[list["ValidationResultRecord"]] = relationship(
        viewonly=True,
        foreign_keys=lambda: (ValidationResultRecord.validation_run_id, ValidationResultRecord.result_no),
        order_by=lambda: (ValidationResultRecord.role, ValidationResultRecord.ordinal),
    )


class ValidationResultRecord(Base):
    __tablename__ = "validation_result_records"
    __table_args__ = (
        fk("result", ["validation_run_id", "result_no"],
           ["validation_results.validation_run_id", "validation_results.result_no"]),
        fk("input", ["validation_run_id", "input_ordinal"],
           ["validation_run_inputs.validation_run_id", "validation_run_inputs.input_ordinal"]),
        fk("basis_result", ["validation_run_id", "basis_result_no", "input_ordinal", "cell_id"],
           ["validation_results.validation_run_id", "validation_results.result_no",
            "validation_results.input_ordinal", "validation_results.cell_id"]),
        fk("cell", ["cell_id"], ["table_cells.id"]),
        fk("financial_record", ["cell_id", "financial_record_id"], ["financial_records.cell_id", "financial_records.id"]),
        CheckConstraint(
            "result_no > 0 AND basis_result_no > 0 AND input_ordinal > 0 AND ordinal > 0",
            name="positive_ordinals",
        ),
        CheckConstraint(
            "role IN ('evaluated', 'affected', 'member', 'left', 'right', 'referenced', "
            "'participant', 'operand', 'reported')",
            name="role",
        ),
        CheckConstraint(
            "role NOT IN ('evaluated', 'left', 'right', 'reported') OR ordinal = 1",
            name="singleton_role",
        ),
        Index(None, "validation_run_id", "basis_result_no"),
        Index(None, "validation_run_id", "input_ordinal"),
        Index(None, "financial_record_id", postgresql_where=text("financial_record_id IS NOT NULL")),
    )

    validation_run_id: Mapped[int] = mapped_column(BigInteger, primary_key=True)
    result_no: Mapped[int] = mapped_column(primary_key=True)
    role: Mapped[str] = mapped_column(Text, primary_key=True)
    ordinal: Mapped[int] = mapped_column(primary_key=True)
    basis_result_no: Mapped[int]
    input_ordinal: Mapped[int]
    cell_id: Mapped[int] = mapped_column(BigInteger)
    financial_record_id: Mapped[int | None] = mapped_column(BigInteger)

    result: Mapped[ValidationResult] = relationship(
        viewonly=True, foreign_keys=[validation_run_id, result_no],
    )
    basis_result: Mapped[ValidationResult] = relationship(
        viewonly=True,
        foreign_keys=lambda: (
            ValidationResultRecord.validation_run_id, ValidationResultRecord.basis_result_no,
            ValidationResultRecord.input_ordinal, ValidationResultRecord.cell_id,
        ),
    )
    source_input: Mapped[ValidationRunInput] = relationship(viewonly=True)
    financial_record: Mapped[FinancialRecord | None] = relationship(viewonly=True)
