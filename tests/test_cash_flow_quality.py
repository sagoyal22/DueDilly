"""Cash flow exact arithmetic and pinned dependency regressions."""

from dataclasses import replace
from decimal import Decimal

import pytest

from src.financial.analysis.calculations import calculate_cash_flow_quality
from src.financial.analysis.contracts import CalculationStatus, GrossCashCapexEvidence
from src.financial.analysis.operand_resolution import resolve_operands
from src.financial.validation.models import ValidationEvidence, ValidationTarget
from test_operand_resolution import FY24, candidate, request


def proof(record_id=4, direction="negative", claim=None):
    return GrossCashCapexEvidence(record_id, direction, (
        ValidationEvidence(ValidationTarget("a" * 64), "capex", "explicit_source", "cash purchases disclosure",
                           "Gross paid purchases, separately disclosed from proceeds and noncash investing.", 1,
                           claim=claim or f"gross_cash_capex_{direction}"),
    ))


def calculate(metric, records, capex=None, dependencies=()):
    req = request(metric, record_ids=tuple(item.citation.financial_record_id for item in records), gross_cash_capex=capex)
    resolved = resolve_operands(req, records, dependencies=dependencies)[0]
    return calculate_cash_flow_quality(req, resolved)


def inputs(operating="120", capex="-50"):
    return (candidate("revenue", 1, number="500"), candidate("net_income", 2, number="80"),
            candidate("cf_operating_cash", 3, number=operating), candidate("cf_capital_expenditure", 4, number=capex))


def test_independent_cash_flow_ground_truth_and_dependency_lineage():
    revenue, net, cash, capex = inputs()
    fcf = calculate("free_cash_flow", (cash, capex), proof())
    assert fcf.value == Decimal("70") and fcf.gross_cash_capex == proof()
    assert calculate("operating_cash_flow_margin", (cash, revenue)).value == Decimal("24")
    assert calculate("operating_cash_flow_to_net_income", (cash, net)).value == Decimal("1.5")
    assert calculate("capital_expenditure_intensity", (capex, revenue), proof()).value == Decimal("10")
    conversion = calculate("free_cash_flow_conversion", (net, cash, capex), dependencies=(fcf,))
    assert conversion.value == Decimal("87.5") and conversion.dependencies == (fcf,)
    assert [item.citation.financial_record_id for item in conversion.operands] == [3, 4, 2]
    assert conversion.to_dict()["dependencies"][0]["operands"][1]["producer"]["result_no"] == 4


@pytest.mark.parametrize("capex,direction,expected", [("-50", "negative", "-70"), ("50", "positive", "-70"),
                                                     ("0.00", "negative", "-20")])
def test_signed_cash_flow_and_evidenced_capex_direction(capex, direction, expected):
    _, _, operating, purchases = inputs(operating="-20", capex=capex)
    result = calculate("free_cash_flow", (operating, purchases), proof(direction=direction))
    assert result.value == Decimal(expected)
    assert result.operands[1].value.normalized_amount.as_tuple() == Decimal(capex).as_tuple()


def test_missing_incomplete_or_overlapping_capex_preserves_evidence():
    _, _, operating, purchases = inputs()
    assert calculate("free_cash_flow", (operating,)).status == CalculationStatus.MISSING_INPUT
    assert calculate("free_cash_flow", (operating, purchases), proof(claim="net_cash")).status == CalculationStatus.MISSING_INPUT
    assert calculate("free_cash_flow", (operating, purchases), proof(direction="positive")).status == CalculationStatus.RESTRICTED
    for account in ("cf_asset_sale_proceeds", "cf_investing_cash", "cf_long_lived_asset_movement",
                    "cf_depreciation_amortization"):
        substitute = candidate(account, 4, number="-50")
        assert calculate("free_cash_flow", (operating, substitute), proof()).status == CalculationStatus.MISSING_INPUT
    overlap = candidate("cf_capital_expenditure", 5, number="-50")
    ambiguous = calculate("free_cash_flow", (operating, purchases, overlap))
    assert ambiguous.status == CalculationStatus.AMBIGUOUS_INPUT
    selected = calculate("free_cash_flow", (operating, purchases, overlap), proof())
    assert selected.value == Decimal("70") and [item.citation.financial_record_id for item in selected.alternatives] == [5]


@pytest.mark.parametrize("amount", ["0", "-1"])
def test_cash_flow_ratios_require_positive_denominators(amount):
    _, _, cash, capex = inputs()
    fcf = calculate("free_cash_flow", (cash, capex), proof())
    assert calculate("operating_cash_flow_margin", (cash, candidate("revenue", 1, number=amount))).status == CalculationStatus.UNDEFINED
    assert calculate("operating_cash_flow_to_net_income", (cash, candidate("net_income", 2, number=amount))).status == CalculationStatus.UNDEFINED
    assert calculate("free_cash_flow_conversion", (cash, capex, candidate("net_income", 2, number=amount)),
                     dependencies=(fcf,)).status == CalculationStatus.UNDEFINED


def test_dependency_cannot_bypass_arithmetic_lineage_or_restrictions():
    _, net, cash, capex = inputs()
    dependency = calculate("free_cash_flow", (cash, capex), proof())
    assert calculate("free_cash_flow_conversion", (net, cash, capex)).status == CalculationStatus.MISSING_INPUT
    forged = replace(dependency, value=Decimal("700"))
    assert calculate("free_cash_flow_conversion", (net, cash, capex), dependencies=(forged,)).status == CalculationStatus.RESTRICTED
    wrong_period = replace(dependency, dimensions=replace(dependency.dimensions, period=FY24))
    assert calculate("free_cash_flow_conversion", (net, cash, capex), dependencies=(wrong_period,)).status == (
        CalculationStatus.INCOMPATIBLE_DIMENSIONS
    )
    blocked_cash = replace(cash, blocking_uses=("account_analysis",))
    blocked = calculate("free_cash_flow", (blocked_cash, capex), proof())
    assert calculate("free_cash_flow_conversion", (net, blocked_cash, capex), dependencies=(blocked,)).status == (
        CalculationStatus.RESTRICTED
    )
    assert calculate("free_cash_flow", (candidate("cf_operating_cash", 3, FY24), capex), proof()).status == (
        CalculationStatus.INCOMPATIBLE_DIMENSIONS
    )
