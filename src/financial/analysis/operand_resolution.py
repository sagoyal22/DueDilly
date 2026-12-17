"""Resolve exact, provisional financial operands without evaluating metric formulas."""

from calendar import monthrange
from dataclasses import asdict, dataclass, replace
from datetime import date, timedelta

from src.database.company_documents import CompanyDocumentRepository
from src.database.connection import open_session
from src.database.financial_evidence import (
    EvidenceLineageError, FindingFilters, get_financial_source, get_validation_producer, query_validation_findings,
)
from src.database.financial_queries import FinancialFilters, get_financial_record, query_financial_records
from src.database.validation_persistence import ValidationProducerRef
from src.financial.analysis.contracts import (
    AnalysisIssue, AnalysisRequest, BalanceComposition, CalculationStatus, FinancialDimensions, FindingReference,
    CreditFlowEvidence, FiscalYearSpan, GrossCashCapexEvidence, MetricDefinition, MetricResult,
    OperandRequirement, OperandWindow, PeriodRequirement, SelectedObservation, SignPolicy, TaxonomySupport,
)
from src.financial.analysis.registry import METRIC_REGISTRY
from src.financial.models import FinancialValue, ReportingPeriod
from src.financial.pipeline import _json_ready
from src.financial.taxonomy import ACCOUNTS_BY_CODE, MetricKind, PeriodKind, PeriodSemantics
from src.financial.validation.approval import UseRestriction
from src.financial.validation.models import ValidationEvidence, ValidationTarget


@dataclass(frozen=True, slots=True)
class OperandChoice:
    requirement: OperandRequirement
    selected: SelectedObservation | None
    alternatives: tuple[SelectedObservation, ...] = ()
    fiscal_year_span: FiscalYearSpan | None = None
    components: tuple[SelectedObservation, ...] = ()
    composition: BalanceComposition | None = None
    capex_evidence: GrossCashCapexEvidence | None = None
    dependency: MetricResult | None = None
    credit_flow: CreditFlowEvidence | None = None


@dataclass(frozen=True, slots=True)
class OperandResolution:
    metric_id: str
    failure: CalculationStatus | None
    operands: tuple[OperandChoice, ...] = ()
    issues: tuple[AnalysisIssue, ...] = ()

    @property
    def resolved(self) -> bool:
        return self.failure is None

    def to_dict(self) -> dict:
        return _json_ready(asdict(self)) | {"resolved": self.resolved}


def _failed(metric, status, code, message, choices=(), findings=()):
    return OperandResolution(metric, status, tuple(choices), (AnalysisIssue(code, message, True, findings),))


def _references(candidates):
    return tuple(sorted({finding for item in candidates for finding in item.findings},
                        key=lambda item: (item.validation_run_id, item.result_no)))


def _anniversary(left, right):
    return left.month == right.month and (left.day == right.day or (
        left.day == monthrange(left.year, left.month)[1] and right.day == monthrange(right.year, right.month)[1]
    ))


def _request_period_issue(request, metric):
    current, prior = request.period, request.prior_period
    kind = (PeriodKind.INSTANT if metric.period in (PeriodRequirement.SAME_INSTANT,
                                                   PeriodRequirement.ANNUAL_ENDING_AT_INSTANT) else PeriodKind.INTERVAL)
    if current.kind is not None and current.kind != kind:
        return CalculationStatus.INCOMPATIBLE_DIMENSIONS, "The requested reporting period has the wrong kind."
    if current.kind is None or current.end is None or kind == PeriodKind.INTERVAL and current.start is None:
        return CalculationStatus.UNRESOLVED_PERIOD, "Complete reporting endpoints are required."
    if metric.period is PeriodRequirement.MATCHED_PRIOR_INTERVAL:
        if prior is not None and prior.kind is not None and prior.kind != PeriodKind.INTERVAL:
            return CalculationStatus.INCOMPATIBLE_DIMENSIONS, "The prior reporting period must be an interval."
        if prior is None or prior.start is None or prior.end is None:
            return CalculationStatus.UNRESOLVED_PERIOD, "Supply the exact prior interval."
        if (prior.kind != PeriodKind.INTERVAL or prior.end >= current.start
                or current.end.year != prior.end.year + 1 or not _anniversary(current.start, prior.start)
                or not _anniversary(current.end, prior.end)
                or abs((current.end - current.start).days - (prior.end - prior.start).days) > 1):
            return CalculationStatus.INCOMPATIBLE_DIMENSIONS, "Current and prior intervals must be comparable adjacent years."
    if metric.period is PeriodRequirement.ANNUAL_ENDPOINTS:
        if prior is None or prior.start is None or prior.end is None:
            return CalculationStatus.UNRESOLVED_PERIOD, "Supply both annual endpoint intervals."
        if prior.kind != PeriodKind.INTERVAL or prior.end >= current.start:
            return CalculationStatus.INCOMPATIBLE_DIMENSIONS, "The annual endpoint intervals must be ordered and disjoint."
    return None


def _span_issue(span, prior, current):
    def annual(period):
        start = period.start
        if start.year == date.max.year:
            return False
        next_year = start.year + 1
        anniversary = start.replace(year=next_year, day=min(start.day, monthrange(next_year, start.month)[1]))
        return period.end == anniversary - timedelta(days=1)

    beginning, ending = prior.dimensions.period, current.dimensions.period
    if span.years <= 0 or span.years != ending.end.year - beginning.end.year:
        return CalculationStatus.UNDEFINED, "The evidenced whole-year count must be positive and match the endpoint years."
    if not (annual(beginning) and annual(ending) and _anniversary(beginning.start, ending.start)
            and _anniversary(beginning.end, ending.end)):
        return CalculationStatus.INCOMPATIBLE_DIMENSIONS, "CAGR requires like-basis, verified annual endpoint windows."
    if (span.prior_record_id, span.current_record_id) != (
        prior.citation.financial_record_id, current.citation.financial_record_id,
    ) or any(not any(
        proof.target.document_id == item.citation.sha256
        and proof.target.ingestion_run_id in (None, item.citation.ingestion_run_id) for proof in span.evidence
    ) for item in (prior, current)):
        return CalculationStatus.MISSING_INPUT, "Fiscal span evidence must cite the exact selected annual records and sources."
    return None


def _period_matches(request, operand, period):
    target = request.prior_period if operand.window is OperandWindow.PRIOR else request.period
    if operand.window is OperandWindow.OPENING:
        return (
            period.end == target.start and period.instant_role == PeriodSemantics.OPENING
            or target.start > date.min and period.end == target.start - timedelta(days=1)
            and period.instant_role in (None, PeriodSemantics.AS_OF, PeriodSemantics.CLOSING)
        )
    if operand.window is not OperandWindow.CLOSING and (
        (target.column_context is not None and period.column_context != target.column_context)
        or (target.instant_role is not None and period.instant_role != target.instant_role)
    ):
        return False
    if operand.period_kind is PeriodKind.INTERVAL:
        return (period.start, period.end) == (target.start, target.end)
    return period.end == target.end and period.instant_role in (None, PeriodSemantics.AS_OF, PeriodSemantics.CLOSING)


def _verdict(request, operand, observation):
    dims, value = observation.dimensions, observation.value
    if (dims.scope != request.scope or dims.metric_kind != operand.metric_kind
            or observation.statement_type != ACCOUNTS_BY_CODE[operand.account_code].statement_type):
        return CalculationStatus.INCOMPATIBLE_DIMENSIONS
    if dims.period.kind is not None and dims.period.kind != operand.period_kind:
        return CalculationStatus.INCOMPATIBLE_DIMENSIONS
    if (dims.fiscal_status != "verified" or dims.period.end is None or dims.period.kind is None
            or dims.period.kind == PeriodKind.INTERVAL and dims.period.start is None):
        return CalculationStatus.UNRESOLVED_PERIOD
    if not _period_matches(request, operand, dims.period):
        return CalculationStatus.INCOMPATIBLE_DIMENSIONS
    if value.reported_amount is None or value.normalized_amount is None:
        return CalculationStatus.MISSING_INPUT
    if not value.currency_verified or not value.units_verified or not value.currency_code or not value.normalized_unit:
        return CalculationStatus.INCOMPATIBLE_DIMENSIONS
    if operand.sign in (SignPolicy.NONNEGATIVE_BALANCE, SignPolicy.EXPENSE_MAGNITUDE) and value.normalized_amount < 0:
        return CalculationStatus.RESTRICTED
    if operand.sign is SignPolicy.CASH_OUTFLOW_MAGNITUDE and value.normalized_amount > 0:
        # A positive presentation needs explicit direction evidence; keep the original value untouched.
        return CalculationStatus.RESTRICTED
    return None


_FAILURE_PRIORITY = (
    CalculationStatus.AMBIGUOUS_INPUT, CalculationStatus.UNRESOLVED_PERIOD,
    CalculationStatus.INCOMPATIBLE_DIMENSIONS, CalculationStatus.MISSING_INPUT, CalculationStatus.RESTRICTED,
)


def _select_operand(request, operand, candidates):
    matched = tuple(item for item in candidates if item.account_code == operand.account_code)
    if operand.account_code is None or not matched:
        return OperandChoice(operand, None), CalculationStatus.MISSING_INPUT, "Required account or dependent evidence is unavailable."
    eligible_windows = tuple(item for item in matched if operand.window is not OperandWindow.PRIOR or
                             (item.dimensions.period.start, item.dimensions.period.end) !=
                             (request.period.start, request.period.end))
    if not eligible_windows:
        return OperandChoice(operand, None, matched), CalculationStatus.MISSING_INPUT, "No observation supplies the prior period."
    classified = [(item, _verdict(request, operand, item)) for item in eligible_windows]
    eligible = tuple(item for item, status in classified if status is None)
    if len(eligible) > 1:
        first = eligible[0]
        equivalent = all((item.value.normalized_amount, item.value.currency_code, item.value.normalized_unit,
                          item.dimensions.reporting_entity, item.dimensions.period.instant_role) ==
                         (first.value.normalized_amount, first.value.currency_code, first.value.normalized_unit,
                          first.dimensions.reporting_entity, first.dimensions.period.instant_role) for item in eligible)
        message = ("Equivalent overlapping candidates require an explicit pinned selection."
                   if equivalent else "Conflicting overlapping candidates require an explicit pinned selection.")
        return OperandChoice(operand, None, matched), CalculationStatus.AMBIGUOUS_INPUT, message
    if eligible:
        choice = eligible[0]
        uncertain = [item for item, status in classified if status is CalculationStatus.UNRESOLVED_PERIOD
                     and item.dimensions.period.end in (None, choice.dimensions.period.end)]
        if uncertain:
            return (OperandChoice(operand, None, matched), CalculationStatus.UNRESOLVED_PERIOD,
                    "A competing source lacks verified boundaries for this slot.")
        return OperandChoice(operand, choice, tuple(item for item in matched if item is not choice)), None, None
    failures = {status for _, status in classified}
    status = next(item for item in _FAILURE_PRIORITY if item in failures)
    return OperandChoice(operand, None, matched), status, "The account has no candidate with the required period, dimensions and value."


_COMPOSITION_ACCOUNTS = {
    "gross_debt": {"current_borrowings", "noncurrent_borrowings", "current_lease_liabilities"},
    "unrestricted_cash": {"cash_and_cash_equivalents"},
    "liquid_short_term_investments": {"other_bank_balances"},
    "quick_cash": {"cash_and_cash_equivalents"},
    "quick_receivables": {"trade_receivables"},
}
_DEBT_CLAIMS = {"current_borrowings_covered", "noncurrent_borrowings_covered",
                "current_leases_covered", "noncurrent_leases_covered", "complete_nonoverlapping_gross_debt"}


def _composed_choice(request, operand, candidates, composition):
    components = tuple(item for item in candidates if item.citation.financial_record_id in composition.record_ids)
    choice = OperandChoice(operand, None, components=components, composition=composition)
    codes = {item.account_code for item in components}
    if len(components) != len(composition.record_ids):
        return choice, CalculationStatus.MISSING_INPUT, "A pinned composition component is unavailable."
    if not codes <= _COMPOSITION_ACCOUNTS[composition.operand] or len(codes) != len(components):
        return choice, CalculationStatus.AMBIGUOUS_INPUT, "Composition includes overlapping or ineligible accounts."
    claims = _DEBT_CLAIMS if composition.operand == "gross_debt" else {composition.operand}
    if not claims <= {proof.claim for proof in composition.evidence} or any(
        not any(proof.target.document_id == item.citation.sha256
                and proof.target.ingestion_run_id in (None, item.citation.ingestion_run_id)
                for proof in composition.evidence)
        for item in components
    ):
        return choice, CalculationStatus.MISSING_INPUT, "Source evidence does not establish complete composition."
    for item in components:
        component_rule = OperandRequirement(
            operand.name, operand.metric_kind, operand.period_kind, operand.window,
            SignPolicy.NONNEGATIVE_BALANCE, account_code=item.account_code,
        )
        status = _verdict(request, component_rule, item)
        if status is not None:
            return choice, status, "A composition component lacks a compatible, usable balance."
    return choice, None, None


def _observations(choices):
    return tuple(item for choice in choices
                 for item in ((choice.selected,) if choice.selected is not None else
                              choice.dependency.operands if choice.dependency is not None else choice.components))


def _capex_choice(request, operand, candidates):
    matched = tuple(item for item in candidates if item.account_code == operand.account_code)
    proof = request.gross_cash_capex
    choice = OperandChoice(operand, None, matched, capex_evidence=proof)
    if proof is None:
        status = CalculationStatus.AMBIGUOUS_INPUT if sum(
            _verdict(request, replace(operand, sign=SignPolicy.SIGNED), item) is None for item in matched
        ) > 1 else CalculationStatus.MISSING_INPUT
        return choice, status, "Pin one complete gross cash capex line with evidence of scope and direction."
    selected = next((item for item in matched if item.citation.financial_record_id == proof.record_id), None)
    if selected is None or not any(
        item.claim == f"gross_cash_capex_{proof.direction}" and item.target.document_id == selected.citation.sha256
        and item.target.ingestion_run_id in (None, selected.citation.ingestion_run_id) for item in proof.evidence
    ):
        return choice, CalculationStatus.MISSING_INPUT, "The evidence does not establish gross cash capex for the pinned line."
    status = _verdict(request, replace(operand, sign=SignPolicy.SIGNED), selected)
    if status is not None:
        return choice, status, "The pinned gross capex line has an incompatible or unresolved value."
    amount = selected.value.normalized_amount
    if amount != 0 and (amount < 0) != (proof.direction == "negative"):
        return choice, CalculationStatus.RESTRICTED, "The reported sign contradicts the evidenced outflow direction."
    return replace(choice, selected=selected, alternatives=tuple(item for item in matched if item is not selected)), None, None


def _dependency_choice(request, operand, candidates, dependency):
    choice = OperandChoice(operand, None, dependency=dependency)
    if dependency is None:
        return choice, CalculationStatus.MISSING_INPUT, "The required derived result is unavailable."
    if dependency.status is not CalculationStatus.CALCULATED_DRAFT:
        return choice, dependency.status, "The required derived result did not calculate."
    if METRIC_REGISTRY[operand.metric_id].support is TaxonomySupport.UNSUPPORTED:
        return choice, CalculationStatus.MISSING_INPUT, "The dependency lacks a supported canonical basis."
    if (not request.record_ids or any(item not in candidates for item in dependency.operands)
            or dependency.dimensions.period != request.period):
        return choice, CalculationStatus.INCOMPATIBLE_DIMENSIONS, "The dependency must use the exact requested pins and interval."
    return choice, None, None


def _credit_choice(request, operand, choices, flow):
    choice = OperandChoice(operand, None, credit_flow=flow)
    if flow is None:
        return choice, CalculationStatus.MISSING_INPUT, "Explicit net credit flow evidence is required."
    anchor = next((item.selected for item in choices if item.requirement.window is OperandWindow.CLOSING), None)
    if anchor is None or flow.anchor_record_id != anchor.citation.financial_record_id or not any(
        proof.claim == operand.name and proof.target.document_id == anchor.citation.sha256
        and proof.target.ingestion_run_id in (None, anchor.citation.ingestion_run_id) for proof in flow.evidence
    ):
        return choice, CalculationStatus.MISSING_INPUT, "Credit flow evidence must cite the exact closing source and operand."
    dims, balance = flow.dimensions, anchor.dimensions
    period = dims.period
    if dims.fiscal_status != "verified" or period.start is None or period.end is None:
        return choice, CalculationStatus.UNRESOLVED_PERIOD, "Credit flow requires verified interval boundaries."
    if ((period.kind, period.start, period.end) != (PeriodKind.INTERVAL, request.period.start, request.period.end)
            or (dims.scope, dims.reporting_entity, dims.currency_code, dims.normalized_unit, dims.metric_kind)
            != (balance.scope, balance.reporting_entity, balance.currency_code, balance.normalized_unit, balance.metric_kind)):
        return choice, CalculationStatus.INCOMPATIBLE_DIMENSIONS, "Credit flow and balance dimensions must agree."
    return choice, None, None


def _metric_resolution(request, metric: MetricDefinition, candidates, dependencies):
    if metric.support is TaxonomySupport.UNSUPPORTED:
        return _failed(metric.id, CalculationStatus.MISSING_INPUT, "unsupported_taxonomy", metric.limitation)
    invalid_period = _request_period_issue(request, metric)
    if invalid_period:
        return _failed(metric.id, invalid_period[0], "requested_period", invalid_period[1])
    choices, failures = [], []
    compositions = {item.operand: item for item in request.balance_compositions}
    credit_flows = {item.operand: item for item in request.credit_flows}
    for operand in metric.operands:
        if metric.id == "cagr" and operand.name == "fiscal_year_steps" and request.fiscal_year_span is not None:
            choices.append(OperandChoice(operand, None, fiscal_year_span=request.fiscal_year_span))
            continue
        component_name = operand.name
        if metric.id == "quick_ratio":
            component_name = {"cash_and_cash_equivalents": "quick_cash",
                              "trade_receivables": "quick_receivables"}.get(operand.name, operand.name)
        if operand.account_code == "cf_capital_expenditure":
            choice, status, message = _capex_choice(request, operand, candidates)
        elif operand.metric_id is not None:
            choice, status, message = _dependency_choice(request, operand, candidates, dependencies.get(operand.metric_id))
        elif operand.name in {"net_credit_sales", "net_credit_purchases"}:
            choice, status, message = _credit_choice(request, operand, choices, credit_flows.get(operand.name))
        elif metric.id in {"quick_ratio", "net_debt", "debt_to_equity"} and component_name in _COMPOSITION_ACCOUNTS:
            composition = compositions.get(component_name)
            if composition is None:
                choice = OperandChoice(operand, None, tuple(item for item in candidates if
                                       item.account_code in _COMPOSITION_ACCOUNTS[component_name]))
                status, message = CalculationStatus.MISSING_INPUT, "Explicit pinned balance composition is required."
            else:
                choice, status, message = _composed_choice(request, operand, candidates, composition)
        else:
            choice, status, message = _select_operand(request, operand, candidates)
        choices.append(choice)
        if status is not None:
            failures.append((status, AnalysisIssue(operand.name, message, True,
                                                  _references(choice.alternatives + _observations((choice,))))))
    if failures:
        primary = next((item for item in _FAILURE_PRIORITY if any(status == item for status, _ in failures)),
                       failures[0][0])
        return OperandResolution(metric.id, primary, tuple(choices), tuple(issue for _, issue in failures))
    selected = _observations(choices)
    if metric.id == "cagr":
        span_issue = _span_issue(request.fiscal_year_span, selected[1], selected[0])
        if span_issue:
            return _failed(metric.id, span_issue[0], "fiscal_year_span", span_issue[1], choices, _references(selected))
    if len({item.citation.cell_id for item in selected}) != len(selected):
        return _failed(metric.id, CalculationStatus.AMBIGUOUS_INPUT, "repeated_source_cell",
                       "Different operand slots cannot reuse one persisted source cell.", choices, _references(selected))
    first = selected[0].dimensions
    dimensions = (first.reporting_entity, first.scope, first.currency_code, first.normalized_unit, first.metric_kind)
    if not first.reporting_entity or any(
        (dims.reporting_entity, dims.scope, dims.currency_code, dims.normalized_unit, dims.metric_kind) != dimensions
        for dims in (item.dimensions for item in selected)
    ):
        return _failed(metric.id, CalculationStatus.INCOMPATIBLE_DIMENSIONS, "operand_dimensions",
                       "Operand entity evidence, scope, currency, unit and measure must agree.", choices, _references(selected))
    uses = {"normalization", "account_analysis"}
    if any(choice.composition is not None or choice.capex_evidence is not None or choice.credit_flow is not None
           for choice in choices):
        uses.add("disclosure_analysis")
    if metric.period in (PeriodRequirement.MATCHED_PRIOR_INTERVAL, PeriodRequirement.ANNUAL_ENDPOINTS) or len({
        item.citation.document_id for item in selected
    }) > 1:
        uses.add("comparison")
    restricted = [item for item in selected if uses.intersection(item.blocking_uses)
                  or any(uses.intersection(restriction.uses) for restriction in item.use_restrictions)]
    if restricted:
        return _failed(metric.id, CalculationStatus.RESTRICTED, "analytical_use_restricted",
                       "Original validation restricts a use required by this metric.", choices, _references(restricted))
    note = AnalysisIssue("draft_only", "Resolved operands remain provisional and retain upstream readiness blockers.",
                         False, _references(selected))
    return OperandResolution(metric.id, None, tuple(choices), (note,))


def resolve_operands(request: AnalysisRequest, candidates: tuple[SelectedObservation, ...], *,
                     dependencies: tuple[MetricResult, ...] = ()) -> tuple[OperandResolution, ...]:
    """Resolve an already evidenced candidate set. Company membership is checked by the read adapter."""
    for metric_id in request.metric_ids:
        if metric_id not in METRIC_REGISTRY:
            raise ValueError(f"Unknown metric: {metric_id}.")
    if not request.allow_draft:
        return tuple(_failed(key, CalculationStatus.RESTRICTED, "draft_consent", "Explicit draft consent is required.")
                     for key in request.metric_ids)
    in_scope = tuple(sorted((
        candidate for candidate in candidates if candidate.citation.document_id in request.document_ids
        and (not request.extraction_run_ids or candidate.citation.extraction_run_id in request.extraction_run_ids)
        and (not request.record_ids or candidate.citation.financial_record_id in request.record_ids)
    ), key=lambda item: item.citation.financial_record_id))
    ids = [item.citation.financial_record_id for item in in_scope]
    if len(ids) != len(set(ids)):
        raise EvidenceLineageError("Candidate inventory repeats a persisted record ID.")
    if request.record_ids and set(request.record_ids) != set(ids):
        return tuple(_failed(key, CalculationStatus.MISSING_INPUT, "pinned_record_unavailable",
                             "A pinned record is missing or outside the selected sources.") for key in request.metric_ids)
    by_metric = {item.metric_id: item for item in dependencies}
    if len(by_metric) != len(dependencies):
        raise ValueError("Supply at most one result for each derived dependency.")
    return tuple(_metric_resolution(request, METRIC_REGISTRY[key], in_scope, by_metric) for key in request.metric_ids)


def _pages(fetch, continuation):
    cursor = None

    def key(value):
        return value if isinstance(value, int) else (value.validation_run_id, value.result_no)
    while True:
        page = fetch(cursor)
        yield from page.items
        next_cursor = continuation(page)
        if next_cursor is None:
            return
        if not page.items or cursor is not None and key(next_cursor) <= key(cursor):
            raise EvidenceLineageError("Evidence pagination did not advance.")
        cursor = next_cursor


def _candidate_ids(request, factory, documents):
    if request.record_ids:
        return request.record_ids
    accounts = {operand.account_code for key in request.metric_ids for operand in METRIC_REGISTRY[key].operands
                if operand.account_code is not None and METRIC_REGISTRY[key].support is not TaxonomySupport.UNSUPPORTED}
    ids, seen = set(), set()
    for document_id in documents:
        for account in sorted(accounts):
            filters = FinancialFilters(company_id=request.company_id, document_id=document_id, account_code=account,
                                       statement_type=ACCOUNTS_BY_CODE[account].statement_type)
            for item in _pages(lambda cursor: query_financial_records(session_factory=factory, filters=filters,
                                                                     after_id=cursor), lambda page: page.next_after_id):
                if item.record.id in seen:
                    raise EvidenceLineageError("Financial candidate pagination repeated a record.")
                seen.add(item.record.id)
                if not request.extraction_run_ids or item.record.extraction_run_id in request.extraction_run_ids:
                    ids.add(item.record.id)
    return tuple(sorted(ids))


def _restriction(raw):
    evidence = []
    for item in raw["evidence"]:
        fields = {**item, "target": ValidationTarget(**item["target"])}
        if fields.get("bbox") is not None:
            fields["bbox"] = tuple(fields["bbox"])
        evidence.append(ValidationEvidence(**fields))
    return UseRestriction(ValidationTarget(**raw["target"]), raw["finding_id"], tuple(raw["uses"]),
                          raw["reason"], tuple(evidence))


def _observation(read, citation, producer, findings, source_identity=None):
    record = read.record
    if (citation.financial_record_id, citation.version_no, citation.cell_id, citation.document_id) != (
        record.id, record.version_no, record.cell_id, read.document_id,
    ) or (producer.financial_record_id, producer.version_no, producer.observation.validation_run_id,
          producer.observation.result_no, producer.input.input_ordinal, producer.input.extraction_run_id) != (
        record.id, record.version_no, record.validation_run_id, record.producing_result_no,
        record.validation_input_ordinal, record.extraction_run_id,
    ):
        raise EvidenceLineageError("Pinned candidate differs from its citation or original producer.")
    review = producer.observation.payload["review"]
    checks = review["validation"]["checks"]
    blocked = tuple(sorted({
        use for check in checks if check["outcome"] not in ("passed", "not_applicable")
        for use in check["policy"]["blocks"]
    }))
    period = ReportingPeriod(
        kind=PeriodKind(record.period_kind) if record.period_kind is not None else None,
        start=record.period_start, end=record.period_end, column_context=record.column_context,
        instant_role=PeriodSemantics(record.instant_role) if record.instant_role is not None else None,
    )
    metric_kind = MetricKind(record.metric_kind) if record.metric_kind is not None else None
    value = FinancialValue(
        reported_amount=record.reported_amount, reported_scale=record.reported_scale, metric_kind=metric_kind,
        currency_code=record.currency_code, currency_verified=record.currency_verified, reported_unit=record.reported_unit,
        unit_multiplier=record.unit_multiplier, normalized_amount=record.normalized_amount, normalized_unit=record.normalized_unit,
        units_verified=record.units_verified, normalization_convention_version=record.normalization_convention_version,
    )
    return SelectedObservation(
        citation, ValidationProducerRef(record.validation_input_ordinal, record.extraction_run_id, record.cell_id,
                                       record.producing_result_no, record.validation_run_id),
        record.account_code, value,
        FinancialDimensions(period, record.fiscal_status, record.scope, record.interpretation["reporting_entity"],
                            value.currency_code, value.normalized_unit, metric_kind),
        tuple(review["blockers"]), tuple(_restriction(item) for item in review["use_restrictions"]),
        findings, record.review_status, blocked, read.statement_type, source_identity,
    )


def load_financial_inputs(request: AnalysisRequest, *, session_factory, related_findings=None):
    """Detach current candidates or exact historical pins and their producer evidence."""
    documents = request.document_ids
    if request.company_id is not None:
        with open_session(session_factory) as session:
            links = CompanyDocumentRepository(session)
            documents = tuple(document for document in documents if links.get(request.company_id, document) is not None)
    options = {"session_factory": session_factory}
    observations = []
    for record_id in _candidate_ids(request, session_factory, documents):
        read = get_financial_record(record_id, **options)
        if read is None or read.document_id not in documents or (
            request.extraction_run_ids and read.record.extraction_run_id not in request.extraction_run_ids
        ):
            if request.record_ids:
                continue
            raise EvidenceLineageError("A current candidate could not be pinned within the selected sources.")
        source = get_financial_source(record_id, **options)
        producer = get_validation_producer(record_id, **options)
        if source is None or producer is None or source.cell_identity != producer.source_cell:
            raise EvidenceLineageError("Pinned candidate source or producer evidence is unavailable.")
        record = read.record
        filters = FindingFilters(validation_run_id=record.validation_run_id, cell_id=record.cell_id,
                                 extraction_run_id=record.extraction_run_id)
        findings = tuple(_pages(lambda cursor: query_validation_findings(**options, filters=filters, after=cursor),
                                lambda page: page.next_cursor))
        if related_findings is not None:
            related_findings.extend(findings)
        references = tuple(FindingReference(item.result.validation_run_id, item.result.result_no) for item in findings)
        observations.append(_observation(read, source.citation, producer, references, source.cell_identity))
    return tuple(observations)


def resolve_financial_inputs(request: AnalysisRequest, *, session_factory,
                             dependencies: tuple[MetricResult, ...] = ()) -> tuple[OperandResolution, ...]:
    """Page current candidates or load exact historical pins, then resolve from detached evidence."""
    if not request.allow_draft or any(key not in METRIC_REGISTRY for key in request.metric_ids):
        return resolve_operands(request, ())
    return resolve_operands(request, load_financial_inputs(request, session_factory=session_factory),
                            dependencies=dependencies)
