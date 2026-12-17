"""Synthetic efficiency calculations and blocked dependency checks."""

from dataclasses import replace
from datetime import date, timedelta
from decimal import Decimal

import pytest

from src.financial.analysis.calculations import calculate_efficiency_working_capital
from src.financial.analysis.contracts import CalculationStatus, CreditFlowEvidence
from src.financial.analysis.operand_resolution import resolve_operands
from src.financial.models import ReportingPeriod
from src.financial.taxonomy import PeriodKind
from src.financial.validation.models import ValidationEvidence, ValidationTarget
from test_operand_resolution import FY24, FY25, candidate, request


def calculate(metric, records, period=FY25, flows=(), dependencies=()):
    req = request(metric, period, record_ids=tuple(item.citation.financial_record_id for item in records),
                  credit_flows=flows)
    result = resolve_operands(req, tuple(records), dependencies=dependencies)[0]
    return calculate_efficiency_working_capital(req, result)


def balances(account, period, opening="350", closing="450", id_start=2):
    return (candidate(account, id_start, ReportingPeriod(PeriodKind.INSTANT, end=period.start - timedelta(days=1)),
                      number=opening),
            candidate(account, id_start + 1, ReportingPeriod(PeriodKind.INSTANT, end=period.end), number=closing))


def credit(name, close, period, amount):
    return CreditFlowEvidence(name, close.citation.financial_record_id, Decimal(amount),
                              replace(close.dimensions, period=period), (
        ValidationEvidence(ValidationTarget(close.citation.sha256), "credit_flow", "explicit_source",
                           "credit sales and purchases disclosure", "Synthetic separately disclosed net credit flow.",
                           11, claim=name),
    ))


@pytest.mark.parametrize("assets,expected", [("200", "100"), ("50", "-50")])
def test_net_working_capital_allows_negative(assets, expected):
    instant = ReportingPeriod(PeriodKind.INSTANT, end=FY25.end)
    result = calculate("net_working_capital", (
        candidate("total_current_assets", 1, instant, number=assets),
        candidate("total_current_liabilities", 2, instant, number="100"),
    ), instant)
    assert result.value == Decimal(expected)


def test_asset_turnover_uses_both_exact_balances():
    opening, closing = balances("total_assets", FY25)
    revenue = candidate("revenue", 1, number="500")
    result = calculate("asset_turnover", (revenue, opening, closing))
    assert result.value == Decimal("1.25")
    assert result.operands == (revenue, opening, closing)
    assert result.operands[1].producer == opening.producer
    assert not calculate("asset_turnover", (revenue, closing)).value
    zero = balances("total_assets", FY25, opening="0", closing="0")
    assert calculate("asset_turnover", (revenue, *zero)).status == CalculationStatus.UNDEFINED
    assert calculate("asset_turnover", (revenue, replace(opening, blocking_uses=("account_analysis",)), closing)).status == (
        CalculationStatus.RESTRICTED
    )


@pytest.mark.parametrize("metric,account,operand,period,amount,expected", [
    ("days_sales_outstanding", "trade_receivables", "net_credit_sales", FY24, "600", "36.6"),
    ("days_payable_outstanding", "trade_payables", "net_credit_purchases",
     ReportingPeriod(PeriodKind.INTERVAL, date(2024, 1, 1), date(2024, 3, 31)), "300", "18.2"),
])
def test_credit_days_use_inclusive_actual_days(metric, account, operand, period, amount, expected):
    opening, closing = balances(account, period, opening="50", closing="70")
    evidence = credit(operand, closing, period, amount)
    result = calculate(metric, (opening, closing), period, (evidence,))
    assert result.status == CalculationStatus.CALCULATED_DRAFT
    assert result.value == Decimal(expected)
    assert result.credit_flows == (evidence,) and result.to_dict()["credit_flows"][0]["amount"] == amount
    assert calculate(metric, (opening, closing), period).status == CalculationStatus.MISSING_INPUT
    for invalid in ("0", "-100"):
        assert calculate(metric, (opening, closing), period, (replace(evidence, amount=Decimal(invalid)),)).status == (
            CalculationStatus.UNDEFINED
        )
    wrong_period = replace(evidence, dimensions=replace(evidence.dimensions, period=FY25))
    assert calculate(metric, (opening, closing), period, (wrong_period,)).status == CalculationStatus.INCOMPATIBLE_DIMENSIONS


def test_cost_of_sales_gap_blocks_inventory_and_cannot_be_circumvented():
    opening, closing = balances("inventory", FY25, opening="50", closing="70")
    materials = candidate("material_costs", 1, number="300")
    blocked = calculate("inventory_turnover", (materials, opening, closing))
    assert blocked.status == CalculationStatus.MISSING_INPUT and blocked.issues[0].code == "unsupported_taxonomy"
    assert calculate("days_inventory_outstanding", (), dependencies=(blocked,)).status == CalculationStatus.MISSING_INPUT
    assets = balances("total_assets", FY25)
    revenue = candidate("revenue", 1, number="500")
    forged = replace(calculate("asset_turnover", (revenue, *assets)), metric_id="inventory_turnover")
    assert calculate("days_inventory_outstanding", (revenue, *assets), dependencies=(forged,)).value is None
    assert calculate("cash_conversion_cycle", ()).status == CalculationStatus.MISSING_INPUT

