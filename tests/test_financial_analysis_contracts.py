"""Contract and registry tests care about evidence and formula policy, without evaluating metrics."""

from dataclasses import replace
from datetime import date
from decimal import Decimal
import json

import pytest

from src.database.financial_evidence import FinancialCitation
from src.database.validation_persistence import ValidationProducerRef
from src.financial.analysis.contracts import (
    AnalysisIssue, AnalysisRequest, CalculationStatus, DenominatorRule, FinancialDimensions, FindingReference,
    MetricResult, MetricUnit, OperandRequirement, OperandWindow, PeriodRequirement, SelectedObservation,
    SignPolicy, TaxonomySupport,
)
from src.financial.analysis.registry import METRIC_REGISTRY
from src.financial.models import FinancialValue, ReportingPeriod
from src.financial.taxonomy import ACCOUNTS_BY_CODE, MetricKind, PeriodKind
from src.financial.validation.approval import UseRestriction
from src.financial.validation.models import ValidationTarget


def test_registry_has_every_requested_metric_and_only_valid_references():
    expected = {
        "gross_profit_margin", "operating_profit_margin", "net_profit_margin", "ebitda_margin",
        "return_on_assets", "return_on_equity", "return_on_invested_capital",
        "revenue_growth", "operating_profit_growth", "net_income_growth", "eps_growth", "cagr",
        "current_ratio", "quick_ratio", "cash_ratio", "debt_to_equity", "net_debt", "debt_to_ebitda",
        "interest_coverage", "free_cash_flow", "operating_cash_flow_margin", "operating_cash_flow_to_net_income",
        "capital_expenditure_intensity", "free_cash_flow_conversion", "net_working_capital", "asset_turnover",
        "inventory_turnover", "days_inventory_outstanding", "days_sales_outstanding", "days_payable_outstanding",
        "cash_conversion_cycle",
    }
    assert METRIC_REGISTRY.keys() == expected and len(METRIC_REGISTRY) == 31
    for key, metric in METRIC_REGISTRY.items():
        assert metric.id == key and isinstance(metric.unit, MetricUnit) and isinstance(metric.period, PeriodRequirement)
        assert isinstance(metric.denominator, DenominatorRule) and metric.formula and metric.limitation
        assert len({item.name for item in metric.operands}) == len(metric.operands)
        for operand in metric.operands:
            if operand.account_code is not None:
                account = ACCOUNTS_BY_CODE[operand.account_code]
                assert (account.metric_kind, account.period_semantics.kind) == (operand.metric_kind, operand.period_kind)
            if operand.metric_id is not None:
                assert operand.metric_id in expected and operand.metric_id != key

    def visit(key, ancestors=()):
        assert key not in ancestors
        for operand in METRIC_REGISTRY[key].operands:
            if operand.metric_id:
                visit(operand.metric_id, (*ancestors, key))

    for key in expected:
        visit(key)


def test_registry_exposes_gaps_signs_and_endpoint_requirements():
    assert METRIC_REGISTRY["gross_profit_margin"].support is TaxonomySupport.UNSUPPORTED
    assert METRIC_REGISTRY["days_payable_outstanding"].support is TaxonomySupport.ADDITIONAL_EVIDENCE
    assert METRIC_REGISTRY["free_cash_flow_conversion"].support is TaxonomySupport.DERIVED
    assert METRIC_REGISTRY["current_ratio"].period is PeriodRequirement.SAME_INSTANT
    assert METRIC_REGISTRY["free_cash_flow"].operands[-1].sign is SignPolicy.CASH_OUTFLOW_MAGNITUDE
    assert [item.window for item in METRIC_REGISTRY["return_on_assets"].operands] == [
        OperandWindow.CURRENT, OperandWindow.OPENING, OperandWindow.CLOSING,
    ]
    assert METRIC_REGISTRY["eps_growth"].operands[1].account_code == "basic_eps"
    with pytest.raises(ValueError, match="canonical account"):
        OperandRequirement("bad", MetricKind.MONETARY, PeriodKind.INSTANT, account_code="invented_account")
    with pytest.raises(ValueError, match="instant balances"):
        OperandRequirement("revenue", MetricKind.MONETARY, PeriodKind.INTERVAL, OperandWindow.OPENING,
                           account_code="revenue")


@pytest.fixture
def observation():
    period = ReportingPeriod(PeriodKind.INTERVAL, date(2024, 4, 1), date(2025, 3, 31))
    value = FinancialValue(
        reported_amount=Decimal("0.0000"), reported_scale=4, metric_kind=MetricKind.MONETARY,
        currency_code="INR", normalized_amount=Decimal("0.0000"), normalized_unit="INR",
    )
    citation = FinancialCitation(1, "a" * 64, 100, 2, 3, 4, 2, 5, 6, 7, 8, 9, 10, 11, (1, 2, 3, 4), 0)
    producer = ValidationProducerRef(input_ordinal=1, extraction_run_id=3, cell_id=10, result_no=7, validation_run_id=12)
    dimensions = FinancialDimensions(period, "verified", "standalone", "Reported name", "INR", "INR", MetricKind.MONETARY)
    restriction = UseRestriction(ValidationTarget("a" * 64), "fixture", ("comparison",), "Unresolved comparison.", ())
    return SelectedObservation(citation, producer, "net_income", value, dimensions,
                               ("review.company_binding:unverified",), (restriction,), (FindingReference(12, 7),))


def test_request_requires_explicit_sources_scope_and_draft_opt_in(observation):
    request = AnalysisRequest(("net_profit_margin",), (1,), observation.dimensions.period, "standalone")
    assert request.allow_draft is False
    assert replace(request, allow_draft=True, record_ids=(4,)).record_ids == (4,)
    with pytest.raises(ValueError, match="document IDs"):
        replace(request, document_ids=())
    with pytest.raises(ValueError, match="reporting scope"):
        replace(request, scope="unknown")
    with pytest.raises(ValueError, match="persisted input"):
        replace(observation, producer=replace(observation.producer, cell_id=20))
    with pytest.raises(ValueError, match="draft review state"):
        replace(observation, review_status="approved")


def test_result_serialization_preserves_exact_decimal_and_lineage(observation):
    result = MetricResult("net_profit_margin", CalculationStatus.CALCULATED_DRAFT, MetricUnit.PERCENT,
                          Decimal("0.000000"), (observation,), dimensions=observation.dimensions)
    data = json.loads(json.dumps(result.to_dict()))
    assert data["status"] == "calculated_draft" and data["value"] == "0.000000"
    selected = data["operands"][0]
    assert selected["value"]["reported_amount"] == "0.0000" and selected["value"]["reported_scale"] == 4
    assert selected["citation"]["financial_record_id"] == 4 and selected["citation"]["version_no"] == 2
    assert selected["producer"]["validation_run_id"] == 12 and selected["producer"]["result_no"] == 7
    assert selected["use_restrictions"][0]["uses"] == ["comparison"]
    assert selected["readiness_blockers"] == ["review.company_binding:unverified"]
    assert data["dimensions"]["period"]["end"] == "2025-03-31"
    with pytest.raises(ValueError):
        replace(result, value=0.0)
    with pytest.raises(ValueError):
        replace(result, issues=(AnalysisIssue("incompatible", "The dimensions conflict.", True),))


@pytest.mark.parametrize("status", [status for status in CalculationStatus if status is not CalculationStatus.CALCULATED_DRAFT])
def test_uncalculated_results_require_explicit_diagnostic_and_no_amount(status):
    issue = AnalysisIssue(status.value, "Required evidence or arithmetic domain is unavailable.", True)
    result = MetricResult("current_ratio", status, MetricUnit.TIMES, issues=(issue,))
    assert result.to_dict()["status"] == status.value and result.to_dict()["value"] is None
    with pytest.raises(ValueError):
        replace(result, value=Decimal("0"))
    with pytest.raises(ValueError):
        replace(result, issues=())
