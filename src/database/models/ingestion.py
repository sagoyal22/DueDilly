"""Ingestion executions and original document evidence."""

from datetime import date
from typing import TYPE_CHECKING

from sqlalchemy import BigInteger, CheckConstraint, Index, Integer, SmallInteger, Text, UniqueConstraint, text
from sqlalchemy.dialects.postgresql import ARRAY, DOUBLE_PRECISION
from sqlalchemy.orm import Mapped, mapped_column, relationship

from src.database.base import Base
from src.database.models._schema import (
    ExecutionColumns, IdentityKey, JSONArray, JSONObject, array_shape, execution_checks,
    finite, fk, json_shape, rectangle, reported_end,
)

if TYPE_CHECKING:
    from src.database.models.documents import Document

_SCOPE = "'standalone', 'consolidated', 'unknown'"
_STATEMENTS = "'balance_sheet', 'profit_and_loss', 'cash_flow', 'changes_in_equity'"


class IngestionRun(ExecutionColumns, Base):
    __tablename__ = "ingestion_runs"
    __table_args__ = (
        fk("document", ["document_id"], ["documents.id"]),
        *execution_checks(),
        CheckConstraint("btrim(source_locator) <> ''", name="source_locator"),
        CheckConstraint("pipeline_version IS NULL OR btrim(pipeline_version) <> ''", name="pipeline_version"),
        CheckConstraint("extractor_version IS NULL OR btrim(extractor_version) <> ''", name="extractor_version"),
        CheckConstraint(
            "status IN ('completed', 'completed_with_warnings', 'partial', 'failed', 'no_statements')",
            name="status",
        ),
        CheckConstraint(
            "(status = 'failed' AND document_id IS NULL AND page_count IS NULL AND pdf_metadata IS NULL) OR "
            "(status <> 'failed' AND document_id IS NOT NULL AND "
            "page_count IS NOT NULL AND page_count > 0 AND pdf_metadata IS NOT NULL)",
            name="loaded_document",
        ),
        json_shape("configuration", "object"),
        json_shape("metrics", "object"),
        json_shape("pdf_metadata", "object", nullable=True),
        json_shape("stages", "array"),
        json_shape("errors", "array"),
    )

    id: Mapped[IdentityKey]
    document_id: Mapped[int | None] = mapped_column(BigInteger)
    source_locator: Mapped[str] = mapped_column(Text)
    status: Mapped[str] = mapped_column(Text)
    pipeline_version: Mapped[str | None] = mapped_column(Text)
    extractor_version: Mapped[str | None] = mapped_column(Text)
    configuration: Mapped[JSONObject]
    pdf_metadata: Mapped[JSONObject | None]
    page_count: Mapped[int | None]
    stages: Mapped[JSONArray]
    metrics: Mapped[JSONObject]
    errors: Mapped[JSONArray]

    document: Mapped["Document | None"] = relationship("Document", viewonly=True)
    pages: Mapped[list["RunPage"]] = relationship(viewonly=True, order_by="RunPage.page_number")
    statement_sets: Mapped[list["StatementSet"]] = relationship(viewonly=True, order_by="StatementSet.set_ordinal")


Index("ix_ingestion_runs_document_history", IngestionRun.document_id, IngestionRun.recorded_at.desc(), IngestionRun.id.desc())


class RunPage(Base):
    __tablename__ = "run_pages"
    __table_args__ = (
        fk("run", ["run_id"], ["ingestion_runs.id"]),
        CheckConstraint("page_number > 0", name="page_number"),
    )

    run_id: Mapped[int] = mapped_column(BigInteger, primary_key=True)
    page_number: Mapped[int] = mapped_column(primary_key=True)
    page_text: Mapped[str] = mapped_column(Text)
    needs_ocr: Mapped[bool]


class StatementSet(Base):
    __tablename__ = "statement_sets"
    __table_args__ = (
        fk("run", ["run_id"], ["ingestion_runs.id"]),
        fk("company", ["reporting_company_id"], ["companies.id"]),
        UniqueConstraint("run_id", "set_ordinal"),
        UniqueConstraint("run_id", "source_set_key"),
        UniqueConstraint("run_id", "id"),
        CheckConstraint("set_ordinal > 0", name="set_ordinal"),
        CheckConstraint("btrim(source_set_key) <> ''", name="source_set_key"),
        CheckConstraint(f"scope IN ({_SCOPE})", name="scope"),
        CheckConstraint("reporting_company_id IS NULL", name="no_source_company_binding"),
        reported_end(),
        json_shape("scope_evidence", "array"),
        array_shape("ambiguity"),
        Index(None, "reporting_company_id", postgresql_where=text("reporting_company_id IS NOT NULL")),
    )

    id: Mapped[IdentityKey]
    run_id: Mapped[int] = mapped_column(BigInteger)
    set_ordinal: Mapped[int]
    source_set_key: Mapped[str] = mapped_column(Text)
    reporting_company_id: Mapped[int | None] = mapped_column(BigInteger)
    reported_entity: Mapped[str | None] = mapped_column(Text)
    period_end: Mapped[date | None]
    period_end_raw: Mapped[str | None] = mapped_column(Text)
    scope: Mapped[str] = mapped_column(Text)
    scope_evidence: Mapped[JSONArray]
    ambiguity: Mapped[list[str]] = mapped_column(ARRAY(Text))

    statements: Mapped[list["Statement"]] = relationship(viewonly=True, order_by="Statement.statement_ordinal")
    detections: Mapped[list["StatementDetection"]] = relationship(
        viewonly=True, order_by="StatementDetection.detection_ordinal"
    )


class Statement(Base):
    __tablename__ = "statements"
    __table_args__ = (
        fk("set", ["run_id", "set_id"], ["statement_sets.run_id", "statement_sets.id"]),
        UniqueConstraint("run_id", "statement_ordinal"),
        UniqueConstraint("run_id", "id"),
        UniqueConstraint("run_id", "set_id", "id"),
        UniqueConstraint("set_id", "source_statement_key"),
        CheckConstraint("statement_ordinal > 0", name="statement_ordinal"),
        CheckConstraint("btrim(source_statement_key) <> ''", name="source_statement_key"),
        CheckConstraint(f"reporting_scope IN ({_SCOPE})", name="scope"),
        CheckConstraint(f"statement_type IN ({_STATEMENTS})", name="statement_type"),
        CheckConstraint("cardinality(source_pages) > 0 AND 0 < ALL(source_pages)", name="positive_source_pages"),
        reported_end(),
        json_shape("continuations", "array"),
        array_shape("source_pages"),
        array_shape("warnings"),
        Index(None, "run_id", "set_id", "statement_type"),
    )

    id: Mapped[IdentityKey]
    run_id: Mapped[int] = mapped_column(BigInteger)
    set_id: Mapped[int] = mapped_column(BigInteger)
    statement_ordinal: Mapped[int]
    source_statement_key: Mapped[str] = mapped_column(Text)
    statement_type: Mapped[str] = mapped_column(Text)
    reporting_scope: Mapped[str] = mapped_column(Text)
    reported_entity: Mapped[str | None] = mapped_column(Text)
    period_end: Mapped[date | None]
    period_end_raw: Mapped[str | None] = mapped_column(Text)
    source_pages: Mapped[list[int]] = mapped_column(ARRAY(Integer))
    continuations: Mapped[JSONArray]
    warnings: Mapped[list[str]] = mapped_column(ARRAY(Text))

    blocks: Mapped[list["TableBlock"]] = relationship(viewonly=True, order_by="TableBlock.block_ordinal")


class StatementDetection(Base):
    __tablename__ = "statement_detections"
    __table_args__ = (
        fk("set", ["run_id", "set_id"], ["statement_sets.run_id", "statement_sets.id"]),
        fk("page", ["run_id", "page_number"], ["run_pages.run_id", "run_pages.page_number"]),
        fk("statement", ["run_id", "set_id", "statement_id"], ["statements.run_id", "statements.set_id", "statements.id"]),
        UniqueConstraint("set_id", "detection_ordinal"),
        CheckConstraint("detection_ordinal > 0", name="detection_ordinal"),
        CheckConstraint(f"scope IN ({_SCOPE})", name="scope"),
        CheckConstraint(f"statement_type IN ({_STATEMENTS}, 'notes')", name="statement_type"),
        CheckConstraint("statement_type <> 'notes' OR statement_id IS NULL", name="notes_unlinked"),
        array_shape("scope_evidence"),
        array_shape("ambiguity"),
        Index(None, "run_id", "page_number"),
        Index(None, "statement_id", postgresql_where=text("statement_id IS NOT NULL")),
    )

    id: Mapped[IdentityKey]
    run_id: Mapped[int] = mapped_column(BigInteger)
    set_id: Mapped[int] = mapped_column(BigInteger)
    detection_ordinal: Mapped[int]
    page_number: Mapped[int]
    statement_id: Mapped[int | None] = mapped_column(BigInteger)
    statement_type: Mapped[str] = mapped_column(Text)
    scope: Mapped[str] = mapped_column(Text)
    heading: Mapped[str] = mapped_column(Text)
    body_evidence: Mapped[str] = mapped_column(Text)
    scope_evidence: Mapped[list[str]] = mapped_column(ARRAY(Text))
    ambiguity: Mapped[list[str]] = mapped_column(ARRAY(Text))

    page: Mapped[RunPage] = relationship(viewonly=True)
    statement: Mapped[Statement | None] = relationship(viewonly=True)


class TableBlock(Base):
    __tablename__ = "table_blocks"
    __table_args__ = (
        fk("statement", ["run_id", "statement_id"], ["statements.run_id", "statements.id"]),
        fk("page", ["run_id", "page_number"], ["run_pages.run_id", "run_pages.page_number"]),
        UniqueConstraint("statement_id", "block_ordinal"),
        UniqueConstraint("statement_id", "source_block_key"),
        CheckConstraint("block_ordinal > 0", name="block_ordinal"),
        CheckConstraint("btrim(source_block_key) <> ''", name="source_block_key"),
        CheckConstraint("method IN ('coordinates', 'ruled', 'failed')", name="method"),
        CheckConstraint("rotation_applied IN (0, 90, 180, 270)", name="rotation"),
        rectangle("bbox", nullable=True),
        *(json_shape(column, "array") for column in (
            "header_fragments", "currency_unit_evidence", "raw_words", "excluded_lines",
        )),
        array_shape("warnings"),
        Index(None, "run_id", "page_number"),
    )

    id: Mapped[IdentityKey]
    run_id: Mapped[int] = mapped_column(BigInteger)
    statement_id: Mapped[int] = mapped_column(BigInteger)
    page_number: Mapped[int]
    block_ordinal: Mapped[int]
    source_block_key: Mapped[str] = mapped_column(Text)
    method: Mapped[str] = mapped_column(Text)
    rotation_applied: Mapped[int] = mapped_column(SmallInteger)
    bbox: Mapped[list[float] | None] = mapped_column(ARRAY(DOUBLE_PRECISION))
    header_fragments: Mapped[JSONArray]
    currency_unit_evidence: Mapped[JSONArray]
    raw_words: Mapped[JSONArray]
    excluded_lines: Mapped[JSONArray]
    warnings: Mapped[list[str]] = mapped_column(ARRAY(Text))

    page: Mapped[RunPage] = relationship(viewonly=True)
    rows: Mapped[list["TableRow"]] = relationship(viewonly=True, order_by="TableRow.row_ordinal")
    columns: Mapped[list["TableColumn"]] = relationship(viewonly=True, order_by="TableColumn.column_ordinal")


class TableRow(Base):
    __tablename__ = "table_rows"
    __table_args__ = (
        fk("block", ["block_id"], ["table_blocks.id"]),
        UniqueConstraint("block_id", "row_ordinal"),
        UniqueConstraint("block_id", "id"),
        UniqueConstraint("block_id", "source_row_key"),
        CheckConstraint("row_ordinal > 0", name="row_ordinal"),
        CheckConstraint("btrim(source_row_key) <> ''", name="source_row_key"),
        CheckConstraint("kind IN ('account', 'category', 'fragment', 'unresolved')", name="kind"),
        CheckConstraint(f"indentation IS NULL OR {finite('indentation')}", name="finite_indentation"),
        rectangle("bbox"),
        json_shape("label_fragments", "array"),
        array_shape("warnings"),
    )

    id: Mapped[IdentityKey]
    block_id: Mapped[int] = mapped_column(BigInteger)
    row_ordinal: Mapped[int]
    source_row_key: Mapped[str] = mapped_column(Text)
    kind: Mapped[str] = mapped_column(Text)
    raw_text: Mapped[str] = mapped_column(Text)
    bbox: Mapped[list[float]] = mapped_column(ARRAY(DOUBLE_PRECISION))
    label_fragments: Mapped[JSONArray]
    indentation: Mapped[float | None] = mapped_column(DOUBLE_PRECISION)
    note_reference: Mapped[str | None] = mapped_column(Text)
    warnings: Mapped[list[str]] = mapped_column(ARRAY(Text))


class TableColumn(Base):
    __tablename__ = "table_columns"
    __table_args__ = (
        fk("block", ["block_id"], ["table_blocks.id"]),
        UniqueConstraint("block_id", "column_ordinal"),
        UniqueConstraint("block_id", "source_column_key"),
        UniqueConstraint("block_id", "id"),
        CheckConstraint("column_ordinal > 0", name="column_ordinal"),
        CheckConstraint("btrim(source_column_key) <> ''", name="source_column_key"),
        CheckConstraint("role IN ('label', 'note', 'value')", name="role"),
        CheckConstraint(
            "(period_header_text IS NULL) = (period_header_bbox IS NULL)", name="paired_header"
        ),
        rectangle("period_header_bbox", nullable=True),
    )

    id: Mapped[IdentityKey]
    block_id: Mapped[int] = mapped_column(BigInteger)
    column_ordinal: Mapped[int]
    source_column_key: Mapped[str] = mapped_column(Text)
    role: Mapped[str] = mapped_column(Text)
    period_header_text: Mapped[str | None] = mapped_column(Text)
    period_header_bbox: Mapped[list[float] | None] = mapped_column(ARRAY(DOUBLE_PRECISION))


class TableCell(Base):
    __tablename__ = "table_cells"
    __table_args__ = (
        fk("row", ["block_id", "row_id"], ["table_rows.block_id", "table_rows.id"]),
        fk("column", ["block_id", "column_id"], ["table_columns.block_id", "table_columns.id"]),
        UniqueConstraint("row_id", "column_id"),
        CheckConstraint("status IN ('reported', 'zero', 'dash', 'empty', 'ambiguous', 'failed')", name="status"),
        CheckConstraint(
            "status NOT IN ('reported', 'zero', 'dash') OR (raw_text IS NOT NULL AND bbox IS NOT NULL)",
            name="token_geometry",
        ),
        CheckConstraint("status <> 'empty' OR raw_text IS NULL OR raw_text = ''", name="empty_token"),
        CheckConstraint(
            "eligible IS NOT NULL OR (cardinality(exclusion_reasons) = 0 AND cardinality(review_indicators) = 0)",
            name="absent_eligibility",
        ),
        CheckConstraint(
            "eligible IS NOT TRUE OR (status IN ('reported', 'zero') AND cardinality(exclusion_reasons) = 0)",
            name="eligible_value",
        ),
        rectangle("bbox", nullable=True),
        array_shape("exclusion_reasons"),
        array_shape("review_indicators"),
        Index(None, "block_id", "column_id"),
        Index("ix_table_cells_source_review", "block_id", "id",
              postgresql_where=text("eligible IS FALSE OR cardinality(review_indicators) > 0")),
    )

    id: Mapped[IdentityKey]
    block_id: Mapped[int] = mapped_column(BigInteger)
    row_id: Mapped[int] = mapped_column(BigInteger)
    column_id: Mapped[int] = mapped_column(BigInteger)
    raw_text: Mapped[str | None] = mapped_column(Text)
    bbox: Mapped[list[float] | None] = mapped_column(ARRAY(DOUBLE_PRECISION))
    status: Mapped[str] = mapped_column(Text)
    eligible: Mapped[bool | None]
    exclusion_reasons: Mapped[list[str]] = mapped_column(ARRAY(Text))
    review_indicators: Mapped[list[str]] = mapped_column(ARRAY(Text))

    row: Mapped[TableRow] = relationship(viewonly=True)
    column: Mapped[TableColumn] = relationship(viewonly=True)
