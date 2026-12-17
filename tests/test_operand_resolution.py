"""Operand resolution tests use detached financial and validation evidence."""

from dataclasses import replace
from datetime import date
from decimal import Decimal
from types import SimpleNamespace
from unittest.mock import Mock

import pytest

from src.database.financial_evidence import EvidenceLineageError, FinancialCitation, FindingCursor, FindingPage
from src.database.financial_queries import FinancialPage
from src.database.validation_persistence import ValidationProducerRef
from src.financial.analysis import operand_resolution as resolution
from src.financial.analysis.contracts import AnalysisRequest, CalculationStatus, FinancialDimensions, SelectedObservation
from src.financial.models import FinancialValue, ReportingPeriod
from src.financial.taxonomy import ACCOUNTS_BY_CODE, MetricKind, PeriodKind


FY25 = ReportingPeriod(PeriodKind.INTERVAL, date(2024, 4, 1), date(2025, 3, 31))
FY24 = ReportingPeriod(PeriodKind.INTERVAL, date(2023, 4, 1), date(2024, 3, 31))


def request(metric, period=FY25, **options):
    return AnalysisRequest((metric,), (1, 2), period, "standalone", **({"allow_draft": True} | options))


def candidate(code, identifier, period=FY25, *, document=1, number="12.3400", scope="standalone",
              status="verified", unit=None, currency="INR", **options):
    account = ACCOUNTS_BY_CODE[code]
    unit = unit or ("INR/share" if account.metric_kind == MetricKind.PER_SHARE else "INR")
    value = FinancialValue(
        reported_amount=None if number is None else Decimal(number), reported_scale=4,
        metric_kind=account.metric_kind, currency_code=currency, normalized_unit=unit,
        normalized_amount=None if number is None else Decimal(number),
        currency_verified=True, units_verified=True,
    )
    citation = FinancialCitation(document, "a" * 64, 100, document, document, identifier, 1, 5, 6, 7, 8, 9,
                                 identifier, 11, (1, 2, 3, 4), 0)
    producer = ValidationProducerRef(1, document, identifier, identifier, document)
    dimensions = FinancialDimensions(period, status, scope, "Reported Entity", currency, unit, account.metric_kind)
    return SelectedObservation(citation, producer, code, value, dimensions, statement_type=account.statement_type, **options)


def resolve(metric, candidates, period=FY25, **options):
    return resolution.resolve_operands(request(metric, period, **options), tuple(candidates))[0]


def test_suitable_values_remain_exact_and_review_blockers_are_preserved():
    net = candidate("net_income", 4, number="0.0000", readiness_blockers=("review.company_binding:unverified",))
    revenue = candidate("revenue", 6)
    result = resolve("net_profit_margin", (net, revenue))
    assert result.resolved and result.failure is None
    assert result.operands[0].selected is net and result.operands[1].selected is revenue
    serialized = result.to_dict()["operands"][0]["selected"]
    assert serialized["value"]["normalized_amount"] == "0.0000"
    assert serialized["citation"]["financial_record_id"] == 4
    assert serialized["producer"]["result_no"] == 4
    assert serialized["readiness_blockers"] == ["review.company_binding:unverified"]
    assert not resolve("net_profit_margin", (net, revenue), allow_draft=False).resolved


@pytest.mark.parametrize("revenue, status", [
    (candidate("total_income", 6), CalculationStatus.MISSING_INPUT),
    (candidate("revenue", 6, number=None), CalculationStatus.MISSING_INPUT),
    (candidate("revenue", 6, ReportingPeriod(PeriodKind.INTERVAL, end=FY25.end),
               status="partial"), CalculationStatus.UNRESOLVED_PERIOD),
    (candidate("revenue", 6, ReportingPeriod(PeriodKind.INSTANT, end=FY25.end)),
     CalculationStatus.INCOMPATIBLE_DIMENSIONS),
    (candidate("revenue", 6, scope="consolidated"), CalculationStatus.INCOMPATIBLE_DIMENSIONS),
    (candidate("revenue", 6, unit="USD", currency="USD"), CalculationStatus.INCOMPATIBLE_DIMENSIONS),
    (replace(candidate("revenue", 6), statement_type="cash_flow"), CalculationStatus.INCOMPATIBLE_DIMENSIONS),
    (candidate("revenue", 6, blocking_uses=("account_analysis",)), CalculationStatus.RESTRICTED),
])
def test_missing_conflicted_and_incompatible_values_do_not_resolve(revenue, status):
    result = resolve("net_profit_margin", (revenue, candidate("net_income", 4)))
    assert result.failure == status


def test_metric_kind_and_durations_are_not_interchangeable():
    wrong_kind = candidate("basic_eps", 1)
    result = resolve("eps_growth", (candidate("basic_eps", 2, FY24), replace(wrong_kind, account_code="revenue")),
                     prior_period=FY24)
    assert result.failure == CalculationStatus.INCOMPATIBLE_DIMENSIONS
    mismatched = replace(wrong_kind, value=replace(wrong_kind.value, metric_kind=MetricKind.MONETARY),
                         dimensions=replace(wrong_kind.dimensions, metric_kind=MetricKind.MONETARY))
    assert resolve("eps_growth", (mismatched, candidate("basic_eps", 2, FY24)), prior_period=FY24).failure == (
        CalculationStatus.INCOMPATIBLE_DIMENSIONS
    )
    assert resolve("net_profit_margin", (), ReportingPeriod(PeriodKind.INSTANT, end=FY25.end)).failure == (
        CalculationStatus.INCOMPATIBLE_DIMENSIONS
    )


@pytest.mark.parametrize("number, label", [("12.3400", "Equivalent"), ("14.00", "Conflicting")])
def test_overlaps_need_pins_and_keep_alternative_lineage(number, label):
    revenue = candidate("revenue", 8)
    alternate = candidate("revenue", 9, document=2, number=number)
    net = candidate("net_income", 1)
    result = resolve("net_profit_margin", (alternate, net, revenue))
    assert result.failure == CalculationStatus.AMBIGUOUS_INPUT
    assert label in result.issues[0].message
    assert result.operands[1].alternatives == (revenue, alternate)
    assert resolve("net_profit_margin", (alternate, net, revenue), record_ids=(8, 1)).resolved
    assert resolve("net_profit_margin", (alternate, net, revenue), record_ids=(9, 1)).resolved
    assert resolve("net_profit_margin", (alternate, net, revenue), record_ids=(17,)).failure == CalculationStatus.MISSING_INPUT


def test_stock_endpoints_and_metric_dependencies_are_explicit():
    net = candidate("net_income", 1)
    open_period = ReportingPeriod(PeriodKind.INSTANT, end=FY24.end)
    close_period = ReportingPeriod(PeriodKind.INSTANT, end=FY25.end)
    opening = candidate("total_assets", 7, open_period)
    closing = candidate("total_assets", 9, close_period)
    result = resolve("return_on_assets", (closing, opening, net))
    assert tuple(choice.selected for choice in result.operands) == (net, opening, closing)
    assert resolve("return_on_assets", (closing, net)).failure == CalculationStatus.INCOMPATIBLE_DIMENSIONS
    assert resolve("gross_profit_margin", ()).issues[0].code == "unsupported_taxonomy"
    assert resolve("cash_conversion_cycle", ()).failure == CalculationStatus.MISSING_INPUT


def test_prior_window_and_comparison_restrictions():
    current = candidate("revenue", 4, blocking_uses=("calculation_approval",))
    prior = candidate("revenue", 5, FY24)
    assert resolve("revenue_growth", (current, prior), prior_period=FY24).resolved
    assert resolve("revenue_growth", (current, prior)).failure == CalculationStatus.UNRESOLVED_PERIOD
    assert resolve("revenue_growth", (current, replace(prior, blocking_uses=("comparison",))),
                   prior_period=FY24).failure == CalculationStatus.RESTRICTED
    reinterpretation = replace(prior, citation=replace(prior.citation, cell_id=current.citation.cell_id),
                               producer=replace(prior.producer, cell_id=current.citation.cell_id))
    result = resolve("revenue_growth", (current, reinterpretation), prior_period=FY24)
    assert result.failure == CalculationStatus.AMBIGUOUS_INPUT
    assert result.issues[0].code == "repeated_source_cell"


def test_explicit_comparative_column_is_not_replaced_by_current_column():
    current_column = replace(FY25, column_context="current")
    comparative_column = replace(FY25, column_context="comparative")
    net = candidate("net_income", 1, current_column)
    revenue = candidate("revenue", 2, current_column)
    assert resolve("net_profit_margin", (net, revenue), comparative_column).failure == (
        CalculationStatus.INCOMPATIBLE_DIMENSIONS
    )


def test_read_adapter_consumes_pages_and_pins_only_exact_ids(monkeypatch):
    net = candidate("net_income", 8)
    revenue = candidate("revenue", 9)
    candidates = {8: net, 9: revenue}
    for_read = lambda item: SimpleNamespace(document_id=1, record=SimpleNamespace(
        id=item.citation.financial_record_id, extraction_run_id=1, validation_run_id=12, cell_id=item.citation.cell_id,
    ))
    queries = Mock(side_effect=[
        FinancialPage((for_read(net),), 8), FinancialPage((), None),
        FinancialPage((for_read(revenue),), None),
    ])
    monkeypatch.setattr(resolution, "query_financial_records", queries)
    exact = Mock(side_effect=lambda record_id, **_: for_read(candidates[record_id]))
    monkeypatch.setattr(resolution, "get_financial_record", exact)
    monkeypatch.setattr(resolution, "get_financial_source", lambda record_id, **_: SimpleNamespace(
        citation=candidates[record_id].citation, cell_identity=record_id))
    monkeypatch.setattr(resolution, "get_validation_producer", lambda record_id, **_: SimpleNamespace(
        source_cell=record_id))
    found = SimpleNamespace(result=SimpleNamespace(validation_run_id=12, result_no=8))
    findings = Mock(side_effect=[FindingPage((found,), FindingCursor(12, 8)), FindingPage((), None),
                                 FindingPage((), None)])
    monkeypatch.setattr(resolution, "query_validation_findings", findings)
    captured = []
    def map_read(read, citation, producer, refs, source_identity):
        assert source_identity == read.record.id
        captured.append((read.record.id, refs))
        return candidates[read.record.id]

    monkeypatch.setattr(resolution, "_observation", map_read)
    selected = replace(request("net_profit_margin"), document_ids=(1,))
    assert resolution.resolve_financial_inputs(selected, session_factory=object())[0].resolved
    assert [call.kwargs["after_id"] for call in queries.call_args_list] == [None, 8, None]
    assert [call.args[0] for call in exact.call_args_list] == [8, 9]
    assert [call.kwargs["after"] for call in findings.call_args_list] == [None, FindingCursor(12, 8), None]
    assert [(key, tuple(item.result_no for item in refs)) for key, refs in captured] == [(8, (8,)), (9, ())]
    queries.reset_mock()
    findings.side_effect = [FindingPage((), None), FindingPage((), None)]
    assert resolution.resolve_financial_inputs(replace(selected, record_ids=(8, 9)), session_factory=object())[0].resolved
    queries.assert_not_called()


def test_pages_fail_closed_if_a_continuation_stalls():
    page = FindingPage((object(),), FindingCursor(1, 2))
    with pytest.raises(EvidenceLineageError, match="advance"):
        list(resolution._pages(lambda _: page, lambda result: result.next_cursor))


def test_company_qualifier_only_limits_the_explicit_document_set(monkeypatch):
    from contextlib import nullcontext

    repository = Mock()
    repository.get.side_effect = [object(), None]
    monkeypatch.setattr(resolution, "open_session", lambda _: nullcontext("read session"))
    monkeypatch.setattr(resolution, "CompanyDocumentRepository", Mock(return_value=repository))
    queries = Mock(return_value=FinancialPage((), None))
    monkeypatch.setattr(resolution, "query_financial_records", queries)
    result = resolution.resolve_financial_inputs(request("net_profit_margin", company_id=5), session_factory=object())
    assert result[0].failure == CalculationStatus.MISSING_INPUT
    assert [call.args for call in repository.get.call_args_list] == [(5, 1), (5, 2)]
    assert all(call.kwargs["filters"].document_id == 1 and call.kwargs["filters"].company_id == 5
               for call in queries.call_args_list)
