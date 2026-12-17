"""Typed requests, metric definitions and provisional analysis results."""

from __future__ import annotations

from dataclasses import asdict, dataclass
from decimal import Decimal
from enum import StrEnum
from typing import TYPE_CHECKING, Literal

from src.financial.models import FinancialValue, ReportingPeriod
from src.financial.pipeline import _json_ready
from src.financial.record_extractor import CellIdentity
from src.financial.taxonomy import ACCOUNTS_BY_CODE, MetricKind, PeriodKind
from src.financial.validation.approval import UseRestriction
from src.financial.validation.fiscal_periods import Status as FiscalStatus
from src.financial.validation.models import FinancialUse, ValidationEvidence
from src.ingestion.statement_detector import Scope, StatementType

if TYPE_CHECKING:
    from src.database.financial_evidence import FinancialCitation
    from src.database.validation_persistence import ValidationProducerRef


class CalculationStatus(StrEnum):
    CALCULATED_DRAFT = "calculated_draft"
    MISSING_INPUT = "missing_input"
    AMBIGUOUS_INPUT = "ambiguous_input"
    INCOMPATIBLE_DIMENSIONS = "incompatible_dimensions"
    UNRESOLVED_PERIOD = "unresolved_period"
    UNDEFINED = "undefined"
    RESTRICTED = "restricted"


class TaxonomySupport(StrEnum):
    DIRECT = "direct"
    DERIVED = "derived"
    ADDITIONAL_EVIDENCE = "additional_evidence"
    UNSUPPORTED = "unsupported"


class MetricUnit(StrEnum):
    PERCENT = "percent"
    TIMES = "times"
    CURRENCY = "currency"
    DAYS = "days"


class PeriodRequirement(StrEnum):
    SAME_INSTANT = "same_instant"
    SAME_INTERVAL = "same_interval"
    AVERAGE_BALANCES = "average_balances"
    MATCHED_PRIOR_INTERVAL = "matched_prior_interval"
    ANNUAL_ENDPOINTS = "annual_endpoints"
    ANNUAL_ENDING_AT_INSTANT = "annual_ending_at_instant"


class OperandWindow(StrEnum):
    CURRENT = "current"
    PRIOR = "prior"
    OPENING = "opening"
    CLOSING = "closing"


class SignPolicy(StrEnum):
    SIGNED = "signed"
    NONNEGATIVE_BALANCE = "nonnegative_balance"
    EXPENSE_MAGNITUDE = "expense_magnitude"
    CASH_OUTFLOW_MAGNITUDE = "cash_outflow_magnitude"


class DenominatorRule(StrEnum):
    NONE = "none"
    POSITIVE = "positive"


MetricCategory = Literal["profitability", "growth", "liquidity_leverage", "cash_flow_quality", "efficiency"]


def _positive_ids(ids):
    return all(type(value) is int and value > 0 for value in ids) and len(set(ids)) == len(ids)


@dataclass(frozen=True, slots=True)
class FiscalYearSpan:
    """Explicit annual endpoint evidence for the registry's revenue CAGR policy."""

    years: int
    prior_record_id: int
    current_record_id: int
    evidence: tuple[ValidationEvidence, ...]

    def __post_init__(self):
        if type(self.years) is not int or not _positive_ids((self.prior_record_id, self.current_record_id)):
            raise ValueError("A fiscal span needs an integer year count and two distinct exact record IDs.")
        if not self.evidence or any(item.basis not in ("explicit_source", "verified_external") for item in self.evidence):
            raise ValueError("A fiscal span needs explicit source or verified external evidence.")


@dataclass(frozen=True, slots=True)
class BalanceComposition:
    """Source-backed classification of exact, nonoverlapping balance records."""

    operand: Literal["gross_debt", "unrestricted_cash", "liquid_short_term_investments",
                     "quick_cash", "quick_receivables"]
    record_ids: tuple[int, ...]
    evidence: tuple[ValidationEvidence, ...]

    def __post_init__(self):
        if not self.record_ids or not _positive_ids(self.record_ids):
            raise ValueError("Balance composition requires distinct positive record pins.")
        if not self.evidence or any(item.basis not in ("explicit_source", "verified_external") for item in self.evidence):
            raise ValueError("Balance composition requires explicit source or verified external evidence.")


@dataclass(frozen=True, slots=True)
class GrossCashCapexEvidence:
    """Evidence for one complete gross cash purchase line and its displayed direction."""

    record_id: int
    direction: Literal["negative", "positive"]
    evidence: tuple[ValidationEvidence, ...]

    def __post_init__(self):
        if not _positive_ids((self.record_id,)) or self.direction not in ("negative", "positive"):
            raise ValueError("Gross cash capex requires an exact record pin and display direction.")
        if not self.evidence or any(item.basis not in ("explicit_source", "verified_external") for item in self.evidence):
            raise ValueError("Gross cash capex requires explicit source or verified external evidence.")


@dataclass(frozen=True, slots=True)
class CreditFlowEvidence:
    """A disclosed net credit flow tied to an exact closing balance source."""

    operand: Literal["net_credit_sales", "net_credit_purchases"]
    anchor_record_id: int
    amount: Decimal
    dimensions: FinancialDimensions
    evidence: tuple[ValidationEvidence, ...]

    def __post_init__(self):
        if self.operand not in ("net_credit_sales", "net_credit_purchases") or not _positive_ids((self.anchor_record_id,)):
            raise ValueError("Credit flows require a named operand and exact closing record pin.")
        if not isinstance(self.amount, Decimal) or not self.amount.is_finite():
            raise ValueError("Credit flows require finite Decimal amounts.")
        if not self.evidence or any(item.basis not in ("explicit_source", "verified_external") for item in self.evidence):
            raise ValueError("Credit flows require explicit source or verified external evidence.")


@dataclass(frozen=True, slots=True)
class AnalysisRequest:
    """Explicit source selection for a later resolver. An empty pinned list allows candidate selection."""

    metric_ids: tuple[str, ...]
    document_ids: tuple[int, ...]
    period: ReportingPeriod
    scope: Scope
    allow_draft: bool = False
    prior_period: ReportingPeriod | None = None
    record_ids: tuple[int, ...] = ()
    company_id: int | None = None
    extraction_run_ids: tuple[int, ...] = ()
    fiscal_year_span: FiscalYearSpan | None = None
    balance_compositions: tuple[BalanceComposition, ...] = ()
    gross_cash_capex: GrossCashCapexEvidence | None = None
    credit_flows: tuple[CreditFlowEvidence, ...] = ()

    def __post_init__(self):
        if (not self.metric_ids or not all(isinstance(key, str) and key.isidentifier() for key in self.metric_ids)
                or len(set(self.metric_ids)) != len(self.metric_ids)):
            raise ValueError("Supply distinct metric identifiers.")
        if not self.document_ids or not _positive_ids(self.document_ids) or not _positive_ids(self.record_ids):
            raise ValueError("Supply explicit document IDs and distinct positive pinned record IDs where available.")
        if not _positive_ids(self.extraction_run_ids) or (
            self.company_id is not None and not _positive_ids((self.company_id,))
        ):
            raise ValueError("Company and extraction qualifiers require positive persisted IDs.")
        if self.scope not in {"standalone", "consolidated"}:
            raise ValueError("Select standalone or consolidated reporting scope explicitly.")
        if not isinstance(self.period, ReportingPeriod) or (
            self.prior_period is not None and not isinstance(self.prior_period, ReportingPeriod)
        ):
            raise ValueError("Analysis uses typed reporting periods.")
        if type(self.allow_draft) is not bool:
            raise ValueError("Draft analysis consent must be explicit.")
        if self.fiscal_year_span is not None and not isinstance(self.fiscal_year_span, FiscalYearSpan):
            raise ValueError("Supply typed fiscal-year span evidence.")
        if (any(not isinstance(item, BalanceComposition) for item in self.balance_compositions)
                or len({item.operand for item in self.balance_compositions}) != len(self.balance_compositions)
                or any(not set(item.record_ids) <= set(self.record_ids) for item in self.balance_compositions)):
            raise ValueError("Each unique balance composition must use explicitly requested record pins.")
        if self.gross_cash_capex is not None and (
            not isinstance(self.gross_cash_capex, GrossCashCapexEvidence)
            or self.gross_cash_capex.record_id not in self.record_ids
        ):
            raise ValueError("Gross cash capex evidence must use an explicitly requested record pin.")
        if (any(not isinstance(item, CreditFlowEvidence) or item.anchor_record_id not in self.record_ids
                for item in self.credit_flows) or len({item.operand for item in self.credit_flows}) != len(self.credit_flows)):
            raise ValueError("Each credit flow requires a unique operand and an explicitly requested closing pin.")


@dataclass(frozen=True, slots=True)
class OperandRequirement:
    name: str
    metric_kind: MetricKind | None
    period_kind: PeriodKind
    window: OperandWindow = OperandWindow.CURRENT
    sign: SignPolicy = SignPolicy.SIGNED
    account_code: str | None = None
    metric_id: str | None = None
    evidence: str | None = None

    def __post_init__(self):
        if not self.name.isidentifier() or sum(
            item is not None for item in (self.account_code, self.metric_id, self.evidence)
        ) != 1:
            raise ValueError("An operand needs one named account, dependency or evidence requirement.")
        if (self.metric_kind is None and self.metric_id is None
                or self.metric_kind is not None and not isinstance(self.metric_kind, MetricKind)
                or not isinstance(self.period_kind, PeriodKind) or not isinstance(self.window, OperandWindow)
                or not isinstance(self.sign, SignPolicy)):
            raise ValueError("Use typed dimensions, period windows and sign policies.")
        if self.account_code is not None:
            account = ACCOUNTS_BY_CODE.get(self.account_code)
            if account is None or (account.metric_kind, account.period_semantics.kind) != (
                self.metric_kind, self.period_kind,
            ):
                raise ValueError("Operand dimensions must match an existing canonical account.")
        if self.window in (OperandWindow.OPENING, OperandWindow.CLOSING) and self.period_kind != PeriodKind.INSTANT:
            raise ValueError("Opening and closing observations must be instant balances.")


@dataclass(frozen=True, slots=True)
class MetricDefinition:
    id: str
    display_name: str
    category: MetricCategory
    interpretation: str
    formula: str
    operands: tuple[OperandRequirement, ...]
    period: PeriodRequirement
    unit: MetricUnit
    denominator: DenominatorRule
    support: TaxonomySupport
    limitation: str


@dataclass(frozen=True, slots=True)
class FinancialDimensions:
    period: ReportingPeriod
    fiscal_status: FiscalStatus
    scope: Scope
    reporting_entity: str | None
    currency_code: str | None
    normalized_unit: str | None
    metric_kind: MetricKind | None


@dataclass(frozen=True, slots=True)
class FindingReference:
    validation_run_id: int
    result_no: int

    def __post_init__(self):
        if not all(type(item) is int and item > 0 for item in (self.validation_run_id, self.result_no)):
            raise ValueError("Finding references require positive persisted IDs.")


@dataclass(frozen=True, slots=True)
class AnalysisIssue:
    code: str
    message: str
    blocking: bool
    findings: tuple[FindingReference, ...] = ()


@dataclass(frozen=True, slots=True)
class SelectedObservation:
    """A pinned source observation with its original producer and upstream restrictions."""

    citation: FinancialCitation
    producer: ValidationProducerRef
    account_code: str | None
    value: FinancialValue
    dimensions: FinancialDimensions
    readiness_blockers: tuple[str, ...] = ()
    use_restrictions: tuple[UseRestriction, ...] = ()
    findings: tuple[FindingReference, ...] = ()
    review_status: Literal["needs_review"] = "needs_review"
    blocking_uses: tuple[FinancialUse, ...] = ()
    statement_type: StatementType | None = None
    source_identity: CellIdentity | None = None

    def __post_init__(self):
        if not _positive_ids((self.citation.financial_record_id,)) or not all(
            type(value) is int and value > 0 for value in (
                self.citation.version_no, self.producer.validation_run_id, self.producer.input_ordinal,
                self.producer.extraction_run_id, self.producer.result_no, self.producer.cell_id,
            )
        ):
            raise ValueError("Observation lineage requires persisted record and producer identities.")
        if (self.citation.cell_id, self.citation.extraction_run_id) != (self.producer.cell_id, self.producer.extraction_run_id):
            raise ValueError("Citation and original producer must point to the same persisted input.")
        if self.source_identity is not None and (
            self.source_identity.document_id, self.source_identity.statement_type, self.source_identity.page_number
        ) != (self.citation.sha256, self.statement_type, self.citation.pdf_page_number):
            raise ValueError("Source identity disagrees with the exact financial citation.")
        if (self.value.metric_kind, self.value.currency_code, self.value.normalized_unit) != (
            self.dimensions.metric_kind, self.dimensions.currency_code, self.dimensions.normalized_unit,
        ):
            raise ValueError("Observation values and dimensions must agree.")
        if self.account_code is not None and self.account_code not in ACCOUNTS_BY_CODE:
            raise ValueError("Unknown canonical account.")
        if self.review_status != "needs_review":
            raise ValueError("Task 8 analytical inputs must retain their draft review state.")


@dataclass(frozen=True, slots=True)
class MetricResult:
    metric_id: str
    status: CalculationStatus
    unit: MetricUnit
    value: Decimal | None = None
    operands: tuple[SelectedObservation, ...] = ()
    issues: tuple[AnalysisIssue, ...] = ()
    dimensions: FinancialDimensions | None = None
    formula: str | None = None
    alternatives: tuple[SelectedObservation, ...] = ()
    fiscal_year_span: FiscalYearSpan | None = None
    dependencies: tuple[MetricResult, ...] = ()
    balance_compositions: tuple[BalanceComposition, ...] = ()
    gross_cash_capex: GrossCashCapexEvidence | None = None
    credit_flows: tuple[CreditFlowEvidence, ...] = ()

    def __post_init__(self):
        if not isinstance(self.status, CalculationStatus) or not isinstance(self.unit, MetricUnit):
            raise ValueError("Use typed calculation status and output unit.")
        if self.status is CalculationStatus.CALCULATED_DRAFT:
            if (not isinstance(self.value, Decimal) or not self.value.is_finite()
                    or not self.operands or self.dimensions is None or any(issue.blocking for issue in self.issues)):
                raise ValueError("A calculated draft needs a finite result, evidence and compatible dimensions.")
        elif self.value is not None or not self.issues:
            raise ValueError("Unavailable results require an explicit diagnostic and no amount.")

    def to_dict(self) -> dict:
        """Serialize Decimals exactly as strings and retain the draft status and evidence."""
        return _json_ready(asdict(self))
