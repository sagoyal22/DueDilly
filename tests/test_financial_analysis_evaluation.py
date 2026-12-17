"""Integration of calculation, evidence, trends and risk without a live database."""

from dataclasses import replace
from decimal import Decimal

import pytest

from src.database.financial_evidence import EvidenceLineageError, ValidationFinding
from src.database.models import ValidationResult
from src.financial.analysis import evaluation
from src.financial.analysis.contracts import CalculationStatus
from src.financial.analysis.evaluation import AnalysisEvidence, AnalysisStatus, RiskSelection, evaluate_analysis
from src.financial.analysis.trend_risk import EvidenceMode, EvaluationStatus
from src.financial.record_extractor import CellIdentity
from src.financial.validation.account_context import verify_account_context
from src.financial.validation.source_account_context import source_account_context
from src.ingestion.table_extractor import SourceText
from test_approval import ready_case
from test_cash_flow_quality import inputs, proof
from test_operand_resolution import FY24, candidate, request


MODE = EvidenceMode.RUNTIME


def test_dependency_dispatch_partial_and_replay():
    req = replace(request("free_cash_flow_conversion", record_ids=(1, 2, 3, 4), gross_cash_capex=proof()),
                  metric_ids=("free_cash_flow_conversion", "gross_profit_margin", "free_cash_flow"))
    evidence = AnalysisEvidence(MODE, inputs())
    result = evaluate_analysis((req,), mode=MODE, evidence=evidence)
    conversion, unsupported, flow = (item.result for item in result.metrics)
    assert result.status is AnalysisStatus.PARTIAL
    assert (result.coverage.requested, result.coverage.calculated, result.coverage.blocked) == (3, 2, 1)
    assert conversion.value == Decimal("87.5") and conversion.dependencies == (flow,)
    assert unsupported.issues[0].code == "unsupported_taxonomy"
    assert [item.citation.financial_record_id for item in result.pins] == [2, 3, 4]
    assert result.to_dict() == evaluate_analysis((req,), mode=MODE, evidence=evidence).to_dict()
    assert result.provisional and all(item.review_status == "needs_review" for item in result.pins)


@pytest.mark.parametrize("restricted", [False, True])
def test_failed_dependency_counts_as_blocked(restricted):
    observations = inputs()
    if restricted:
        observations = (*observations[:2], replace(observations[2], blocking_uses=("account_analysis",)),
                        observations[3])
    req = request("free_cash_flow_conversion", record_ids=(1, 2, 3, 4),
                  gross_cash_capex=proof() if restricted else None)
    result = evaluate_analysis((req,), mode=MODE, evidence=AnalysisEvidence(MODE, observations))
    item = result.metrics[0].result
    assert item.status is (CalculationStatus.RESTRICTED if restricted else CalculationStatus.MISSING_INPUT)
    assert item.dependencies[0].status is item.status
    assert result.status is AnalysisStatus.COMPLETED
    assert result.coverage.calculated == 0 and result.coverage.blocked == 1


def test_trends_risks_and_original_evidence():
    observations = (candidate("net_income", 1, FY24, number="20"), candidate("revenue", 2, FY24, number="100"),
                    candidate("net_income", 3, number="12"), candidate("revenue", 4, number="80"))
    identity = CellIdentity(observations[0].citation.sha256, "set", "statement", "profit_and_loss", "block", "row", "column", 11)
    observations = (replace(observations[0], source_identity=identity), *observations[1:])
    finding = ValidationFinding(ValidationResult(validation_run_id=1, result_no=30, family="reconciliation",
        result_key="statement-rule", outcome="not_applicable", payload={
            "context": {"document_id": identity.document_id, "statement_set_key": "set", "statement_id": "statement"},
        }), (), {})
    evidence = AnalysisEvidence(MODE, observations, (finding,))
    requests = (request("net_profit_margin", record_ids=(3, 4)), request("net_profit_margin", FY24, record_ids=(1, 2)))
    result = evaluate_analysis(requests, mode=MODE, evidence=evidence, trend_metrics=("net_profit_margin",),
                               risks=(RiskSelection("profitability_deterioration"),
                                      RiskSelection("revenue_contraction", (2, 4))))
    assert result.trends[0].changes[0].percentage_points == Decimal("-5")
    assert all(item.status is EvaluationStatus.TRIGGERED for item in result.risks)
    assert result.coverage.trends_evaluated == 1 and result.coverage.risks_evaluated == 2
    assert result.findings[0].reference.result_no == 30 and result.findings[0].outcome == "not_applicable"
    assert result.pins[-1].producer == observations[-1].producer
    with pytest.raises(ValueError, match="match the requested mode"):
        evaluate_analysis(requests, mode=EvidenceMode.BENCHMARK, evidence=evidence)


def test_database_adapter_dispatch_and_safe_lineage_failure(monkeypatch):
    req = request("net_profit_margin", record_ids=(1, 2))
    factory = object()
    observations = inputs()[:2]

    def load(selected, *, session_factory, related_findings):
        assert selected.record_ids == (1, 2) and session_factory is factory
        return observations

    monkeypatch.setattr(evaluation, "load_financial_inputs", load)
    monkeypatch.setattr(evaluation, "query_validation_findings", lambda **kwargs: type(
        "EmptyPage", (), {"items": (), "next_cursor": None})())
    result = evaluate_analysis((req,), mode=MODE, session_factory=factory)
    assert result.metrics[0].result.value == Decimal("16")

    def fail(*args, **kwargs):
        raise EvidenceLineageError("private connection details")

    monkeypatch.setattr(evaluation, "load_financial_inputs", fail)
    result = evaluate_analysis((req,), mode=MODE, session_factory=factory)
    assert result.status is AnalysisStatus.FAILED and "private" not in str(result.to_dict())


def test_source_context_uses_bounded_primary_section_and_preserves_review():
    observation, mapping, _ = ready_case()
    label = observation.original_account_label
    excerpt = f"Statement of Profit and Loss for the year ended 31 March\nI.\nIncome\n{label}\nTotal income"
    source = replace(observation.source, evidence=(*observation.source.evidence,
                                                   SourceText("I. Income", (0, 0, 2, 1))))
    observation = replace(observation, source=source)
    args = {"document_id": source.document_id, "page_number": source.page_number, "page_text": excerpt}
    proof = source_account_context(observation, **args)
    result = verify_account_context(observation, mapping, proof)
    assert result.status == "passed" and result.target.row_id == source.row_id
    assert result.evidence[1].excerpt == "I. Income"
    assert observation.review_status != "approved"
    assert source_account_context(observation, **(args | {"page_number": source.page_number + 1})) == ()
    assert source_account_context(observation, **(args | {"page_text": excerpt + "\n" + label})) == ()
    assert source_account_context(observation, **(args | {"page_text": excerpt.replace("Income\n", "Income\nStatement of another report\n")})) == ()
    assert source_account_context(replace(observation, ambiguity_indicators=("fragment",)), **args) == ()
