from dataclasses import FrozenInstanceError, replace
from datetime import date
from decimal import Decimal

import pytest

from src.financial.models import FinancialObservation, FinancialSource, FinancialValue, ReportingPeriod
from src.financial.taxonomy import MetricKind, PeriodKind, PeriodSemantics
from src.ingestion.table_extractor import FinancialCell, SourceText, ValueEligibility

BOX = (40.0, 50.0, 65.0, 60.0)


@pytest.fixture
def observation():
    source = FinancialSource(
        "document-hash", "set-0001", "statement-key", "block-key", "row-key", 15,
        FinancialCell("value_2", "(1,234.5600)", BOX, "reported", ValueEligibility(True, (), ())),
        note_reference="4.1",
        evidence=(SourceText("Revenue from operations", BOX),),
        unit_evidence=(SourceText("Amounts in EUR", BOX),),
    )
    return FinancialObservation(
        source, "profit_and_loss", "standalone", "Sample Limited", 42,
        "Revenue from operations", "revenue", ("Income",),
        ReportingPeriod(PeriodKind.INTERVAL, date(2024, 1, 1), date(2024, 12, 31),
                        SourceText("Year ended 31 December 2024", BOX), "comparative"),
        FinancialValue(
            reported_amount=Decimal("-1234.5600"), reported_scale=4, metric_kind=MetricKind.MONETARY,
            currency_code="EUR", currency_verified=True, reported_unit="EUR",
            unit_multiplier=Decimal("1"), normalized_amount=Decimal("-1234.5600"),
            normalized_unit="EUR", units_verified=True, normalization_convention_version="review-v1",
        ),
        mapping_status="mapped",
    )


def test_approved_observation_preserves_source_and_precision(observation):
    approved = replace(observation, review_status="approved")
    assert approved.value.reported_amount.as_tuple().exponent == -4
    assert approved.value.reported_scale == 4
    assert approved.source is observation.source
    assert approved.value_origin == "reported"
    assert approved.source.cell.raw_text == "(1,234.5600)"
    assert approved.source.cell.bbox == BOX and approved.source.page_number == 15
    assert approved.source.cell.column_id == "value_2" and approved.source.note_reference == "4.1"
    assert approved.period.column_context == "comparative"
    assert approved.period.header.raw_text == "Year ended 31 December 2024"
    assert approved.source.unit_evidence[0].raw_text == "Amounts in EUR"
    with pytest.raises(FrozenInstanceError):
        approved.review_status = "pending"


def test_unresolved_observation_keeps_raw_dash(observation):
    source = replace(observation.source, statement_set_key=None, cell=FinancialCell(
        "value_1", "-", BOX, "dash", ValueEligibility(False, ("status_dash",), ()),
    ))
    draft = FinancialObservation(source, "cash_flow", unresolved_fields=("account", "period"))
    assert draft.reporting_scope == "unknown" and draft.canonical_account_code is None
    assert draft.value.reported_amount is None and draft.source.cell.raw_text == "-"
    with pytest.raises(ValueError, match="source eligibility"):
        replace(draft, review_status="approved")


@pytest.mark.parametrize(("changes", "error"), [
    ({"reporting_company_id": None}, "company and scope"),
    ({"reporting_scope": "unknown"}, "company and scope"),
    ({"canonical_account_code": "unknown"}, "resolved account"),
    ({"canonical_account_code": "cash_and_cash_equivalents"}, "resolved account"),
    ({"mapping_status": "ambiguous"}, "resolved account"),
    ({"period": ReportingPeriod(PeriodKind.INTERVAL, end=date(2024, 12, 31))}, "reporting period"),
    ({"unresolved_fields": ("currency",)}, "unresolved fields"),
])
def test_approval_requires_resolved_financial_identity(observation, changes, error):
    with pytest.raises(ValueError, match=error):
        replace(observation, **changes, review_status="approved")


@pytest.mark.parametrize(("changes", "error"), [
    ({"currency_verified": False}, "verified currency"),
    ({"units_verified": False}, "verified units"),
    ({"normalization_convention_version": None}, "verified units"),
    ({"normalized_amount": None}, "decimal values"),
    ({"metric_kind": MetricKind.PER_SHARE}, "metric kind"),
])
def test_approval_checks_value_metadata(observation, changes, error):
    with pytest.raises(ValueError, match=error):
        replace(observation, value=replace(observation.value, **changes), review_status="approved")


def test_source_eligibility_cannot_be_overridden_by_observation(observation):
    cell = replace(observation.source.cell, eligibility=ValueEligibility(False, ("unresolved",), ()))
    with pytest.raises(ValueError, match="source eligibility"):
        replace(observation, source=replace(observation.source, cell=cell), review_status="approved")


@pytest.mark.parametrize("bad", [1.2, Decimal("NaN"), Decimal("Infinity"), Decimal("-Infinity")])
def test_amount_must_be_finite_decimal(bad):
    with pytest.raises(ValueError, match="finite Decimal"):
        FinancialValue(reported_amount=bad)


def test_period_and_opening_cash_semantics(observation):
    with pytest.raises(ValueError, match="instant cannot"):
        ReportingPeriod(PeriodKind.INSTANT, start=date(2024, 1, 1))
    with pytest.raises(ValueError, match="start cannot"):
        ReportingPeriod(PeriodKind.INTERVAL, start=date(2025, 1, 1), end=date(2024, 12, 31))
    opening = replace(
        observation, statement_type="cash_flow", original_account_label="Opening cash",
        canonical_account_code="cf_opening_cash",
        period=ReportingPeriod(PeriodKind.INSTANT, end=date(2024, 1, 1),
                               instant_role=PeriodSemantics.OPENING),
    )
    assert replace(opening, review_status="approved").period.end == date(2024, 1, 1)
    with pytest.raises(ValueError, match="reporting period"):
        replace(opening, period=replace(opening.period, instant_role=PeriodSemantics.CLOSING),
                review_status="approved")


def test_per_share_and_nonmonetary_units_stay_separate(observation):
    eps = replace(observation, canonical_account_code="basic_eps", original_account_label="Basic EPS",
                  value=replace(observation.value, metric_kind=MetricKind.PER_SHARE,
                                reported_unit="EUR/share", normalized_unit="EUR/share"))
    assert replace(eps, review_status="approved").value.normalized_unit == "EUR/share"
    for kind in (MetricKind.SHARE_COUNT, MetricKind.PERCENTAGE, MetricKind.RATIO):
        draft = FinancialValue(reported_amount=Decimal("10.00"), metric_kind=kind)
        assert draft.currency_code is None and draft.unit_multiplier is None
    with pytest.raises(ValueError, match="primary financial statement"):
        replace(observation, statement_type="notes")
