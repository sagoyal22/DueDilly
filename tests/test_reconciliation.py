"""Accounting relationships, source selection and validation propagation."""

from dataclasses import replace
from datetime import date
from decimal import Decimal, localcontext

import pytest

from test_comparative_analysis import END, START, item
from src.financial.validation import assess_observation
from src.financial.validation.currency_units import observation_target
from src.financial.validation.models import ValidationEvidence, ValidationTarget
from src.financial.validation.reconciliation import (
    RULES, ReconciliationRule, ReviewedLayout, index_reconciliations, reconcile, statement_context,
)


def accounts(*pairs):
    return tuple(item(code=code, raw=amount, row=str(i)) for i, (code, amount) in enumerate(pairs))


def rule(name):
    return next(rule for rule in RULES if rule.rule_id == name)


def reviewed(name, items, optional=(), rounding=None):
    context = statement_context(items[0])
    target = ValidationTarget(context.document_id, context.statement_set_key, context.statement_id)
    evidence = ValidationEvidence(target, "accounting_consistency", "explicit_source", "reviewed", "Source equation rows", 10)
    rounding = replace(evidence, excerpt=rounding) if rounding else None
    return ReviewedLayout(context, name, (evidence,), optional, rounding)


def run(name, items, layout=None):
    results = reconcile(items, rules=(rule(name),), layouts=(layout,) if layout else ())
    result, = results
    return result


@pytest.mark.parametrize(("reported", "outcome", "residual"), [
    ("100.00", "exact", "0.00"), ("101.00", "discrepancy", "1.00"), ("0.00", "discrepancy", "100.00"),
])
def test_balance_sheet_equation_and_validation(reported, outcome, residual):
    items = accounts(("total_assets", "0.00" if reported == "0.00" else "100.00"),
                     ("total_equity_and_liabilities", "100.00" if reported == "0.00" else reported))
    result = run("bs.equation", items)
    assert result.outcome == outcome and result.residual == Decimal(residual)
    assert result.period_end == END
    assert result.relative_residual is None if reported == "0.00" else result.relative_residual is not None
    index = index_reconciliations(items, (result,))
    for entry in items:
        assessment = assess_observation(entry.observation, reconciliation=index[observation_target(entry.observation)])
        accounting = assessment.checks[-1]
        assert accounting.outcome == ("passed" if outcome == "exact" else "failed")
        assert assessment.blockers_for("calculation_approval")
    assert result.inputs[0].bbox and result.inputs[0].evidence
    assert items[0].observation.value.normalized_amount is None


def test_income_tax_supports_adjustments_and_preserves_source_signs():
    items = accounts(("profit_before_tax", "100.00"), ("net_income", "80.00"), ("current_tax", "17.00"),
                     ("deferred_tax_expense", "5.00"), ("prior_year_tax", "-2.00"))
    assert run("pl.after_tax", items).outcome == "missing"
    allowed = reviewed("pl.after_tax", items, (("prior_year_tax", -1),))
    result = run("pl.after_tax", items, allowed)
    assert result.outcome == "exact" and result.expected == Decimal("80.00")
    assert run("pl.after_tax", items[:-1], allowed).outcome == "missing"
    unspecified = reviewed("pl.after_tax", items)
    assert run("pl.after_tax", items, unspecified).outcome == "incompatible"
    without_prior = accounts(("profit_before_tax", "100"), ("net_income", "78"), ("current_tax", "17"),
                             ("deferred_tax_expense", "5"))
    assert run("pl.after_tax", without_prior, reviewed("pl.after_tax", without_prior)).outcome == "exact"
    assert run("pl.income", accounts(("revenue", "95"), ("other_income", "5"), ("total_income", "100"))).outcome == "exact"


def test_cash_stock_flow_periods_and_unresolved_openings():
    flows = accounts(("cf_net_cash_change", "-10"), ("cf_closing_cash", "20"))
    opening = item(code="cf_opening_cash", raw="30", row="opening", end=START)
    items = (*flows, opening)
    layout = reviewed("cf.rollforward", items)
    exact = run("cf.rollforward", items, layout)
    assert exact.outcome == "exact" and exact.period_start == START
    incomplete = replace(opening, fiscal=replace(opening.fiscal, status="unresolved"))
    assert run("cf.rollforward", (*flows, incomplete), layout).outcome == "unresolved_period"
    wrong_date = item(code="cf_opening_cash", raw="30", row="opening", end=date(2023, 3, 31))
    assert run("cf.rollforward", (*flows, wrong_date), layout).outcome == "incompatible"


def test_custom_cash_adjustment_requires_reviewed_optional_term():
    equation = ReconciliationRule("cf.custom", "cash_flow", "cf_operating_cash",
                                  (("cf_cash_generated_from_operations", 1),), True, ("cf_income_taxes_paid",))
    items = accounts(("cf_operating_cash", "90"), ("cf_cash_generated_from_operations", "100"),
                     ("cf_income_taxes_paid", "-10"))
    layout = reviewed("cf.custom", items, (("cf_income_taxes_paid", 1),))
    result, = reconcile(items, rules=(equation,), layouts=(layout,))
    assert result.outcome == "exact"


def test_supporting_and_primary_are_not_silently_substituted():
    primary, supporting, bank, cash = accounts(("cf_closing_cash", "20"), ("cf_cash_breakdown_closing", "20"),
                                              ("cf_bank_balance_component", "20"), ("cf_cash_on_hand_component", "0"))
    items = primary, supporting, bank, cash
    layout = reviewed("cf.supporting_components", items, (("cf_bank_balance_component", 1),))
    assert run("cf.supporting_components", items, layout).outcome == "exact"
    assert run("cf.supporting_closing", items).outcome == "exact"
    assert run("cf.supporting_components", (primary, bank, cash), layout).outcome == "missing"
    repeated = item(code="cf_closing_cash", raw="20", row="another")
    assert run("cf.supporting_closing", (*items, repeated)).outcome == "ambiguous"


def test_duplicate_and_cross_report_inputs():
    assets, result = accounts(("total_assets", "100"), ("total_equity_and_liabilities", "100"))
    duplicate = item(code="total_assets", raw="110", row="second")
    assert run("bs.equation", (assets, result, duplicate)).outcome == "ambiguous"
    other_report = item("other", code="total_equity_and_liabilities", raw="100")
    assert [r.outcome for r in reconcile((assets, other_report), rules=(rule("bs.equation"),))] == ["missing", "missing"]
    with pytest.raises(ValueError, match="underlying"):
        ReconciliationRule("invalid", "balance_sheet", "total_equity_and_liabilities",
                           (("total_assets", 1), ("property_plant_equipment", 1)))


@pytest.mark.parametrize("deviation", [
    {"scope": "consolidated"}, {"cin": "L12345XX1999PLC000099"},
    {"denomination": "USD base units"}, {"end": date(2023, 3, 31)},
    {"dimensions": (("segment", "isolated"),)},
])
def test_incompatible_issuer_scope_currency_period_or_disclosure(deviation):
    assets = item(code="total_assets", raw="100")
    result = item(code="total_equity_and_liabilities", raw="100", row="other", **deviation)
    assert run("bs.equation", (assets, result)).outcome == "incompatible"


@pytest.mark.parametrize(("difference", "rounding", "outcome", "bound"), [
    ("0.01", "Rounded to the nearest displayed increment", "within_tolerance", Decimal("0.010")),
    ("0.02", "Rounded to the nearest displayed increment", "discrepancy", Decimal("0.010")),
    ("0.01", "All amounts are displayed in INR", "discrepancy", None),
    ("0.01", None, "discrepancy", None),
])
def test_rounding_bound_requires_applicable_nearest_convention(difference, rounding, outcome, bound):
    items = accounts(("total_assets", difference), ("total_equity_and_liabilities", "0.00"))
    result = run("bs.equation", items, reviewed("bs.equation", items, rounding=rounding))
    assert result.outcome == outcome and result.tolerance == bound


def test_large_decimal_and_deterministic_order():
    huge = "123456789012345678901234567890123456789.00"
    items = accounts(("total_assets", huge), ("total_equity_and_liabilities", huge))
    with localcontext() as context:
        context.prec = 2
        result = run("bs.equation", items)
        assert result.outcome == "exact" and result.reported == Decimal(huge)
    assert result == run("bs.equation", tuple(reversed(items)))


def test_not_applicable_and_prior_policies_unchanged():
    observation, = accounts(("property_plant_equipment", "100.00"))
    items = (observation,)
    result = run("bs.equation", items)
    assert result.outcome == "not_applicable"
    target = observation_target(observation.observation)
    previous = assess_observation(observation.observation)
    updated = assess_observation(observation.observation, reconciliation=index_reconciliations(items, (result,))[target])
    assert previous.checks[:-1] == updated.checks[:-1]
    assert updated.checks[-1].outcome == "not_applicable"
    with pytest.raises(ValueError, match="Cannot approve"):
        replace(observation.observation, review_status="approved")
