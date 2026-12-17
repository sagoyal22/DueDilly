"""Normalization checks use verified dimensions and preserve the exact source number."""

import json
from dataclasses import asdict, replace
from decimal import Decimal, localcontext
from fractions import Fraction

import pytest

from src.financial.models import FinancialObservation, FinancialSource, FinancialValue
from src.financial.taxonomy import MetricKind
from src.financial.validation import assess_observation
from src.financial.validation.currency_units import UnitDeclaration, resolve_currency_units
from src.financial.validation.models import ValidationEvidence, ValidationTarget
from src.financial.validation.normalizer import normalize_financial_value, verify_normalization_trace
from src.financial.value_parser import parse_financial_value
from src.ingestion.table_extractor import FinancialCell, SourceText, ValueEligibility

BOX = (2, 2, 6, 6)


def draft(raw="54,076.03", *, kind=MetricKind.MONETARY, label="Revenue", status="reported", eligible=True):
    decision = parse_financial_value(raw, status, metric_kind=kind)
    source = FinancialSource("sha", "s1", "statement", "block", "row", 4,
                             FinancialCell("v1", raw, BOX, status, ValueEligibility(eligible, (), ())),
                             evidence=(SourceText(label, BOX),))
    return FinancialObservation(
        source, "profit_and_loss", original_account_label=label, review_status="needs_review",
        value=FinancialValue(decision.amount, decision.reported_scale, kind),
    )


def resolve(observation, text="All amounts in INR lakhs"):
    declaration = UnitDeclaration(ValidationEvidence(
        ValidationTarget("sha", "s1"), "currency_units", "explicit_source", "legend", text, 4, BOX,
    ), "statement_set")
    return resolve_currency_units(observation, (declaration,))


def checks(observation, **kwargs):
    return {item.policy.rule_id: item for item in assess_observation(observation, **kwargs).checks}


@pytest.mark.parametrize(("unit", "factor"), [
    ("base currency units", 1), ("thousands", 1000), ("lakhs", 100000),
    ("millions", 1000000), ("crores", 10000000), ("billions", 1000000000),
])
def test_monetary_rescaling_and_source_increment(unit, factor):
    observation = draft()
    resolution = resolve(observation, f"INR {unit}")
    result = normalize_financial_value(observation, resolution)
    assert result.status == "normalized"
    assert result.raw_value == "54,076.03"
    assert result.value.currency_code == result.value.normalized_unit == "INR"
    assert result.value.reported_amount.as_tuple() == Decimal("54076.03").as_tuple()
    assert result.value.reported_scale == 2
    assert result.value.unit_multiplier == result.trace.factor == Decimal(factor)
    assert Fraction(result.value.normalized_amount) == Fraction("54076.03") * factor
    assert Fraction(result.trace.displayed_increment) == Fraction(factor, 100)
    assert result.value.normalized_amount.as_tuple().exponent == -2
    assert result.trace.currency_evidence[0].bbox == BOX
    assert verify_normalization_trace(observation, resolution, result)


@pytest.mark.parametrize(("raw", "status", "expected"), [
    ("1234567890123456789012345678901234567890.12345678901234567890", "reported",
     "123456789012345678901234567890123456789012345.67890123456789000000"),
    ("(2,345.2300)", "reported", "-234523000.0000"),
    ("0.00", "zero", "0.00"),
    ("(0.00)", "zero", "-0.00"),
])
def test_tiny_ambient_context_never_rounds(raw, status, expected):
    observation = draft(raw, status=status)
    resolution = resolve(observation)
    with localcontext() as ambient:
        ambient.prec = 2
        ambient.Emax = 9
        result = normalize_financial_value(observation, resolution)
        assert result.value.normalized_amount.as_tuple() == Decimal(expected).as_tuple()
        assert verify_normalization_trace(observation, resolution, result)


@pytest.mark.parametrize(("kind", "raw", "label", "unit", "expected"), [
    (MetricKind.PER_SHARE, "18.22", "Earnings in INR per share", "INR/share", "18.22"),
    (MetricKind.SHARE_COUNT, "2.50", "Shares outstanding in millions of shares", "shares", "2500000.00"),
    (MetricKind.PERCENTAGE, "12.50%", "Operating margin", "percent", "12.50"),
    (MetricKind.RATIO, "2.30", "Coverage ratio (times)", "times", "2.30"),
])
def test_metric_conventions(kind, raw, label, unit, expected):
    observation = draft(raw, kind=kind, label=label)
    result = normalize_financial_value(observation, resolve(observation))
    assert result.status == "normalized"
    assert result.value.normalized_unit == unit
    assert result.value.normalized_amount.as_tuple() == Decimal(expected).as_tuple()
    assert bool(result.trace.currency_evidence) == (kind == MetricKind.PER_SHARE)
    assert result.trace.factor == (Decimal(1000000) if kind == MetricKind.SHARE_COUNT else Decimal(1))


@pytest.mark.parametrize(("multiplier", "status"), [
    (None, "unresolved"), (Decimal("0"), "invalid"), (Decimal("-1"), "invalid"),
    (Decimal("NaN"), "invalid"), (Decimal("Infinity"), "invalid"), (Decimal("1000"), "conflicting"),
])
def test_missing_invalid_or_inconsistent_multiplier(multiplier, status):
    observation = draft()
    resolution = replace(resolve(observation), multiplier=multiplier)
    assert normalize_financial_value(observation, resolution).status == status


def test_missing_conflicting_and_fabricated_verification():
    observation = draft()
    resolution = resolve(observation)
    assert normalize_financial_value(observation, None).status == "unresolved"
    assert normalize_financial_value(observation, resolve(observation, "lakhs")).status == "unresolved"
    assert normalize_financial_value(observation, resolve(observation, "INR")).status == "unresolved"
    conflict = replace(resolution, convention=replace(resolution.convention, status="conflicting"))
    assert normalize_financial_value(observation, conflict).status == "conflicting"
    unsupported = replace(resolution, convention=replace(resolution.convention, value="discretionary_scaling"))
    assert normalize_financial_value(observation, unsupported).status == "unsupported"
    fabricated = replace(resolution, currency=replace(resolution.currency, value="USD"))
    assert normalize_financial_value(observation, fabricated).status == "conflicting"
    shifted = replace(resolution, target=replace(resolution.target, row_id="another"))
    assert normalize_financial_value(observation, shifted).status == "conflicting"


def test_numeric_and_eligibility_failures():
    ineligible = draft(eligible=False)
    assert normalize_financial_value(ineligible, resolve(ineligible)).status == "not_applicable"
    observation = draft("NaN")
    assert normalize_financial_value(observation, resolve(observation)).status == "invalid"
    with pytest.raises(ValueError, match="finite Decimal"):
        FinancialValue(Decimal("Infinity"))
    erroneous = replace(observation, value=replace(observation.value, reported_amount=Decimal(1), reported_scale=0))
    assert normalize_financial_value(erroneous, resolve(erroneous)).status == "invalid"
    observation = draft()
    misrepresented = replace(observation, value=replace(observation.value, reported_scale=1))
    assert normalize_financial_value(misrepresented, resolve(misrepresented)).status == "invalid"


def test_serialization_immutability_and_unsupported_approval():
    observation = draft()
    snapshot = asdict(observation)
    unit = resolve(observation)
    result = normalize_financial_value(observation, unit)
    assert result == normalize_financial_value(observation, unit)
    payload = json.loads(json.dumps(asdict(result), default=str))
    assert payload["value"]["reported_amount"] == "54076.03"
    assert payload["value"]["normalized_amount"] == "5407603000.00"
    assert payload["trace"]["displayed_increment"] == "1000.00"
    assert payload["target"]["statement_set_key"] == "s1"
    assert payload["target"]["block_id"] == "block"
    before = checks(observation, currency_units=unit)
    after = checks(observation, currency_units=unit, normalization=result)
    assert all(before[key] == after[key] for key in before if not key.startswith("normalization."))
    assert after["normalization.recorded"].outcome == after["normalization.trace"].outcome == "passed"
    assert after["period.boundaries"].outcome == "unresolved"
    assert asdict(observation) == snapshot
    with pytest.raises(ValueError, match="Cannot approve"):
        replace(observation, value=result.value, review_status="approved")
    altered = replace(result, value=replace(result.value, normalized_amount=Decimal("5407603000")))
    assert not verify_normalization_trace(observation, unit, altered)
    assert checks(observation, currency_units=unit, normalization=altered)["normalization.trace"].outcome == "failed"
