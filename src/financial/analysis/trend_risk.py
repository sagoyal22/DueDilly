"""Deterministic provisional trend comparisons and focused risk signals."""

from dataclasses import asdict, dataclass, field
from decimal import Decimal
from enum import StrEnum
from types import MappingProxyType

from src.financial.analysis.calculations import _exact_context, _percent
from src.financial.analysis.contracts import CalculationStatus, MetricResult, MetricUnit, SelectedObservation
from src.financial.analysis.registry import METRIC_REGISTRY
from src.financial.pipeline import _json_ready
from src.financial.taxonomy import ACCOUNTS_BY_CODE, MetricKind, PeriodKind


class EvidenceMode(StrEnum):
    RUNTIME = "runtime"
    BENCHMARK = "benchmark"


class EvaluationStatus(StrEnum):
    EVALUATED = "evaluated"
    TRIGGERED = "triggered"
    NOT_TRIGGERED = "not_triggered"
    INSUFFICIENT = "insufficient_evidence"
    RESTRICTED = "restricted"


class Direction(StrEnum):
    INCREASING = "increasing"
    DECREASING = "decreasing"
    UNCHANGED = "unchanged"


class TrendClass(StrEnum):
    SUSTAINED_INCREASE = "sustained_increase"
    SUSTAINED_DECREASE = "sustained_decrease"
    STABLE = "stable"
    MIXED = "mixed"


@dataclass(frozen=True, slots=True)
class SeriesPoint:
    """A labeled calculated metric or pinned source observation."""

    mode: EvidenceMode
    input: MetricResult | SelectedObservation

    def __post_init__(self):
        if not isinstance(self.mode, EvidenceMode) or not isinstance(self.input, (MetricResult, SelectedObservation)):
            raise ValueError("Supply a typed evidence mode and financial input.")

    @property
    def key(self):
        return self.input.metric_id if isinstance(self.input, MetricResult) else self.input.account_code

    @property
    def value(self):
        return self.input.value if isinstance(self.input, MetricResult) else self.input.value.normalized_amount

    @property
    def dimensions(self):
        return self.input.dimensions

    @property
    def operands(self):
        return self.input.operands if isinstance(self.input, MetricResult) else (self.input,)

    @property
    def unit(self):
        return self.input.unit if isinstance(self.input, MetricResult) else MetricUnit.CURRENCY


@dataclass(frozen=True, slots=True)
class PeriodChange:
    absolute: Decimal
    percent: Decimal | None
    percentage_points: Decimal | None
    direction: Direction


@dataclass(frozen=True, slots=True)
class TrendResult:
    metric_id: str
    status: EvaluationStatus
    inputs: tuple[SeriesPoint, ...]
    changes: tuple[PeriodChange, ...] = ()
    classification: TrendClass | None = None
    reason: str | None = None
    provisional: bool = field(default=True, init=False)

    def to_dict(self):
        return _json_ready(asdict(self))


def _definition_ok(result):
    metric = METRIC_REGISTRY.get(result.metric_id)
    return (
        metric is not None and result.status is CalculationStatus.CALCULATED_DRAFT
        and result.unit == metric.unit and result.formula == metric.formula
        and tuple(dep.metric_id for dep in result.dependencies)
        == tuple(item.metric_id for item in metric.operands if item.metric_id is not None)
        and all(_definition_ok(dep) and dep.dimensions == result.dimensions
                and all(item in result.operands for item in dep.operands) for dep in result.dependencies)
    )


def _point_issue(point, uses):
    item = point.input
    if isinstance(item, MetricResult):
        if item.status is CalculationStatus.RESTRICTED:
            return EvaluationStatus.RESTRICTED, "A required metric is restricted."
        if not _definition_ok(item):
            return EvaluationStatus.INSUFFICIENT, "A metric or derived dependency is unavailable or incompatible."
    else:
        account = ACCOUNTS_BY_CODE.get(point.key)
        if (account is None or account.metric_kind is not MetricKind.MONETARY or item.statement_type != account.statement_type
                or item.dimensions.metric_kind != account.metric_kind
                or item.dimensions.period.kind != account.period_semantics.kind):
            return EvaluationStatus.INSUFFICIENT, "The source account or period does not match its canonical definition."
        if item.value.reported_amount is None:
            return EvaluationStatus.INSUFFICIENT, "A normalized observation requires an original reported amount."
    dims = point.dimensions
    if (point.value is None or not isinstance(point.value, Decimal) or not point.value.is_finite()
            or dims is None or dims.fiscal_status != "verified" or dims.period.kind is None or dims.period.end is None
            or dims.period.kind == PeriodKind.INTERVAL and dims.period.start is None
            or not dims.reporting_entity or dims.scope == "unknown" or not dims.currency_code or not dims.normalized_unit):
        return EvaluationStatus.INSUFFICIENT, "An input lacks a finite value, verified period or compatible dimensions."
    if any(uses.intersection(item.blocking_uses) or any(uses.intersection(rule.uses) for rule in item.use_restrictions)
           for item in point.operands):
        return EvaluationStatus.RESTRICTED, "Original validation restricts the required analytical use."
    if any(not item.value.units_verified or not item.value.currency_verified for item in point.operands):
        return EvaluationStatus.INSUFFICIENT, "Normalized operand units and currency must be verified."
    return None


def _dimensions(point):
    dims = point.dimensions
    return (point.mode, dims.reporting_entity, dims.scope, dims.currency_code, dims.normalized_unit, dims.metric_kind)


def _comparable_periods(first, second):
    if first.kind != second.kind or first.end >= second.end:
        return False
    if first.kind == PeriodKind.INSTANT:
        return first.instant_role == second.instant_role
    if first.end >= second.start:
        return False
    # Compare equal-length durations or like-for-like year-over-year windows across a leap day.
    days = (first.end - first.start).days - (second.end - second.start).days
    return days == 0 or (abs(days) == 1 and first.start.month == second.start.month
                         and first.start.day == second.start.day and first.end.month == second.end.month
                         and first.end.day == second.end.day)


def _consecutive(first, second):
    return (second.start is not None and (second.start - first.end).days == 1
            or second.end.year == first.end.year + 1
            and (second.end.month, second.end.day) == (first.end.month, first.end.day))


def compare_trend(metric_id: str, points: tuple[SeriesPoint, ...]) -> TrendResult:
    """Compare verified observations ordered from earliest to latest."""
    if len(points) < 2:
        return TrendResult(metric_id, EvaluationStatus.INSUFFICIENT, points, reason="At least two periods are required.")
    if any(point.key != metric_id for point in points):
        return TrendResult(metric_id, EvaluationStatus.INSUFFICIENT, points, reason="Inputs must use the same metric or account.")
    issues = tuple(issue for point in points if (issue := _point_issue(
        point, {"normalization", "account_analysis", "comparison"},
    )) is not None)
    if issues:
        status, reason = next((issue for issue in issues if issue[0] is EvaluationStatus.RESTRICTED), issues[0])
        return TrendResult(metric_id, status, points, reason=reason)
    if any((_dimensions(point), point.unit) != (_dimensions(points[0]), points[0].unit) for point in points):
        return TrendResult(metric_id, EvaluationStatus.INSUFFICIENT, points, reason="Evidence modes or financial dimensions differ.")
    records = {}
    for point in points:
        for operand in point.operands:
            if records.setdefault(operand.citation.financial_record_id, operand) != operand:
                return TrendResult(metric_id, EvaluationStatus.INSUFFICIENT, points, reason="Pinned record evidence conflicts.")
    windows = tuple((a.dimensions.period, b.dimensions.period) for a, b in zip(points, points[1:]))
    if any(not _comparable_periods(a, b) for a, b in windows):
        return TrendResult(metric_id, EvaluationStatus.INSUFFICIENT, points, reason="Reporting periods are unordered, overlapping or incompatible.")
    changes = []
    for first, second in zip(points, points[1:]):
        with _exact_context(first.value, second.value):
            delta = second.value - first.value
        direction = Direction.INCREASING if delta > 0 else Direction.DECREASING if delta < 0 else Direction.UNCHANGED
        changes.append(PeriodChange(delta, _percent(delta, first.value) if first.value > 0 else None,
                                    delta if first.unit is MetricUnit.PERCENT else None, direction))
    classification = None
    if len(points) >= 3 and all(_consecutive(a, b) for a, b in windows):
        direction_set = {item.direction for item in changes}
        classification = ({Direction.INCREASING: TrendClass.SUSTAINED_INCREASE,
                           Direction.DECREASING: TrendClass.SUSTAINED_DECREASE,
                           Direction.UNCHANGED: TrendClass.STABLE}[next(iter(direction_set))]
                          if len(direction_set) == 1 else TrendClass.MIXED)
    return TrendResult(metric_id, EvaluationStatus.EVALUATED, points, tuple(changes), classification)


@dataclass(frozen=True, slots=True)
class RiskRule:
    id: str
    inputs: tuple[str, ...]
    condition: str
    question: str


_RULES = (
    RiskRule("revenue_contraction", ("revenue",), "decrease", "Which revenue lines drove the observed change?"),
    RiskRule("profitability_deterioration", ("net_profit_margin",), "decrease", "Which items account for the margin change?"),
    RiskRule("operating_cash_flow_deterioration", ("cf_operating_cash",), "decrease", "Which operating cash movements changed?"),
    RiskRule("positive_earnings_negative_cash", ("net_income", "cf_operating_cash"), "opposite_signs",
             "What explains the reconciliation between earnings and operating cash?"),
    RiskRule("negative_free_cash_flow", ("free_cash_flow",), "negative", "How much of the cash outflow reflects capital investment?"),
    RiskRule("negative_working_capital", ("net_working_capital",), "negative", "How does the balance relate to the operating cycle?"),
    RiskRule("deteriorating_liquidity", ("current_ratio",), "decrease", "Which current assets and liabilities changed?"),
    RiskRule("increasing_leverage", ("debt_to_equity",), "increase", "Which debt or equity balances changed?"),
    RiskRule("deteriorating_interest_coverage", ("interest_coverage",), "decrease", "How did operating profit and interest move?"),
    RiskRule("increasing_collection_days", ("days_sales_outstanding",), "increase", "Which receivable balances or credit sales changed?"),
    RiskRule("increasing_inventory_days", ("days_inventory_outstanding",), "increase", "Which inventory balances or cost of sales changed?"),
    RiskRule("lengthening_cash_conversion_cycle", ("cash_conversion_cycle",), "increase", "Which cycle components changed?"),
)
RISK_REGISTRY = MappingProxyType({rule.id: rule for rule in _RULES})


@dataclass(frozen=True, slots=True)
class RiskResult:
    rule_id: str
    status: EvaluationStatus
    inputs: tuple[SeriesPoint, ...]
    observed_condition: str
    threshold: Decimal
    change: PeriodChange | None = None
    reason: str | None = None
    question: str | None = None
    provisional: bool = field(default=True, init=False)

    def to_dict(self):
        return _json_ready(asdict(self))


def evaluate_risk(rule_id: str, points: tuple[SeriesPoint, ...], *, threshold: Decimal = Decimal(0)) -> RiskResult:
    """Evaluate one explicit condition with a strict threshold in the input's output unit."""
    rule = RISK_REGISTRY[rule_id]
    if not isinstance(threshold, Decimal) or not threshold.is_finite() or threshold < 0:
        raise ValueError("Threshold must be a finite nonnegative Decimal.")
    condition = rule.condition
    if condition == "opposite_signs" and threshold != 0:
        raise ValueError("The opposite-sign condition uses zero boundaries.")

    def result(status, reason=None, change=None):
        return RiskResult(rule_id, status, points, condition, threshold, change, reason,
                          rule.question if status is EvaluationStatus.TRIGGERED else None)

    if condition in ("increase", "decrease"):
        trend = compare_trend(rule.inputs[0], points)
        if trend.status is not EvaluationStatus.EVALUATED:
            return result(trend.status, trend.reason)
        change = trend.changes[-1]
        magnitude = change.absolute if condition == "increase" else change.absolute.copy_negate()
        return result(EvaluationStatus.TRIGGERED if magnitude > threshold else EvaluationStatus.NOT_TRIGGERED, change=change)
    if tuple(point.key for point in points) != rule.inputs:
        return result(EvaluationStatus.INSUFFICIENT, "The required financial inputs are unavailable.")
    uses = {"normalization", "account_analysis"}
    if len({operand.citation.document_id for point in points for operand in point.operands}) > 1:
        uses.add("comparison")
    for point in points:
        if (issue := _point_issue(point, uses)) is not None:
            return result(*issue)
    if condition == "opposite_signs":
        left, right = points
        a, b = left.dimensions.period, right.dimensions.period
        if _dimensions(left) != _dimensions(right) or (a.kind, a.start, a.end) != (b.kind, b.start, b.end):
            return result(EvaluationStatus.INSUFFICIENT, "Income and operating cash must use compatible evidence for the same interval.")
        triggered = left.value > 0 and right.value < 0
    else:
        triggered = points[0].value < threshold.copy_negate()
    return result(EvaluationStatus.TRIGGERED if triggered else EvaluationStatus.NOT_TRIGGERED)
