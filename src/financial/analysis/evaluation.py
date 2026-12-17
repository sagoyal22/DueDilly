"""Orchestrate read-only, provisional financial analysis."""

from dataclasses import asdict, dataclass, field, replace
from decimal import Decimal
from enum import StrEnum

from src.database.financial_evidence import (
    EvidenceLineageError, FindingFilters, ValidationFinding, query_validation_findings,
)
from src.financial.analysis.calculations import (
    calculate_cash_flow_quality, calculate_efficiency_working_capital,
    calculate_liquidity_leverage, calculate_profitability_growth,
)
from src.financial.analysis.contracts import AnalysisRequest, CalculationStatus, MetricResult, SelectedObservation
from src.financial.analysis.diligence_evidence import DiligenceFinding, collect_validation_evidence
from src.financial.analysis.operand_resolution import _pages, load_financial_inputs, resolve_operands
from src.financial.analysis.registry import METRIC_REGISTRY
from src.financial.analysis.trend_risk import (
    EvidenceMode, EvaluationStatus, RISK_REGISTRY, RiskResult, SeriesPoint, TrendResult, compare_trend, evaluate_risk,
)
from src.financial.pipeline import _json_ready


class AnalysisStatus(StrEnum):
    COMPLETED = "completed"
    PARTIAL = "partially_completed"
    FAILED = "failed"


@dataclass(frozen=True, slots=True)
class AnalysisEvidence:
    mode: EvidenceMode
    observations: tuple[SelectedObservation, ...]
    findings: tuple[ValidationFinding, ...] = ()


@dataclass(frozen=True, slots=True)
class RiskSelection:
    rule_id: str
    record_ids: tuple[int, ...] = ()
    threshold: Decimal = Decimal(0)


@dataclass(frozen=True, slots=True)
class MetricEvaluation:
    request: AnalysisRequest
    result: MetricResult


@dataclass(frozen=True, slots=True)
class AnalysisCoverage:
    requested: int
    calculated: int
    blocked: int
    trends_evaluated: int
    risks_evaluated: int


@dataclass(frozen=True, slots=True)
class AnalysisResult:
    mode: EvidenceMode
    requests: tuple[AnalysisRequest, ...]
    status: AnalysisStatus
    metrics: tuple[MetricEvaluation, ...]
    trends: tuple[TrendResult, ...]
    risks: tuple[RiskResult, ...]
    findings: tuple[DiligenceFinding, ...]
    pins: tuple[SelectedObservation, ...]
    coverage: AnalysisCoverage
    error: str | None = None
    provisional: bool = field(default=True, init=False)

    def to_dict(self) -> dict:
        return _json_ready(asdict(self))


_CALCULATORS = {
    "profitability": calculate_profitability_growth,
    "growth": calculate_profitability_growth,
    "liquidity_leverage": calculate_liquidity_leverage,
    "cash_flow_quality": calculate_cash_flow_quality,
    "efficiency": calculate_efficiency_working_capital,
}


def _metric_order(keys):
    ordered, active = {}, set()

    def visit(key):
        if key in ordered:
            return
        if key in active:
            raise ValueError("The metric registry contains a dependency cycle.")
        active.add(key)
        for item in METRIC_REGISTRY[key].operands:
            if item.metric_id is not None:
                visit(item.metric_id)
        active.remove(key)
        ordered[key] = None

    for key in keys:
        visit(key)
    return tuple(ordered)


def _calculate(request, inventory, order):
    results = {}
    for key in order:
        metric = METRIC_REGISTRY[key]
        dependencies = tuple(results[item.metric_id] for item in metric.operands if item.metric_id is not None)
        single = replace(request, metric_ids=(key,))
        resolution = resolve_operands(single, inventory, dependencies=dependencies)[0]
        results[key] = _CALCULATORS[metric.category](single, resolution)
    return tuple(MetricEvaluation(request, results[key]) for key in request.metric_ids)


def _scope(request):
    return frozenset(request.document_ids), request.scope, request.company_id, frozenset(request.extraction_run_ids)


def _validation_evidence(mode, observations, findings, session_factory):
    source_keys = {(item.producer.validation_run_id, item.producer.extraction_run_id, item.producer.cell_id)
                   for item in observations}
    source_statements = {
        (item.producer.validation_run_id, item.citation.sha256, item.source_identity.statement_set_key,
         item.source_identity.statement_id) for item in observations if item.source_identity is not None
    }
    references = {(ref.validation_run_id, ref.result_no) for item in observations for ref in item.findings}
    if session_factory is not None:
        for run_id in sorted({key[0] for key in source_statements}):
            filters = FindingFilters(validation_run_id=run_id, family="reconciliation")
            findings.extend(item for item in _pages(
                lambda cursor: query_validation_findings(session_factory=session_factory, filters=filters, after=cursor),
                lambda page: page.next_cursor,
            ) if not item.participants)
    related = []
    for finding in findings:
        row = finding.result
        if (row.validation_run_id, row.result_no) in references or any(
            (row.validation_run_id, link.extraction_run_id, link.cell_id) in source_keys
            for link in finding.participants
        ):
            related.append(finding)
        elif row.family == "reconciliation" and not finding.participants:
            context = row.payload.get("context", {})
            if (row.validation_run_id, context.get("document_id"), context.get("statement_set_key"),
                    context.get("statement_id")) in source_statements:
                related.append(finding)
    return collect_validation_evidence(tuple(related), mode=mode, citations=tuple(item.citation for item in observations))


def evaluate_analysis(
    requests: tuple[AnalysisRequest, ...], *, mode: EvidenceMode,
    evidence: AnalysisEvidence | None = None, session_factory=None,
    trend_metrics: tuple[str, ...] = (), risks: tuple[RiskSelection, ...] = (),
) -> AnalysisResult:
    """Evaluate explicit requests in one source scope and evidence mode.

    Database callers label the provenance of their selected sources. Detached callers
    supply a separately labeled evidence bundle for each mode.
    """
    if not requests or not isinstance(mode, EvidenceMode) or (evidence is None) == (session_factory is None):
        raise ValueError("Supply requests, one evidence mode and exactly one evidence source.")
    scope = requests[0]
    if any(_scope(request) != _scope(scope) or request.allow_draft != scope.allow_draft for request in requests):
        raise ValueError("Use one source scope and one draft consent policy per analysis.")
    if evidence is not None and (evidence.mode is not mode or scope.company_id is not None):
        raise ValueError("Detached evidence must match the requested mode and cannot verify catalog membership.")
    keys = [(key, request.period.kind, request.period.start, request.period.end)
            for request in requests for key in request.metric_ids]
    if len(keys) != len(set(keys)) or any(key not in METRIC_REGISTRY for key, *_ in keys):
        raise ValueError("Request each registered metric at most once per reporting interval.")
    if any(key not in {item[0] for item in keys} for key in trend_metrics):
        raise ValueError("Request the metrics needed by each trend comparison.")

    raw_ids = tuple(dict.fromkeys(record for risk in risks for record in risk.record_ids))
    for risk in risks:
        rule = RISK_REGISTRY[risk.rule_id]
        if risk.record_ids and (any(key in METRIC_REGISTRY for key in rule.inputs)
                                or len(set(risk.record_ids)) != len(risk.record_ids)):
            raise ValueError("Raw risk pins must be distinct and belong to an account-based rule.")
    findings = [] if evidence is None else list(evidence.findings)
    inventory = {}
    evaluations = []
    raw_scope = replace(scope, record_ids=raw_ids, balance_compositions=(), gross_cash_capex=None, credit_flows=())
    work = (*requests, raw_scope) if raw_ids else requests
    try:
        for request in work:
            order = _metric_order(request.metric_ids)
            if not request.allow_draft:
                candidates = ()
            elif evidence is None:
                candidates = load_financial_inputs(replace(request, metric_ids=order), session_factory=session_factory,
                                                   related_findings=findings)
            else:
                candidates = tuple(item for item in evidence.observations if item.citation.document_id in scope.document_ids
                                   and item.dimensions.scope == scope.scope and (not scope.extraction_run_ids
                                   or item.citation.extraction_run_id in scope.extraction_run_ids))
            for item in candidates:
                if item.dimensions.scope == scope.scope and inventory.setdefault(item.citation.financial_record_id, item) != item:
                    raise EvidenceLineageError("Evidence changed for a pinned record.")
            if request is not raw_scope:
                evaluations.extend(_calculate(request, candidates, order))
        retained = _validation_evidence(mode, tuple(inventory.values()), findings, session_factory)
    except EvidenceLineageError:
        return AnalysisResult(mode, requests, AnalysisStatus.FAILED, (), (), (), (), (),
                              AnalysisCoverage(len(keys), 0, 0, 0, 0),
                              "Source evidence could not be verified for the requested scope.")

    def series(key):
        ordered = sorted((entry for entry in evaluations if entry.result.metric_id == key),
                         key=lambda entry: (entry.request.period.end is None, entry.request.period.end))
        return tuple(SeriesPoint(mode, entry.result) for entry in ordered)

    trends = tuple(compare_trend(key, series(key)) for key in trend_metrics)
    windows = {(period.kind, period.start, period.end) for request in requests
               for period in (request.period, request.prior_period) if period is not None}
    outcomes = []
    for selection in risks:
        rule = RISK_REGISTRY[selection.rule_id]
        if selection.record_ids:
            points = tuple(SeriesPoint(mode, inventory[key]) for key in selection.record_ids
                           if key in inventory)
            if len(points) != len(selection.record_ids) or any(
                (point.dimensions.period.kind, point.dimensions.period.start, point.dimensions.period.end) not in windows
                for point in points
            ):
                points = ()
        else:
            points = series(rule.inputs[0])
            if rule.condition == "negative":
                points = points[-1:]
        outcomes.append(evaluate_risk(rule.id, points, threshold=selection.threshold))
    pins = {item.citation.financial_record_id: item for entry in evaluations for item in entry.result.operands}
    pins.update({item.citation.financial_record_id: item for outcome in outcomes
                 for point in outcome.inputs for item in point.operands})
    calculated = sum(entry.result.status is CalculationStatus.CALCULATED_DRAFT for entry in evaluations)
    blocked = len(keys) - calculated
    coverage = AnalysisCoverage(len(keys), calculated, blocked,
                                sum(item.status is EvaluationStatus.EVALUATED for item in trends),
                                sum(item.status in {EvaluationStatus.TRIGGERED, EvaluationStatus.NOT_TRIGGERED}
                                    for item in outcomes))
    status = AnalysisStatus.PARTIAL if blocked and calculated else AnalysisStatus.COMPLETED
    return AnalysisResult(mode, requests, status, tuple(evaluations), trends, tuple(outcomes), retained,
                          tuple(pins[key] for key in sorted(pins)), coverage)
