"""Deterministic calculation tests with independently specified synthetic results."""

from dataclasses import replace
from datetime import date
from decimal import Decimal, localcontext

import pytest

from src.financial.analysis.calculations import UndefinedCalculation, calculate_profitability_growth, divide, round_for_display
from src.financial.analysis.contracts import AnalysisIssue, CalculationStatus, FiscalYearSpan, MetricUnit
from src.financial.analysis.operand_resolution import resolve_operands
from src.financial.models import ReportingPeriod
from src.financial.taxonomy import PeriodKind
from src.financial.validation.models import ValidationEvidence, ValidationTarget
from test_operand_resolution import FY24, FY25, candidate, request


def evaluate(metric, *records, **options):
    desired = request(metric, **options)
    operands = resolve_operands(desired, records)[0]
    return calculate_profitability_growth(desired, operands)


@pytest.mark.parametrize("income, expected", [("15", "25"), ("-15", "-25"), ("0", "0")])
def test_net_margin_preserves_profit_or_loss(income, expected):
    result = evaluate("net_profit_margin", candidate("net_income", 1, number=income),
                      candidate("revenue", 2, number="60"))
    assert result.status == CalculationStatus.CALCULATED_DRAFT
    assert result.value == Decimal(expected) and result.unit == MetricUnit.PERCENT
    assert result.formula == "100 × net_income / revenue"


@pytest.mark.parametrize("metric, balance, opening, closing, expected", [
    ("return_on_assets", "total_assets", "40", "80", "15"),
    ("return_on_equity", "total_equity", "10", "30", "45"),
    ("return_on_equity", "total_equity", "-10", "30", "90"),
])
def test_returns_use_the_verified_average(metric, balance, opening, closing, expected):
    prior_stock = ReportingPeriod(PeriodKind.INSTANT, end=FY24.end)
    end_stock = ReportingPeriod(PeriodKind.INSTANT, end=FY25.end)
    result = evaluate(metric, candidate("net_income", 1, number="9"), candidate(balance, 2, prior_stock, number=opening),
                      candidate(balance, 3, end_stock, number=closing))
    assert result.value == Decimal(expected)
    assert tuple(item.citation.financial_record_id for item in result.operands) == (1, 2, 3)


@pytest.mark.parametrize("metric, account, current, prior, expected", [
    ("revenue_growth", "revenue", "125", "100", "25"),
    ("net_income_growth", "net_income", "-25", "100", "-125"),
    ("eps_growth", "basic_eps", "1.25", "2.00", "-37.5"),
    ("net_income_growth", "net_income", "0", "100", "-100"),
    ("net_income_growth", "net_income", "25", "-100", None),
    ("eps_growth", "basic_eps", "25", "0", None),
])
def test_growth_domain_and_signed_current_value(metric, account, current, prior, expected):
    result = evaluate(metric, candidate(account, 2, number=current), candidate(account, 1, FY24, number=prior),
                      prior_period=FY24)
    if expected is None:
        assert result.status == CalculationStatus.UNDEFINED and result.value is None
        assert result.issues[-1].code == "arithmetic_domain"
    else:
        assert result.status == CalculationStatus.CALCULATED_DRAFT
        assert result.value == Decimal(expected)


def test_missing_prior_and_incompatible_intervals_preserve_failure():
    current = candidate("revenue", 2, number="125")
    assert evaluate("revenue_growth", current).status == CalculationStatus.UNRESOLVED_PERIOD
    assert evaluate("revenue_growth", current, prior_period=FY24).status == CalculationStatus.MISSING_INPUT
    partial = replace(FY24, start=date(2023, 7, 1))
    assert evaluate("revenue_growth", current, candidate("revenue", 1, partial), prior_period=partial).status == (
        CalculationStatus.INCOMPATIBLE_DIMENSIONS
    )


def fiscal_span(years=2, *, prior_record_id=1):
    return FiscalYearSpan(years, prior_record_id, 2, (
        ValidationEvidence(ValidationTarget("a" * 64), "fiscal_period", "explicit_source", "annual-fiscal-evidence",
                           "Synthetic annual April to March endpoints and documented elapsed fiscal years.", 1),
    ))


@pytest.mark.parametrize("ending, expected", [("144", "20"), ("200", "41.42135623730950488016887242096981")])
def test_cagr_uses_decimal_power_and_preserves_exact_span(ending, expected):
    beginning = ReportingPeriod(PeriodKind.INTERVAL, date(2022, 4, 1), date(2023, 3, 31))
    span = fiscal_span()
    result = evaluate("cagr", candidate("revenue", 2, number=ending), candidate("revenue", 1, beginning, number="100"),
                      prior_period=beginning, fiscal_year_span=span)
    assert result.status == CalculationStatus.CALCULATED_DRAFT
    assert result.value == Decimal(expected)
    assert result.fiscal_year_span == span
    assert result.to_dict()["fiscal_year_span"]["years"] == 2


@pytest.mark.parametrize("years, current, prior, status", [
    (0, "144", "100", CalculationStatus.UNDEFINED),
    (-2, "144", "100", CalculationStatus.UNDEFINED),
    (3, "144", "100", CalculationStatus.UNDEFINED),
    (2, "0", "100", CalculationStatus.UNDEFINED),
    (2, "144", "-100", CalculationStatus.UNDEFINED),
    (2, "-144", "100", CalculationStatus.UNDEFINED),
    (None, "144", "100", CalculationStatus.MISSING_INPUT),
])
def test_cagr_duration_and_endpoint_domains(years, current, prior, status):
    beginning = ReportingPeriod(PeriodKind.INTERVAL, date(2022, 4, 1), date(2023, 3, 31))
    result = evaluate("cagr", candidate("revenue", 2, number=current), candidate("revenue", 1, beginning, number=prior),
                      prior_period=beginning, fiscal_year_span=fiscal_span(years) if years is not None else None)
    assert result.status == status and result.value is None


def test_cagr_refuses_partial_or_unpinned_evidence():
    beginning = ReportingPeriod(PeriodKind.INTERVAL, date(2022, 7, 1), date(2023, 3, 31))
    end, start = candidate("revenue", 2), candidate("revenue", 1, beginning)
    assert evaluate("cagr", end, start, prior_period=beginning, fiscal_year_span=fiscal_span()).status == (
        CalculationStatus.INCOMPATIBLE_DIMENSIONS
    )
    annual = replace(beginning, start=date(2022, 4, 1))
    result = evaluate("cagr", end, candidate("revenue", 1, annual), prior_period=annual,
                      fiscal_year_span=fiscal_span(prior_record_id=9))
    assert result.status == CalculationStatus.MISSING_INPUT


def test_division_precision_rounding_and_decimal_domain():
    with localcontext() as caller:
        caller.prec = 3
        ratio = divide(Decimal(1), Decimal(3))
        assert ratio == Decimal("0.3333333333333333333333333333333333")
        result = evaluate("net_profit_margin", candidate("net_income", 1, number="123456789012345678901234567890.1234"),
                          candidate("revenue", 2, number="100"))
        assert result.value == Decimal("123456789012345678901234567890.1234")
        assert round_for_display(result.value, 2) == Decimal("123456789012345678901234567890.12")
        assert round_for_display(Decimal("1.005"), 2) == Decimal("1.00")
        assert round_for_display(Decimal("1.015"), 2) == Decimal("1.02")
        assert caller.prec == 3
    for invalid in (Decimal("0"), Decimal("-1"), Decimal("NaN")):
        with pytest.raises(UndefinedCalculation):
            divide(Decimal(1), invalid)


def test_zero_revenue_negative_average_and_unsupported_metrics():
    assert evaluate("net_profit_margin", candidate("net_income", 1), candidate("revenue", 2, number="0")).status == (
        CalculationStatus.UNDEFINED
    )
    opening, closing = (ReportingPeriod(PeriodKind.INSTANT, end=period.end) for period in (FY24, FY25))
    result = evaluate("return_on_equity", candidate("net_income", 1),
                      candidate("total_equity", 2, opening, number="-20"),
                      candidate("total_equity", 3, closing, number="10"))
    assert result.status == CalculationStatus.UNDEFINED
    for metric in ("gross_profit_margin", "operating_profit_margin", "ebitda_margin", "return_on_invested_capital",
                   "operating_profit_growth"):
        blocked = evaluate(metric)
        assert blocked.status == CalculationStatus.MISSING_INPUT and blocked.issues[0].code == "unsupported_taxonomy"


def test_calculation_rechecks_assignments_and_existing_use_restrictions():
    req = request("net_profit_margin")
    net = candidate("net_income", 1, readiness_blockers=("review.company_binding:unverified",))
    revenue = candidate("revenue", 2)
    resolved = resolve_operands(req, (net, revenue))[0]
    result = calculate_profitability_growth(req, resolved)
    payload = result.to_dict()
    assert payload["status"] == "calculated_draft" and payload["operands"][0]["citation"]["financial_record_id"] == 1
    assert payload["operands"][0]["producer"]["result_no"] == 1
    assert payload["operands"][0]["readiness_blockers"] == ["review.company_binding:unverified"]
    restricted = replace(net, blocking_uses=("account_analysis",))
    forged = replace(resolved, operands=(replace(resolved.operands[0], selected=restricted), resolved.operands[1]))
    assert calculate_profitability_growth(req, forged).status == CalculationStatus.RESTRICTED
    swapped = replace(resolved, operands=tuple(reversed(resolved.operands)))
    assert calculate_profitability_growth(req, swapped).status == CalculationStatus.RESTRICTED
    assert calculate_profitability_growth(replace(req, allow_draft=False), resolved).status == CalculationStatus.RESTRICTED
    manual = replace(resolved, issues=(AnalysisIssue("blocked", "Fixture restriction", True),))
    assert calculate_profitability_growth(req, manual).status == CalculationStatus.RESTRICTED


def test_blocked_overlap_retains_alternatives_and_incompatible_dimensions():
    first, other = candidate("revenue", 2), candidate("revenue", 3, document=2)
    result = evaluate("net_profit_margin", candidate("net_income", 1), first, other)
    assert result.status == CalculationStatus.AMBIGUOUS_INPUT and result.value is None
    assert [item.citation.financial_record_id for item in result.alternatives] == [2, 3]
    incompatible = candidate("revenue", 2, unit="USD", currency="USD")
    assert evaluate("net_profit_margin", candidate("net_income", 1), incompatible).status == (
        CalculationStatus.INCOMPATIBLE_DIMENSIONS
    )
