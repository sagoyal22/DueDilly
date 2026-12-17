"""Regression coverage for candidate identity, provenance and analytical differences."""

from dataclasses import replace
from datetime import date
from decimal import Decimal

import pytest

from src.financial.models import FinancialObservation, FinancialSource, FinancialValue, ReportingPeriod
from src.financial.taxonomy import ACCOUNTS_BY_CODE, PeriodKind, PeriodSemantics
from src.financial.validation.comparative_analysis import (
    ComparativeInput, RevisionEvidence, analyze_comparatives, assess_comparability, compare_observations,
)
from src.financial.validation.currency_units import UnitDeclaration, observation_target, resolve_currency_units
from src.financial.validation.entity_scope import EntityScopeEvidence, resolve_entity_scope
from src.financial.validation.fiscal_periods import FiscalPeriodDecision
from src.financial.validation.models import ValidationEvidence, ValidationTarget
from src.financial.validation.normalizer import normalize_financial_value
from src.ingestion.statement_detector import FinancialStatementSet
from src.ingestion.table_extractor import FinancialCell, SourceText, ValueEligibility

START, END = date(2023, 4, 1), date(2024, 3, 31)
LATER = date(2025, 3, 31)
BOX = (1, 2, 3, 4)


def item(doc="a", *, code="revenue", raw="100.00", denomination="INR base units", scope="standalone",
         cin="L12345XX1999PLC123456", designation="current", start=START, end=END, source_end=END,
         row="r1", dimensions=()):
    account = ACCOUNTS_BY_CODE[code]
    semantics = account.period_semantics
    label = account.name if account.metric_kind == "monetary" else f"{account.name} in INR per share"
    scale = len(raw.partition(".")[2])
    cell = FinancialCell("v1", raw, BOX, "reported" if Decimal(raw) else "zero", ValueEligibility(True, (), ()))
    source = FinancialSource(doc, "s1", "stmt", "table", row, 10, cell, evidence=(SourceText(label, BOX),))
    period = ReportingPeriod(semantics.kind, start if semantics is PeriodSemantics.INTERVAL else None, end,
                             column_context=designation, instant_role=semantics if semantics.kind is PeriodKind.INSTANT else None)
    observation = FinancialObservation(
        source, account.statement_type, original_account_label=label, mapping_status="mapped",
        canonical_account_code=code, value=FinancialValue(Decimal(raw), scale, account.metric_kind), period=period,
    )
    target = observation_target(observation)
    area = ValidationTarget(doc, "s1")
    scope_source = ValidationEvidence(area, "scope", "explicit_source", "auditor", scope, 8)
    issuer_source = ValidationEvidence(ValidationTarget(doc), "entity", "explicit_source", "register", "Example Limited", 3)
    entity = resolve_entity_scope(doc, FinancialStatementSet("Example Limited", None, "unknown", (), (), (), "s1"), (
        EntityScopeEvidence(issuer_source, "Example Limited", cin),
        EntityScopeEvidence(scope_source, "Example Limited", scope=scope),
    ), (observation,))
    fiscal = FiscalPeriodDecision(target, period, period, "verified", "source", (scope_source,))
    currency = resolve_currency_units(observation, (UnitDeclaration(ValidationEvidence(
        area, "unit", "explicit_source", "published_legend", denomination, 10, BOX,
    ), "statement_set"),))
    normalized = normalize_financial_value(observation, currency)
    assert normalized.status == "normalized"
    return ComparativeInput(observation, entity, fiscal, normalized, source_end, dimensions)


def compare(left, right, **kwargs):
    return compare_observations(assess_comparability(left), assess_comparability(right), **kwargs)


def test_same_period_cross_report_agreement_and_determinism():
    older = item(raw="1.00", denomination="INR thousands")
    newer = item("b", raw="1000.000", designation="comparative", source_end=LATER)
    result = analyze_comparatives((older, newer))
    assert result == analyze_comparatives((newer, older))
    group, = result.groups
    comparison, = group.comparisons
    assert comparison.relationship == "cross_report_agreement" and comparison.absolute_difference == 0
    assert (comparison.left.raw, comparison.right.raw) == ("1.00", "1000.000")
    assert (comparison.left.factor, comparison.right.factor) == (Decimal(1000), Decimal(1))
    assert comparison.left.bbox == BOX and comparison.right.page == 10
    assert older.observation.value.normalized_amount is None
    with pytest.raises(ValueError, match="Cannot approve"):
        replace(older.observation, review_status="approved")


@pytest.mark.parametrize("deviation", [
    {"code": "net_income"}, {"end": date(2023, 3, 31), "start": date(2022, 4, 1)},
    {"scope": "consolidated"}, {"cin": "L12345XX1999PLC000099"}, {"denomination": "USD base units"},
    {"code": "property_plant_equipment"}, {"code": "basic_eps"}, {"dimensions": (("segment", "Example"),)},
])
def test_matching_amounts_do_not_override_incompatible_dimensions(deviation):
    left, right = item(), item("b", **deviation)
    result = analyze_comparatives((left, right))
    assert len(result.groups) == 2 and all(not group.comparisons for group in result.groups)
    pair = compare(left, right)
    assert pair.relationship == "incompatible_reporting_context" and not pair.comparable
    assert pair.absolute_difference is None


def test_opening_and_closing_are_distinct_and_incomplete_periods_withheld():
    opening = item(code="cf_opening_cash")
    closing = item("b", code="cf_closing_cash")
    assert compare(opening, closing).relationship == "incompatible_reporting_context"
    for status in ("partial", "conflicting", "unresolved"):
        withheld = replace(opening, fiscal=replace(opening.fiscal, status=status))
        result = analyze_comparatives((withheld, closing))
        assert result.withheld[0].reasons == ("period_incomplete_or_unverified",)
    bad = replace(opening, fiscal=replace(opening.fiscal, period=replace(opening.fiscal.period,
                                                                      instant_role=PeriodSemantics.CLOSING)))
    assert assess_comparability(bad).reasons == ("period_semantics_conflict",)


def test_source_reference_supporting_agreement_and_more_than_two_members():
    primary = item(code="cf_closing_cash")
    supporting = item(code="cf_cash_breakdown_closing", row="r2")
    later = item("b", code="cf_closing_cash", designation="comparative", source_end=LATER)
    result = analyze_comparatives((primary, supporting, later, primary))
    assert result.repeated_references == ((observation_target(primary.observation), 2),)
    group, = result.groups
    assert len(group.members) == len(group.comparisons) == 3
    assert sorted(pair.relationship for pair in group.comparisons) == [
        "cross_report_agreement", "cross_report_agreement", "primary_supporting_agreement",
    ]
    assert compare(primary, primary).relationship == "repeated_source_reference"
    assert compare(primary, replace(primary, source_reporting_end=LATER)).relationship == "repeated_source_reference"


def test_ambiguous_same_document_granularity_is_withheld():
    original, duplicate = item(), item(row="r2")
    one, = analyze_comparatives((original, duplicate)).groups
    assert one.comparisons[0].relationship == "ambiguous_economic_equivalence"
    same_target = analyze_comparatives((original, replace(original, source_reporting_end=LATER)))
    assert not same_target.groups and same_target.withheld


def test_negative_values_zero_denominator_and_possible_display_rounding():
    left = item(raw="-10.0")
    right = item("b", raw="-10.04", designation="comparative", source_end=LATER)
    result = compare(left, right)
    assert result.absolute_difference == Decimal("0.04") and result.relative_difference == Decimal("0.004")
    assert result.possible_display_rounding and result.relationship == "cross_report_discrepancy"
    zero = compare(item(raw="0.00"), right)
    assert zero.relative_difference is None and zero.absolute_difference == Decimal("10.04")
    assert not zero.possible_display_rounding


def test_explicit_revision_vs_reciprocal_reclassification_hypothesis():
    old_fx = item(code="cf_foreign_exchange_adjustment", raw="-12.00")
    new_fx = item("b", code="cf_foreign_exchange_adjustment", raw="-6.00", designation="comparative", source_end=LATER)
    old_grant = item(code="cf_government_grant_amortisation", raw="-6.00", row="r2")
    new_grant = item("b", code="cf_government_grant_amortisation", raw="-12.00", row="r2",
                     designation="comparative", source_end=LATER)
    result = analyze_comparatives((old_fx, new_fx, old_grant, new_grant))
    candidate, = result.reclassifications
    assert len(candidate.targets) == 4
    assert all(p.relationship == "cross_report_discrepancy" for g in result.groups for p in g.comparisons)
    older, newer = map(observation_target, (old_fx.observation, new_fx.observation))
    citation = ValidationEvidence(ValidationTarget("b", "s1"), "scope", "explicit_source", "note",
                                  "Prior-year exchange gain comparative restated.", 71)
    actual = RevisionEvidence(older, newer, "restatement", citation)
    confirmed = compare(old_fx, new_fx, revisions=(actual,))
    assert confirmed.relationship == "source_confirmed_restatement" and confirmed.evidence == (citation,)
    wrong = replace(actual, source=replace(citation, target=ValidationTarget("unrelated", "s1")))
    assert compare(old_fx, new_fx, revisions=(wrong,)).relationship == "cross_report_discrepancy"


def test_related_balance_sheet_maturity_buckets_show_offsetting_changes():
    old_current = item(code="other_current_liabilities", raw="100.00")
    new_current = item("b", code="other_current_liabilities", raw="110.00",
                       designation="comparative", source_end=LATER)
    old_long = item(code="other_noncurrent_liabilities", raw="150.00", row="r2")
    new_long = item("b", code="other_noncurrent_liabilities", raw="140.00", row="r2",
                    designation="comparative", source_end=LATER)
    result = analyze_comparatives((old_current, new_current, old_long, new_long))
    candidate, = result.reclassifications
    assert candidate.method == "offsetting_maturity_buckets"
    assert all(pair.relationship == "cross_report_discrepancy"
               for group in result.groups for pair in group.comparisons)
    assert not analyze_comparatives((old_current, new_current, old_long, replace(new_long, dimensions=(
        ("segment", "isolated"),
    )))).reclassifications
