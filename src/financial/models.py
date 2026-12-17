"""Intermediate contracts for interpreting immutable source financial cells."""

import re
from dataclasses import dataclass, field
from datetime import date
from decimal import Decimal
from math import isfinite
from typing import Literal

from src.financial.taxonomy import ACCOUNTS_BY_CODE, MetricKind, PeriodKind, PeriodSemantics
from src.ingestion.statement_detector import Scope, StatementType
from src.ingestion.table_extractor import FinancialCell, SourceText

MappingStatus = Literal["unmapped", "mapped", "ambiguous", "unsupported"]
ReviewStatus = Literal["pending", "needs_review", "rejected", "approved"]
_STATEMENTS = {"balance_sheet", "profit_and_loss", "cash_flow", "changes_in_equity"}


@dataclass(frozen=True)
class FinancialSource:
    """Reference one raw cell and retain the evidence needed for its citation."""

    document_id: str
    statement_set_key: str | None
    statement_id: str
    block_id: str
    row_id: str
    page_number: int
    cell: FinancialCell
    note_reference: str | None = None
    evidence: tuple[SourceText, ...] = ()
    unit_evidence: tuple[SourceText, ...] = ()
    ingestion_run_id: int | None = None
    column_role: Literal["value"] = "value"

    def __post_init__(self) -> None:
        identifiers = (self.document_id, self.statement_id, self.block_id, self.row_id, self.cell.column_id)
        if any(not identifier.strip() for identifier in identifiers):
            raise ValueError("Source identifiers must be nonblank.")
        if self.statement_set_key is not None and not self.statement_set_key.strip():
            raise ValueError("Statement-set key must be nonblank when supplied.")
        if self.page_number < 1:
            raise ValueError("Source page number must be one-based.")
        if self.column_role != "value":
            raise ValueError("A financial source must refer to a value column.")
        if self.cell.status not in {"reported", "zero", "dash", "empty", "ambiguous", "failed"}:
            raise ValueError("Unknown source extraction status.")
        if self.cell.bbox is not None:
            box = self.cell.bbox
            if len(box) != 4 or not all(map(isfinite, box)) or box[0] > box[2] or box[1] > box[3]:
                raise ValueError("Source bounding box must have four finite, ordered coordinates.")


@dataclass(frozen=True)
class ReportingPeriod:
    """The interpreted time window and the original reporting header."""

    kind: PeriodKind | None = None
    start: date | None = None
    end: date | None = None
    header: SourceText | None = None
    column_context: Literal["current", "comparative"] | None = None
    instant_role: PeriodSemantics | None = None

    def __post_init__(self) -> None:
        if self.kind is not None and not isinstance(self.kind, PeriodKind):
            raise ValueError("Period kind must be a PeriodKind.")
        if any(value is not None and type(value) is not date for value in (self.start, self.end)):
            raise ValueError("Reporting endpoints must be dates.")
        if self.kind is PeriodKind.INSTANT and self.start is not None:
            raise ValueError("An instant cannot have a start date.")
        if self.start is not None and self.end is not None and self.start > self.end:
            raise ValueError("Reporting start cannot be after reporting end.")
        if self.column_context not in {None, "current", "comparative"}:
            raise ValueError("Unknown reporting column context.")
        if self.instant_role is not None and (
            self.kind is not PeriodKind.INSTANT
            or not isinstance(self.instant_role, PeriodSemantics)
            or self.instant_role is PeriodSemantics.INTERVAL
        ):
            raise ValueError("An instant role requires an instant reporting period.")


@dataclass(frozen=True)
class FinancialValue:
    """Caller-supplied interpretations of a source value, in exact decimals."""

    reported_amount: Decimal | None = None
    reported_scale: int | None = None
    metric_kind: MetricKind | None = None
    currency_code: str | None = None
    currency_verified: bool = False
    reported_unit: str | None = None
    unit_multiplier: Decimal | None = None
    normalized_amount: Decimal | None = None
    normalized_unit: str | None = None
    units_verified: bool = False
    normalization_convention_version: str | None = None

    def __post_init__(self) -> None:
        amounts = (self.reported_amount, self.unit_multiplier, self.normalized_amount)
        if any(amount is not None and (not isinstance(amount, Decimal) or not amount.is_finite())
               for amount in amounts):
            raise ValueError("Financial amounts and multipliers must be finite Decimal values.")
        if self.unit_multiplier is not None and self.unit_multiplier <= 0:
            raise ValueError("Unit multiplier must be positive.")
        if self.reported_scale is not None and (type(self.reported_scale) is not int or self.reported_scale < 0):
            raise ValueError("Reported scale must be a nonnegative integer.")
        if self.metric_kind is not None and not isinstance(self.metric_kind, MetricKind):
            raise ValueError("Metric kind must be a MetricKind.")
        if self.currency_code is not None and not re.fullmatch(r"[A-Z]{3}", self.currency_code):
            raise ValueError("Currency code must be three uppercase letters.")
        if self.currency_verified and not self.currency_code:
            raise ValueError("Currency verification requires a currency code.")


@dataclass(frozen=True)
class FinancialObservation:
    """A reported value interpretation, with independently gated approval."""

    source: FinancialSource
    statement_type: StatementType
    reporting_scope: Scope = "unknown"
    reporting_entity: str | None = None
    reporting_company_id: int | None = None
    original_account_label: str | None = None
    canonical_account_code: str | None = None
    source_category_path: tuple[str, ...] = ()
    period: ReportingPeriod = ReportingPeriod()
    value: FinancialValue = FinancialValue()
    mapping_status: MappingStatus = "unmapped"
    review_status: ReviewStatus = "pending"
    review_reasons: tuple[str, ...] = ()
    unresolved_fields: tuple[str, ...] = ()
    ambiguity_indicators: tuple[str, ...] = ()
    value_origin: Literal["reported"] = field(default="reported", init=False)

    def __post_init__(self) -> None:
        if self.statement_type not in _STATEMENTS:
            raise ValueError("Expected a primary financial statement type.")
        if self.reporting_scope not in {"standalone", "consolidated", "unknown"}:
            raise ValueError("Unknown reporting scope.")
        if self.mapping_status not in {"unmapped", "mapped", "ambiguous", "unsupported"}:
            raise ValueError("Unknown account mapping status.")
        if self.review_status not in {"pending", "needs_review", "rejected", "approved"}:
            raise ValueError("Unknown observation review status.")
        if self.review_status == "approved":
            self._validate_approval()

    def _validate_approval(self) -> None:
        source, period, value = self.source, self.period, self.value
        cell = source.cell
        account = ACCOUNTS_BY_CODE.get(self.canonical_account_code or "")
        issues = []
        if not source.statement_set_key or not (cell.raw_text or "").strip() or cell.bbox is None:
            issues.append("source evidence")
        if cell.status not in {"reported", "zero"} or cell.eligibility is None or not cell.eligibility.eligible:
            issues.append("source eligibility")
        if (type(self.reporting_company_id) is not int or self.reporting_company_id <= 0
                or self.reporting_scope == "unknown"):
            issues.append("resolved company and scope")
        if (self.mapping_status != "mapped" or account is None
                or account.statement_type != self.statement_type or account.metric_kind != value.metric_kind
                or not (self.original_account_label or "").strip()):
            issues.append("resolved account and compatible metric kind")
        if (period.kind is None or period.end is None
                or (period.kind is PeriodKind.INTERVAL and period.start is None)
                or (account is not None and period.kind != account.period_semantics.kind)
                or (account is not None and account.period_semantics is PeriodSemantics.AS_OF
                    and period.instant_role not in {None, PeriodSemantics.AS_OF})
                or (account is not None and account.period_semantics in {PeriodSemantics.OPENING, PeriodSemantics.CLOSING}
                    and period.instant_role != account.period_semantics)):
            issues.append("complete compatible reporting period")
        if value.metric_kind in {MetricKind.MONETARY, MetricKind.PER_SHARE} and not value.currency_verified:
            issues.append("verified currency")
        if (not value.units_verified or not (value.normalized_unit or "").strip()
                or not (value.normalization_convention_version or "").strip()):
            issues.append("verified units and conventions")
        if value.reported_amount is None or value.reported_scale is None or value.normalized_amount is None:
            issues.append("reported and normalized decimal values and reported scale")
        elif cell.status == "zero" and (value.reported_amount != 0 or value.normalized_amount != 0):
            issues.append("explicit zero consistency")
        if self.unresolved_fields or self.ambiguity_indicators:
            issues.append("unresolved fields or ambiguity")
        if issues:
            raise ValueError("Cannot approve financial observation: " + "; ".join(issues))
