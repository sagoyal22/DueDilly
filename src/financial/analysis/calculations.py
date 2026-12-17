"""Deterministic profitability and growth calculations over resolved draft inputs."""

from dataclasses import replace
from decimal import Context, Decimal, DecimalException, ROUND_HALF_EVEN, localcontext

from src.financial.analysis.contracts import AnalysisIssue, AnalysisRequest, CalculationStatus, MetricResult
from src.financial.analysis.operand_resolution import OperandResolution, _observations, resolve_operands
from src.financial.analysis.registry import METRIC_REGISTRY

_PRECISION = 34
_GUARD_DIGITS = 8
_HUNDRED = Decimal(100)
_TWO = Decimal(2)
_ONE = Decimal(1)


class UndefinedCalculation(ValueError):
    """A financial arithmetic expression is outside its supported domain."""


def _context(precision=_PRECISION):
    return Context(prec=precision, rounding=ROUND_HALF_EVEN)


def _finite(value):
    if not isinstance(value, Decimal) or not value.is_finite():
        raise UndefinedCalculation("Financial calculations require finite Decimal values.")


def divide(numerator: Decimal, denominator: Decimal) -> Decimal:
    """Divide to 34 significant digits, requiring a strictly positive denominator."""
    _finite(numerator)
    _finite(denominator)
    if denominator <= 0:
        raise UndefinedCalculation("The denominator must be strictly positive.")
    try:
        return _context().divide(numerator, denominator)
    except DecimalException:
        raise UndefinedCalculation("The ratio exceeds the Decimal arithmetic domain.") from None


def round_for_display(value: Decimal, places: int = 2) -> Decimal:
    """Round a separate display value, leaving the calculation result unchanged."""
    _finite(value)
    if type(places) is not int or not 0 <= places <= _PRECISION:
        raise ValueError("Display places must be an integer from 0 through 34.")
    try:
        quantum = Decimal((0, (1,), -places))
        return _context(max(_PRECISION, value.adjusted() + places + 2)).quantize(value, quantum)
    except DecimalException:
        raise UndefinedCalculation("The display value exceeds the Decimal arithmetic domain.") from None


def _exact_context(*values, extra=6):
    for value in values:
        _finite(value)
    upper = max(value.adjusted() for value in values)
    lower = min(value.as_tuple().exponent for value in values)
    return localcontext(_context(max(_PRECISION, upper - lower + extra)))


def _margin(values, _span):
    net, revenue = values["net_income"], values["revenue"]
    with _exact_context(net):
        numerator = net * _HUNDRED
    return divide(numerator, revenue)


def _return(values, balance):
    net = values["net_income"]
    opening, closing = values[f"opening_{balance}"], values[f"closing_{balance}"]
    with _exact_context(net, opening, closing):
        average = (opening + closing) / _TWO
        numerator = net * _HUNDRED
    return divide(numerator, average)


def _growth(values, _span):
    current, prior = values["current"], values["prior"]
    with _exact_context(current, prior):
        numerator = (current - prior) * _HUNDRED
    return divide(numerator, prior)


def _cagr(values, span):
    current, prior = values["current"], values["prior"]
    _finite(current)
    _finite(prior)
    if current <= 0 or prior <= 0 or span is None or span.years <= 0:
        raise UndefinedCalculation("CAGR requires positive endpoint values and a positive evidenced fiscal span.")
    precision = _PRECISION + _GUARD_DIGITS + max(0, prior.adjusted() - min(
        current.as_tuple().exponent, prior.as_tuple().exponent,
    ))
    with localcontext(_context(precision)):
        growth = ((current / prior) ** (_ONE / Decimal(span.years)) - _ONE) * _HUNDRED
    return _context().plus(growth)


def _percent(numerator, denominator):
    with _exact_context(numerator):
        scaled = numerator * _HUNDRED
    return divide(scaled, denominator)


def _free_cash_flow(values):
    operating, capex = values["cf_operating_cash"], values["cf_capital_expenditure"]
    with _exact_context(operating, capex):
        return operating - capex


_EXECUTORS = {
    "net_profit_margin": _margin,
    "return_on_assets": lambda values, _: _return(values, "total_assets"),
    "return_on_equity": lambda values, _: _return(values, "total_equity"),
    "revenue_growth": _growth,
    "net_income_growth": _growth,
    "eps_growth": _growth,
    "cagr": _cagr,
    "current_ratio": lambda values, _: divide(values["total_current_assets"], values["total_current_liabilities"]),
    "cash_ratio": lambda values, _: divide(values["cash_and_cash_equivalents"], values["total_current_liabilities"]),
    "quick_ratio": lambda values, _: _quick(values),
    "debt_to_equity": lambda values, _: divide(values["gross_debt"], values["total_equity"]),
    "net_debt": lambda values, _: _net_debt(values),
    "free_cash_flow": lambda values, _: _free_cash_flow(values),
    "operating_cash_flow_margin": lambda values, _: _percent(values["cf_operating_cash"], values["revenue"]),
    "operating_cash_flow_to_net_income": lambda values, _: divide(values["cf_operating_cash"], values["net_income"]),
    "capital_expenditure_intensity": lambda values, _: _percent(values["cf_capital_expenditure"], values["revenue"]),
    "free_cash_flow_conversion": lambda values, _: _percent(values["free_cash_flow"], values["net_income"]),
    "net_working_capital": lambda values, _: _sum(values["total_current_assets"],
                                                   values["total_current_liabilities"].copy_negate()),
    "asset_turnover": lambda values, _: _turnover(values, "total_assets", "revenue"),
    "days_inventory_outstanding": lambda values, _: divide(values["period_days"], values["inventory_turnover"]),
    "days_sales_outstanding": lambda values, _: _credit_days(values, "trade_receivables", "net_credit_sales"),
    "days_payable_outstanding": lambda values, _: _credit_days(values, "trade_payables", "net_credit_purchases"),
    "cash_conversion_cycle": lambda values, _: _sum(values["days_inventory_outstanding"],
                                                     values["days_sales_outstanding"],
                                                     values["days_payable_outstanding"].copy_negate()),
}


def _turnover(values, balance, flow):
    opening, closing = values[f"opening_{balance}"], values[f"closing_{balance}"]
    with _exact_context(opening, closing):
        average = (opening + closing) / _TWO
    return divide(values[flow], average)


def _credit_days(values, balance, flow):
    opening, closing, days = values[f"opening_{balance}"], values[f"closing_{balance}"], values["period_days"]
    with _exact_context(opening, closing, days, extra=len(days.as_tuple().digits) + 6):
        weighted = (opening + closing) / _TWO * days
    return divide(weighted, values[flow])


def _quick(values):
    quick = _sum(values["cash_and_cash_equivalents"], values["trade_receivables"],
                 values["liquid_short_term_investments"])
    return divide(quick, values["total_current_liabilities"])


def _sum(*values):
    with _exact_context(*values):
        return sum(values, Decimal(0))


def _net_debt(values):
    debt, cash = values["gross_debt"], values["unrestricted_cash"]
    with _exact_context(debt, cash):
        return debt - cash


def _result(metric, status, resolution, *, value=None, dimensions=None, extra_issue=None):
    observations = _observations(resolution.operands)
    alternatives = {item.citation.financial_record_id: item
                    for choice in resolution.operands for item in choice.alternatives}
    span = next((choice.fiscal_year_span for choice in resolution.operands if choice.fiscal_year_span is not None), None)
    issues = resolution.issues + ((extra_issue,) if extra_issue is not None else ())
    return MetricResult(metric.id, status, metric.unit, value=value, operands=observations, issues=issues,
                        dimensions=dimensions, formula=metric.formula,
                        alternatives=tuple(alternatives[key] for key in sorted(alternatives)), fiscal_year_span=span,
                        balance_compositions=tuple(choice.composition for choice in resolution.operands
                                                   if choice.composition is not None),
                        gross_cash_capex=next((choice.capex_evidence for choice in resolution.operands
                                              if choice.capex_evidence is not None), None),
                        dependencies=tuple(choice.dependency for choice in resolution.operands
                                           if choice.dependency is not None),
                        credit_flows=tuple(choice.credit_flow for choice in resolution.operands
                                           if choice.credit_flow is not None))


def calculate_profitability_growth(request: AnalysisRequest, resolution: OperandResolution) -> MetricResult:
    """Calculate one registered profitability or growth metric from a resolved draft set."""
    return _calculate(request, resolution, {"profitability", "growth"})


def calculate_liquidity_leverage(request: AnalysisRequest, resolution: OperandResolution) -> MetricResult:
    """Calculate one registered liquidity or leverage metric from a resolved draft set."""
    return _calculate(request, resolution, {"liquidity_leverage"})


def calculate_cash_flow_quality(request: AnalysisRequest, resolution: OperandResolution) -> MetricResult:
    """Calculate one registered cash flow or earnings-quality metric."""
    return _calculate(request, resolution, {"cash_flow_quality"})


def calculate_efficiency_working_capital(request: AnalysisRequest, resolution: OperandResolution) -> MetricResult:
    """Calculate one efficiency or working capital metric from resolved evidence."""
    return _calculate(request, resolution, {"efficiency"})


def _verify_dependency(request, supplied):
    definition = METRIC_REGISTRY[supplied.metric_id]
    pins = tuple(item.citation.financial_record_id for item in supplied.operands)
    if (supplied.gross_cash_capex is not None and supplied.gross_cash_capex.record_id not in pins
            or any(flow.anchor_record_id not in pins for flow in supplied.credit_flows)):
        return False
    child = replace(request, metric_ids=(definition.id,), balance_compositions=(), record_ids=pins,
                    gross_cash_capex=supplied.gross_cash_capex, credit_flows=supplied.credit_flows)
    resolved = resolve_operands(child, supplied.operands, dependencies=supplied.dependencies)[0]
    actual = _calculate(child, resolved, {definition.category})
    return actual.status is CalculationStatus.CALCULATED_DRAFT and all(
        getattr(actual, key) == getattr(supplied, key)
        for key in ("value", "unit", "formula", "dimensions", "operands", "gross_cash_capex", "dependencies", "credit_flows")
    )


def _calculate(request, resolution, categories):
    metric = METRIC_REGISTRY.get(resolution.metric_id)
    if metric is None or metric.category not in categories or metric.id not in request.metric_ids:
        raise ValueError("The resolution must identify a requested metric in this calculation category.")
    if resolution.failure is not None:
        return _result(metric, resolution.failure, resolution)
    if any(issue.blocking for issue in resolution.issues):
        return _result(metric, CalculationStatus.RESTRICTED, resolution)

    observations = _observations(resolution.operands)
    pinned_ids = tuple(item.citation.financial_record_id for item in observations)
    if len(set(pinned_ids)) != len(pinned_ids) or (request.record_ids and not set(pinned_ids) <= set(request.record_ids)):
        return _result(metric, CalculationStatus.RESTRICTED, resolution,
                       extra_issue=AnalysisIssue("pinned_operands", "The operands do not match the requested record pins.", True))
    capex = request.gross_cash_capex
    dependencies = tuple(choice.dependency for choice in resolution.operands if choice.dependency is not None)
    check_request = replace(request, metric_ids=(metric.id,), record_ids=pinned_ids,
                            credit_flows=tuple(flow for flow in request.credit_flows if flow.anchor_record_id in pinned_ids),
                            gross_cash_capex=capex if capex is not None and capex.record_id in pinned_ids else None,
                            balance_compositions=tuple(item for item in request.balance_compositions
                                                       if set(item.record_ids) <= set(pinned_ids)))
    checked = resolve_operands(check_request, observations, dependencies=dependencies)[0]
    if checked.failure is not None:
        return _result(metric, checked.failure, replace(resolution, issues=resolution.issues + checked.issues))
    if tuple(replace(choice, alternatives=()) for choice in resolution.operands) != tuple(
        replace(choice, alternatives=()) for choice in checked.operands
    ):
        return _result(metric, CalculationStatus.RESTRICTED, resolution,
                       extra_issue=AnalysisIssue("operand_assignment", "The supplied assignments differ from the resolved evidence.", True))
    executor = _EXECUTORS.get(metric.id)
    if executor is None:
        return _result(metric, CalculationStatus.MISSING_INPUT, resolution,
                       extra_issue=AnalysisIssue("unsupported_taxonomy", metric.limitation, True))
    if dependencies and any(not _verify_dependency(check_request, dependency) for dependency in dependencies):
        return _result(metric, CalculationStatus.RESTRICTED, resolution,
                       extra_issue=AnalysisIssue("dependency_evidence", "A derived result failed exact evidence reassessment.", True))

    try:
        values = {choice.requirement.name: (
            choice.selected.value.normalized_amount.copy_abs() if choice.capex_evidence is not None
            else choice.selected.value.normalized_amount if choice.selected is not None
            else choice.credit_flow.amount if choice.credit_flow is not None
            else choice.dependency.value if choice.dependency is not None
            else _sum(*(item.value.normalized_amount for item in choice.components))
        ) for choice in checked.operands if choice.selected is not None or choice.components
                  or choice.dependency is not None or choice.credit_flow is not None}
        if metric.id in {"days_inventory_outstanding", "days_sales_outstanding", "days_payable_outstanding"}:
            values["period_days"] = Decimal((request.period.end - request.period.start).days + 1)
        value = executor(values, check_request.fiscal_year_span)
    except (UndefinedCalculation, DecimalException) as error:
        message = str(error) if isinstance(error, UndefinedCalculation) else "The result exceeds the Decimal arithmetic domain."
        return _result(metric, CalculationStatus.UNDEFINED, resolution,
                       extra_issue=AnalysisIssue("arithmetic_domain", message, True))
    dimensions = replace(observations[0].dimensions, period=request.period)
    return _result(metric, CalculationStatus.CALCULATED_DRAFT, resolution, value=value, dimensions=dimensions)
