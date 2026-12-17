"""Bounded, source-linked financial interpretation reads for revision 003."""

from dataclasses import dataclass, field
from datetime import date
import re
from typing import Literal, get_args

from sqlalchemy import and_, select
from sqlalchemy.orm import Session, sessionmaker

from src.database.connection import open_session
from src.database.financial_records import _detached
from src.database.models import (
    CompanyDocument, FinancialExtractionRun, FinancialRecord, IngestionRun, Statement, TableBlock, TableCell,
    ValidationResult,
)
from src.financial.taxonomy import ACCOUNTS_BY_CODE, MetricKind, PeriodKind, PeriodSemantics
from src.financial.validation.fiscal_periods import Status as FiscalStatus
from src.ingestion.statement_detector import Scope, StatementType

ReviewStatus = Literal["needs_review", "approved", "rejected"]
ColumnContext = Literal["current", "comparative"]
_MAX_PAGE = 500


def _id(value, name):
    if type(value) is not int or not 0 < value < 2**63:
        raise ValueError(f"{name} must be a positive database ID.")


def _choice(value, choices, name):
    if value is not None and (not isinstance(value, str) or value not in choices):
        raise ValueError(f"Unsupported {name}.")


@dataclass(frozen=True, slots=True)
class PeriodFilter:
    """Match stored reporting endpoints and evidence status without filling missing dates."""

    kind: PeriodKind | None = None
    start: date | None = None
    end: date | None = None
    status: FiscalStatus | None = None
    column_context: ColumnContext | None = None
    instant_role: PeriodSemantics | None = None
    annual_calendar_only: bool = False

    def __post_init__(self):
        _choice(self.kind, tuple(PeriodKind), "period kind")
        _choice(self.status, get_args(FiscalStatus), "fiscal status")
        _choice(self.column_context, get_args(ColumnContext), "column context")
        _choice(self.instant_role, (PeriodSemantics.AS_OF, PeriodSemantics.OPENING, PeriodSemantics.CLOSING),
                "instant role")
        if any(value is not None and type(value) is not date for value in (self.start, self.end)):
            raise ValueError("Reporting endpoints must be dates.")
        if self.start is not None and (self.kind == PeriodKind.INSTANT or self.instant_role is not None
                                       or self.end is not None and self.start > self.end):
            raise ValueError("Inconsistent reporting endpoints.")
        if self.instant_role is not None and self.kind == PeriodKind.INTERVAL:
            raise ValueError("An interval cannot have an instant role.")
        if type(self.annual_calendar_only) is not bool:
            raise ValueError("Annual calendar selection must be a boolean.")
        if self.annual_calendar_only and (
            self.kind == PeriodKind.INSTANT or self.instant_role is not None or self.status not in (None, "verified")
        ):
            raise ValueError("Annual calendar selection requires a verified interval.")


@dataclass(frozen=True, slots=True)
class FinancialFilters:
    """Intersect source qualifiers and interpretation filters on the current record."""

    company_id: int | None = None
    document_id: int | None = None
    ingestion_run_id: int | None = None
    extraction_run_id: int | None = None
    account_code: str | None = None
    statement_type: StatementType | None = None
    period: PeriodFilter = field(default_factory=PeriodFilter)
    scope: Scope | None = None
    metric_kind: MetricKind | None = None
    currency_code: str | None = None
    reported_unit: str | None = None
    normalized_unit: str | None = None
    currency_verified: bool | None = None
    units_verified: bool | None = None
    normalized: bool | None = None
    review_status: ReviewStatus | None = None

    def __post_init__(self):
        for name in ("company_id", "document_id", "ingestion_run_id", "extraction_run_id"):
            if (value := getattr(self, name)) is not None:
                _id(value, name)
        _choice(self.account_code, ACCOUNTS_BY_CODE, "canonical account")
        _choice(self.statement_type, get_args(StatementType), "statement type")
        _choice(self.scope, get_args(Scope), "reporting scope")
        _choice(self.metric_kind, tuple(MetricKind), "metric kind")
        _choice(self.review_status, get_args(ReviewStatus), "review status")
        if not isinstance(self.period, PeriodFilter):
            raise ValueError("Use a PeriodFilter for reporting periods.")
        if self.currency_code is not None and (
            not isinstance(self.currency_code, str) or re.fullmatch(r"[A-Z]{3}", self.currency_code) is None
        ):
            raise ValueError("Use a three-letter uppercase currency code.")
        for value in (self.reported_unit, self.normalized_unit):
            if value is not None and (not isinstance(value, str) or not value.strip() or "\x00" in value):
                raise ValueError("Financial units must be nonblank strings.")
        for value in (self.currency_verified, self.units_verified, self.normalized):
            if value is not None and type(value) is not bool:
                raise ValueError("Verification and normalization filters require booleans.")


@dataclass(frozen=True, slots=True)
class FinancialRead:
    """A detached version and its relational source and readiness references."""

    record: FinancialRecord
    document_id: int
    ingestion_run_id: int
    statement_id: int
    statement_type: StatementType
    source_reported_entity: str | None
    source_scope: Scope
    matched_company_id: int | None
    readiness_outcome: str | None
    readiness_blockers: tuple[str, ...]
    use_restrictions: tuple[dict, ...]
    fiscal_method: str | None


@dataclass(frozen=True, slots=True)
class FinancialPage:
    items: tuple[FinancialRead, ...]
    next_after_id: int | None


def _select_records():
    record = FinancialRecord
    payload = ValidationResult.payload
    return (
        select(record, IngestionRun.document_id, IngestionRun.id, Statement.id, Statement.statement_type,
               Statement.reported_entity, Statement.reporting_scope,
               ValidationResult.outcome, payload["review"]["blockers"], payload["review"]["use_restrictions"],
               payload["fiscal_period"]["method"].astext)
        .select_from(record)
        .join(TableCell, TableCell.id == record.cell_id)
        .join(TableBlock, TableBlock.id == TableCell.block_id)
        .join(Statement, and_(Statement.id == TableBlock.statement_id, Statement.run_id == TableBlock.run_id))
        .join(IngestionRun, IngestionRun.id == TableBlock.run_id)
        .join(FinancialExtractionRun, and_(FinancialExtractionRun.id == record.extraction_run_id,
                                          FinancialExtractionRun.ingestion_run_id == IngestionRun.id))
        .join(ValidationResult, and_(ValidationResult.validation_run_id == record.validation_run_id,
                                    ValidationResult.result_no == record.producing_result_no,
                                    ValidationResult.input_ordinal == record.validation_input_ordinal,
                                    ValidationResult.cell_id == record.cell_id))
    )


def _current(statement):
    versions = FinancialRecord.__table__.alias("newer_version")
    # Compare against every version of the same cell, including other extraction runs.
    newer = select(1).select_from(versions).where(
        versions.c.cell_id == FinancialRecord.cell_id, versions.c.version_no > FinancialRecord.version_no,
    )
    return statement.where(~newer.exists())


def _filtered(statement, filters):
    record = FinancialRecord
    period = filters.period
    conditions = {
        IngestionRun.document_id: filters.document_id, IngestionRun.id: filters.ingestion_run_id,
        Statement.statement_type: filters.statement_type, record.extraction_run_id: filters.extraction_run_id,
        record.account_code: filters.account_code, record.scope: filters.scope, record.metric_kind: filters.metric_kind,
        record.currency_code: filters.currency_code, record.reported_unit: filters.reported_unit,
        record.normalized_unit: filters.normalized_unit, record.currency_verified: filters.currency_verified,
        record.units_verified: filters.units_verified, record.review_status: filters.review_status,
        record.period_kind: period.kind, record.period_start: period.start, record.period_end: period.end,
        record.fiscal_status: period.status, record.column_context: period.column_context,
        record.instant_role: period.instant_role,
    }
    statement = statement.where(*(column == value for column, value in conditions.items() if value is not None))
    if filters.company_id is not None:
        association = select(1).select_from(CompanyDocument).where(
            CompanyDocument.company_id == filters.company_id, CompanyDocument.document_id == IngestionRun.document_id,
        )
        statement = statement.where(association.exists())
    if filters.normalized is not None:
        normalized = record.normalized_amount.is_not(None) if filters.normalized else record.normalized_amount.is_(None)
        statement = statement.where(normalized)
    if period.annual_calendar_only:
        statement = statement.where(
            record.period_kind == PeriodKind.INTERVAL, record.fiscal_status == "verified",
            record.period_start.is_not(None), record.period_end.is_not(None),
            ValidationResult.payload["fiscal_period"]["method"].astext == "derived_annual_calendar",
        )
    return statement


def _read(row, matched_company_id=None):
    (record, document_id, ingestion_id, statement_id, statement_type, entity, scope,
     outcome, blockers, restrictions, fiscal_method) = row
    return FinancialRead(_detached(record), document_id, ingestion_id, statement_id, statement_type,
                         entity, scope, matched_company_id, outcome, tuple(blockers or ()), tuple(restrictions or ()),
                         fiscal_method)


def _page(factory, statement, limit, after_id, company_id=None):
    if type(limit) is not int or not 1 <= limit <= _MAX_PAGE:
        raise ValueError(f"limit must be between 1 and {_MAX_PAGE}.")
    if after_id is not None:
        _id(after_id, "after_id")
        statement = statement.where(FinancialRecord.id > after_id)
    with open_session(factory) as session:
        rows = session.execute(statement.order_by(FinancialRecord.id).limit(limit + 1)).all()
        items = tuple(_read(row, company_id) for row in rows[:limit])
    return FinancialPage(items, items[-1].record.id if len(rows) > limit else None)


def query_financial_records(
    *, session_factory: sessionmaker[Session], filters: FinancialFilters = FinancialFilters(),
    limit: int = 100, after_id: int | None = None,
) -> FinancialPage:
    """Return current interpretations in ascending record ID order."""
    if not isinstance(filters, FinancialFilters):
        raise ValueError("Use FinancialFilters to query financial records.")
    return _page(session_factory, _filtered(_current(_select_records()), filters), limit, after_id, filters.company_id)


def get_financial_record(record_id: int, *, session_factory: sessionmaker[Session]) -> FinancialRead | None:
    """Return exactly one stored version by record ID."""
    _id(record_id, "record_id")
    with open_session(session_factory) as session:
        row = session.execute(_select_records().where(FinancialRecord.id == record_id)).one_or_none()
        return _read(row) if row is not None else None


def get_current_financial_record(cell_id: int, *, session_factory: sessionmaker[Session]) -> FinancialRead | None:
    """Return the current interpretation of one exact persisted source cell."""
    _id(cell_id, "cell_id")
    with open_session(session_factory) as session:
        row = session.execute(_current(_select_records()).where(FinancialRecord.cell_id == cell_id)).one_or_none()
        return _read(row) if row is not None else None


def query_financial_history(
    cell_id: int, *, session_factory: sessionmaker[Session], limit: int = 100, after_id: int | None = None,
) -> FinancialPage:
    """Return explicit history for a source cell in ascending record ID order."""
    _id(cell_id, "cell_id")
    return _page(session_factory, _select_records().where(FinancialRecord.cell_id == cell_id), limit, after_id)
