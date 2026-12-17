"""Ground truth for trends, observed risk conditions and retained validation evidence."""

from dataclasses import replace
from datetime import date
from decimal import Decimal

import pytest

from src.database.financial_evidence import FindingParticipant, ValidationFinding
from src.database.models import ValidationResult
from src.financial.analysis.contracts import AnalysisIssue, CalculationStatus, MetricResult
from src.financial.analysis.diligence_evidence import collect_validation_evidence
from src.financial.analysis.registry import METRIC_REGISTRY
from src.financial.analysis.trend_risk import (
    Direction, EvaluationStatus, EvidenceMode, SeriesPoint, TrendClass, compare_trend, evaluate_risk,
)
from src.financial.models import ReportingPeriod
from src.financial.taxonomy import PeriodKind
from test_operand_resolution import FY24, FY25, candidate
from test_profitability_growth import evaluate


def point(item, mode=EvidenceMode.RUNTIME):
    return SeriesPoint(mode, item)


def synthetic_metric(name, number, record, *, status=CalculationStatus.CALCULATED_DRAFT):
    definition = METRIC_REGISTRY[name]
    return MetricResult(name, status, definition.unit, Decimal(number), (record,),
                        dimensions=record.dimensions, formula=definition.formula)


def test_revenue_change_and_contraction_threshold():
    points = (point(candidate("revenue", 1, FY24, number="100")), point(candidate("revenue", 2, number="90")))
    result = compare_trend("revenue", points)
    assert result.changes[0].absolute == result.changes[0].percent == Decimal("-10")
    assert result.changes[0].direction == Direction.DECREASING
    assert result.changes[0].percentage_points is None and result.classification is None
    assert evaluate_risk("revenue_contraction", points, threshold=Decimal("9")).status == EvaluationStatus.TRIGGERED
    assert evaluate_risk("revenue_contraction", points, threshold=Decimal("10")).status == EvaluationStatus.NOT_TRIGGERED
    with pytest.raises(ValueError):
        evaluate_risk("revenue_contraction", points, threshold=1.1)
    data = result.to_dict()
    assert data["inputs"][0]["input"]["citation"]["financial_record_id"] == 1
    assert data["inputs"][0]["input"]["producer"]["result_no"] == 1


def test_margin_percentage_points_are_not_relative_change():
    prior = evaluate("net_profit_margin", candidate("net_income", 1, FY24, number="20"),
                     candidate("revenue", 2, FY24, number="100"), period=FY24)
    recent = evaluate("net_profit_margin", candidate("net_income", 3, number="15"),
                      candidate("revenue", 4, number="100"))
    result = evaluate_risk("profitability_deterioration", (point(prior), point(recent)))
    assert result.status == EvaluationStatus.TRIGGERED
    assert result.change.percentage_points == Decimal("-5") and result.change.percent == Decimal("-25")
    assert result.provisional and result.question
    altered = replace(recent, formula="different policy")
    assert compare_trend("net_profit_margin", (point(prior), point(altered))).status == EvaluationStatus.INSUFFICIENT


def test_classification_needs_consecutive_periods():
    older = ReportingPeriod(PeriodKind.INTERVAL, date(2022, 4, 1), date(2023, 3, 31))
    points = (point(candidate("revenue", 1, older, number="100")),
              point(candidate("revenue", 2, FY24, number="90")), point(candidate("revenue", 3, number="80")))
    assert compare_trend("revenue", points).classification == TrendClass.SUSTAINED_DECREASE
    assert compare_trend("revenue", points[:2]).classification is None
    gap = ReportingPeriod(PeriodKind.INTERVAL, date(2020, 4, 1), date(2021, 3, 31))
    assert compare_trend("revenue", (point(candidate("revenue", 4, gap)), *points[1:])).classification is None
    negative = point(candidate("revenue", 1, FY24, number="-10"))
    zero = point(candidate("revenue", 2, number="0"))
    assert compare_trend("revenue", (negative, zero)).changes[0].percent is None


@pytest.mark.parametrize("new", [
    point(candidate("revenue", 2, FY24)),
    point(candidate("revenue", 2, scope="consolidated")),
    point(candidate("revenue", 2, currency="USD", unit="USD")),
    point(candidate("revenue", 2), EvidenceMode.BENCHMARK),
])
def test_incompatible_periods_dimensions_or_modes_are_insufficient(new):
    prior = point(candidate("revenue", 1, FY24))
    assert compare_trend("revenue", (prior, new)).status == EvaluationStatus.INSUFFICIENT


def test_restricted_or_ambiguous_evidence_is_not_a_negative_finding():
    raw = candidate("revenue", 1, FY24, blocking_uses=("comparison",))
    assert evaluate_risk("revenue_contraction", (point(raw), point(candidate("revenue", 2)))).status == EvaluationStatus.RESTRICTED
    asset = candidate("net_income", 3)
    failed = MetricResult("net_profit_margin", CalculationStatus.AMBIGUOUS_INPUT,
                          METRIC_REGISTRY["net_profit_margin"].unit,
                          issues=(AnalysisIssue("overlap", "Two plausible source observations.", True),))
    assert evaluate_risk("profitability_deterioration", (point(failed), point(failed))).status == EvaluationStatus.INSUFFICIENT
    assert evaluate_risk("deteriorating_interest_coverage", ()).status == EvaluationStatus.INSUFFICIENT
    assert evaluate_risk("positive_earnings_negative_cash", (point(asset),)).status == EvaluationStatus.INSUFFICIENT


def test_signed_cash_and_working_capital_conditions_are_provisional():
    income = point(candidate("net_income", 1, number="20"))
    cash = point(candidate("cf_operating_cash", 2, number="-5"))
    signal = evaluate_risk("positive_earnings_negative_cash", (income, cash))
    assert signal.status == EvaluationStatus.TRIGGERED and signal.observed_condition == "opposite_signs"
    for key, rule in (("free_cash_flow", "negative_free_cash_flow"), ("net_working_capital", "negative_working_capital")):
        negative = point(synthetic_metric(key, "-10", cash.input))
        assert evaluate_risk(rule, (negative,)).status == EvaluationStatus.TRIGGERED
        assert evaluate_risk(rule, (negative,), threshold=Decimal("10")).status == EvaluationStatus.NOT_TRIGGERED


@pytest.mark.parametrize("rule,metric", [("increasing_leverage", "debt_to_equity"),
                                         ("increasing_collection_days", "days_sales_outstanding")])
def test_increasing_leverage_and_collection_days(rule, metric):
    checkpoints = (point(synthetic_metric(metric, "20", candidate("revenue", 1, FY24))),
                   point(synthetic_metric(metric, "26", candidate("revenue", 2))))
    result = evaluate_risk(rule, checkpoints, threshold=Decimal("5"))
    assert result.status == EvaluationStatus.TRIGGERED and result.change.absolute == Decimal("6")


def test_captured_findings_stay_distinct_and_draft_participants_remain_null():
    observation = candidate("revenue", 1)
    row = ValidationResult(validation_run_id=12, result_no=4, family="comparative_pair", parent_result_no=3,
                           outcome="cross_report_discrepancy", result_key="fixture-pair",
                           payload={"review_reasons": ["unresolved"], "possible_display_rounding": False})
    participant = FindingParticipant("left", 1, 1, observation.citation.extraction_run_id,
                                     observation.citation.cell_id, 1, None)
    captured = ValidationFinding(row, (participant,), {"absolute_difference": Decimal("12.3400")})
    result = collect_validation_evidence((captured, captured), mode=EvidenceMode.BENCHMARK,
                                         citations=(observation.citation,))
    assert len(result) == 1 and result[0].reference.result_no == 4 and result[0].parent_result_no == 3
    serialized = result[0].to_dict()
    assert serialized["sources"][0]["participant"]["financial_record_id"] is None
    assert serialized["sources"][0]["citations"][0]["financial_record_id"] == 1
    assert serialized["outcome"] == "cross_report_discrepancy"
    assert serialized["arithmetic"]["absolute_difference"] == "12.3400"
