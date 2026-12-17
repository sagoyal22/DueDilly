from dataclasses import replace
from decimal import Decimal

import pytest

from src.financial.analysis.calculations import calculate_liquidity_leverage
from src.financial.analysis.contracts import BalanceComposition, CalculationStatus
from src.financial.analysis.operand_resolution import resolve_operands
from src.financial.models import ReportingPeriod
from src.financial.taxonomy import PeriodKind
from src.financial.validation.models import ValidationEvidence, ValidationTarget
from test_operand_resolution import FY24, FY25, candidate, request


AS_OF = ReportingPeriod(PeriodKind.INSTANT, end=FY25.end)
DEBT_PROOF = ("current_borrowings_covered", "noncurrent_borrowings_covered",
              "current_leases_covered", "noncurrent_leases_covered", "complete_nonoverlapping_gross_debt")


def stock(code, record_id, amount, **kwargs):
    return candidate(code, record_id, AS_OF, number=amount, **kwargs)


def composition(operand, ids, claims=None):
    return BalanceComposition(operand, ids, tuple(
        ValidationEvidence(ValidationTarget("a" * 64), "composition", "explicit_source", "fixture_note",
                           "Synthetic disclosure of component coverage at the selected date.", 1, claim=claim)
        for claim in (claims or (operand,))
    ))


def evaluate(metric, records, compositions=()):
    req = request(metric, AS_OF, record_ids=tuple(item.citation.financial_record_id for item in records),
                  balance_compositions=compositions)
    return calculate_liquidity_leverage(req, resolve_operands(req, tuple(records))[0])


@pytest.mark.parametrize("metric, account, amount, expected", [
    ("current_ratio", "total_current_assets", "200", "2"),
    ("cash_ratio", "cash_and_cash_equivalents", "50", "0.5"),
])
def test_reported_liquidity_ratios(metric, account, amount, expected):
    numerator = stock(account, 1, amount)
    result = evaluate(metric, (numerator, stock("total_current_liabilities", 2, "100")))
    assert result.status == CalculationStatus.CALCULATED_DRAFT
    assert result.value == Decimal(expected)
    assert result.operands[0].citation == numerator.citation
    assert result.operands[0].producer == numerator.producer


def test_quick_ratio_requires_each_eligible_component():
    records = (stock("cash_and_cash_equivalents", 1, "50"), stock("trade_receivables", 2, "60"),
               stock("other_bank_balances", 3, "10"), stock("total_current_liabilities", 4, "100"))
    proofs = (composition("quick_cash", (1,)), composition("quick_receivables", (2,)),
              composition("liquid_short_term_investments", (3,)))
    assert evaluate("quick_ratio", records, proofs).value == Decimal("1.2")
    assert evaluate("quick_ratio", records, proofs[:2]).status == CalculationStatus.MISSING_INPUT
    restricted = replace(records[0], blocking_uses=("disclosure_analysis",))
    assert evaluate("quick_ratio", (restricted, *records[1:]), proofs).status == CalculationStatus.RESTRICTED


@pytest.mark.parametrize("debt, cash, expected", [("150", "50", "100"), ("50", "150", "-100")])
def test_net_debt_and_net_cash(debt, cash, expected):
    records = (stock("current_borrowings", 1, debt), stock("cash_and_cash_equivalents", 2, cash))
    proofs = (composition("gross_debt", (1,), DEBT_PROOF), composition("unrestricted_cash", (2,)))
    result = evaluate("net_debt", records, proofs)
    assert result.value == Decimal(expected) and result.balance_compositions == proofs
    assert result.operands == records


def test_debt_to_equity_requires_complete_nonoverlapping_interest_bearing_debt():
    parts = (stock("current_borrowings", 1, "50"), stock("noncurrent_borrowings", 2, "80"),
             stock("current_lease_liabilities", 3, "20"))
    equity = stock("total_equity", 4, "300")
    proof = composition("gross_debt", (1, 2, 3), DEBT_PROOF)
    assert evaluate("debt_to_equity", (*parts, equity), (proof,)).value == Decimal("0.5")
    incomplete = composition("gross_debt", (1, 2, 3), DEBT_PROOF[:-1])
    assert evaluate("debt_to_equity", (*parts, equity), (incomplete,)).status == CalculationStatus.MISSING_INPUT
    overlapping = stock("current_borrowings", 2, "80")
    assert evaluate("debt_to_equity", (parts[0], overlapping, parts[2], equity), (proof,)).status == (
        CalculationStatus.AMBIGUOUS_INPUT
    )
    liabilities = stock("total_liabilities", 2, "80")
    assert evaluate("debt_to_equity", (parts[0], liabilities, parts[2], equity), (proof,)).value is None
    negative_equity = stock("total_equity", 4, "-300")
    assert evaluate("debt_to_equity", (*parts, negative_equity), (proof,)).status == CalculationStatus.UNDEFINED


def test_liquidity_domain_and_restrictions():
    assets = stock("total_current_assets", 1, "200")
    liabilities = stock("total_current_liabilities", 2, "100")
    assert evaluate("current_ratio", (assets, stock("total_current_liabilities", 2, "0"))).status == (
        CalculationStatus.UNDEFINED
    )
    for incompatible in (
        candidate("total_current_liabilities", 2, replace(AS_OF, end=FY24.end)),
        stock("total_current_liabilities", 2, "100", scope="consolidated"),
        stock("total_current_liabilities", 2, "100", currency="USD", unit="USD"),
    ):
        assert evaluate("current_ratio", (assets, incompatible)).status == CalculationStatus.INCOMPATIBLE_DIMENSIONS
    resolved_request = request("current_ratio", AS_OF)
    resolved = resolve_operands(resolved_request, (assets, liabilities))[0]
    restricted = replace(assets, blocking_uses=("account_analysis",), readiness_blockers=("account.context:unresolved",))
    modified = replace(resolved, operands=(replace(resolved.operands[0], selected=restricted), resolved.operands[1]))
    assert calculate_liquidity_leverage(resolved_request, modified).status == CalculationStatus.RESTRICTED
    assert calculate_liquidity_leverage(replace(resolved_request, allow_draft=False), resolved).status == (
        CalculationStatus.RESTRICTED
    )


def test_unsupported_leverage_metrics_have_no_inferred_earnings_or_interest():
    for metric in ("debt_to_ebitda", "interest_coverage"):
        result = evaluate(metric, ())
        assert result.status == CalculationStatus.MISSING_INPUT
        assert result.issues[0].code == "unsupported_taxonomy"
