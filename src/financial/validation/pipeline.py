"""Validate one or more financial extraction results and retain their source lineage."""

import argparse
import json
import subprocess
import sys
from collections import Counter, defaultdict
from collections.abc import Mapping, Sequence
from dataclasses import asdict, dataclass, field, replace
from hashlib import sha256
from pathlib import Path
from time import perf_counter
from typing import Literal

from src.financial.period_resolver import parse_reporting_date
from src.financial.pipeline import FinancialPipelineResult, _json_ready, _validate_extraction, extract_financial_document
from src.financial.record_extractor import AssembledRecord
from src.financial.validation.account_context import AccountContextDecision, AccountContextEvidence, verify_account_context
from src.financial.validation.approval import ApprovalDecision, CompanyBinding, UseRestriction, _assess_review
from src.financial.validation.comparative_analysis import ComparativeAnalysis, ComparativeInput, RevisionEvidence, analyze_comparatives
from src.financial.validation.currency_units import CurrencyUnitResolution, UnitDeclaration, collect_unit_declarations, observation_target, resolve_currency_units
from src.financial.validation.entity_scope import EntityScopeDecision, EntityScopeEvidence, collect_entity_scope_evidence, resolve_entity_scope
from src.financial.validation.fiscal_periods import FiscalDeclaration, FiscalPeriodDecision, collect_fiscal_columns, collect_fiscal_declarations, verify_fiscal_period
from src.financial.validation.models import ValidationEvidence, ValidationTarget
from src.financial.validation.normalizer import NormalizationDecision, normalize_financial_value
from src.financial.validation.reconciliation import ReconciliationResult, ReviewedLayout, index_reconciliations, reconcile
from src.financial.validation.source_layout import collect_source_layouts

SCHEMA_VERSION = 1
Status = Literal["completed", "completed_with_unresolved", "no_observations", "partial",
                 "financial_extraction_failed", "validation_failed"]
_STAGES = ("source_integrity", "currency_units", "entity_scope", "fiscal_periods", "normalization",
           "comparative_analysis", "reconciliation", "account_context", "approval_readiness")
_OUTCOMES = ("passed", "failed", "unresolved", "not_applicable", "not_evaluated")


@dataclass(frozen=True)
class DocumentEvidence:
    """Explicit replacements for automatic evidence collections for a single report."""

    currency_units: tuple[UnitDeclaration, ...] | None = None
    entity_scope: tuple[EntityScopeEvidence, ...] | None = None
    fiscal_periods: tuple[FiscalDeclaration, ...] | None = None


@dataclass(frozen=True)
class ValidationInputs:
    documents: Mapping[str, DocumentEvidence] = field(default_factory=dict)
    account_context: Mapping[ValidationTarget, tuple[AccountContextEvidence, ...]] = field(default_factory=dict)
    company_bindings: Mapping[ValidationTarget, CompanyBinding] = field(default_factory=dict)
    layouts: tuple[ReviewedLayout, ...] | None = None
    revisions: tuple[RevisionEvidence, ...] = ()
    use_restrictions: tuple[UseRestriction, ...] = ()
    comparison_labels: Mapping[str, str] = field(default_factory=dict)


@dataclass(frozen=True)
class StageResult:
    name: str
    status: Literal["completed", "failed", "skipped"]
    seconds: float
    reason: str | None = None


@dataclass(frozen=True)
class PipelineError:
    stage: str
    exception_type: str
    message: str
    source: str | None = None


@dataclass(frozen=True)
class ObservationValidation:
    target: ValidationTarget
    currency_units: CurrencyUnitResolution | None
    fiscal_period: FiscalPeriodDecision | None
    normalization: NormalizationDecision | None
    account_context: AccountContextDecision | None
    review: ApprovalDecision | None


@dataclass(frozen=True)
class PipelineMetrics:
    documents_received: int
    documents_assessed: int
    observations: int
    observations_reviewed: int
    observations_with_validation_blockers: int
    observations_with_readiness_blockers: int
    normalized: int
    verified_periods: int
    exclusions: int
    validation_outcomes: dict[str, int]
    validation_issues: dict[str, int]
    validation_blockers: dict[str, int]
    readiness_blockers: dict[str, int]
    comparative_groups: int
    comparative_pairs: int
    comparative_discrepancies: int
    reconciliation_outcomes: dict[str, int]
    review_outcomes: dict[str, int]
    approved: int
    ingestion_seconds: float
    extraction_seconds: float
    validation_seconds: float
    total_seconds: float

    @property
    def validation_blocking_occurrences(self) -> int:
        return sum(self.validation_blockers.values())

    @property
    def readiness_blocking_occurrences(self) -> int:
        return sum(self.readiness_blockers.values())


@dataclass(frozen=True)
class ValidationPipelineResult:
    status: Status
    documents: tuple[FinancialPipelineResult, ...]
    observations: tuple[ObservationValidation, ...]
    entities: tuple[EntityScopeDecision, ...]
    comparatives: ComparativeAnalysis | None
    comparison_status: Literal["single_document", "multi_document", "not_evaluated"]
    reconciliations: tuple[ReconciliationResult, ...] | None
    stages: tuple[StageResult, ...]
    warnings: tuple[str, ...]
    errors: tuple[PipelineError, ...]
    metrics: PipelineMetrics
    comparative_inputs: tuple[ComparativeInput, ...] | None = field(default=None, repr=False, compare=False)
    submitted_evidence: dict | None = field(default=None, repr=False, compare=False)
    evaluated_evidence: dict | None = field(default=None, repr=False, compare=False)

    def to_dict(self) -> dict:
        """Keep one original extraction payload per source and reference its cells."""
        rows = []
        for record in self.observations:
            row = asdict(record)
            if row["review"] is not None:
                del row["review"]["original"]
            rows.append(row)
        return _json_ready({
            "schema_version": SCHEMA_VERSION, "status": self.status,
            "documents": [doc.to_dict() for doc in self.documents], "observations": rows,
            "entities": [asdict(item) for item in self.entities],
            "comparatives": asdict(self.comparatives) if self.comparatives is not None else None,
            "comparison_status": self.comparison_status,
            "reconciliations": [asdict(item) for item in self.reconciliations] if self.reconciliations is not None else None,
            "stages": [asdict(item) for item in self.stages], "warnings": self.warnings,
            "errors": [asdict(item) for item in self.errors],
            "metrics": asdict(self.metrics) | {
                "distinct_validation_issue_types": len(self.metrics.validation_issues),
                "validation_blocking_occurrences": self.metrics.validation_blocking_occurrences,
                "readiness_blocking_occurrences": self.metrics.readiness_blocking_occurrences,
            },
        })


def _source_rows(documents: tuple[FinancialPipelineResult, ...]) -> dict[ValidationTarget, AssembledRecord]:
    records = {}
    seen = set()
    for doc in documents:
        if doc.ingestion is None or doc.financial is None:
            continue
        if doc.document_id is None or doc.document_id in seen:
            raise ValueError("Expected a unique content identity for each supplied source report.")
        seen.add(doc.document_id)
        _validate_extraction(doc.financial, doc.ingestion)
        groups = {group.statement_set_key for group in doc.ingestion.statement_sets}
        slots = {
            (statement.statement_set_key, statement.statement_id, block.block_id, row.row_id, cell.column_id):
            (block.source_page, cell)
            for statement in doc.ingestion.financial_statements
            for block in statement.blocks for row in block.rows for cell in row.cells
        }
        for record in doc.financial.records:
            observation = record.observation
            target = observation_target(observation)
            if target.document_id != doc.document_id or not target.statement_set_key or target.statement_set_key not in groups:
                raise ValueError("A source observation is outside the supplied document or statement set.")
            if target in records:
                raise ValueError("Duplicate source observation in extraction data.")
            key = (target.statement_set_key, target.statement_id, target.block_id, target.row_id, target.column_id)
            if slots.get(key) != (observation.source.page_number, observation.source.cell):
                raise ValueError("Source observation is inconsistent with its original physical cell.")
            records[target] = record
    return records


def _scope_evidence(target, record):
    scope_target = ValidationTarget(target.document_id, target.statement_set_key)
    return tuple(ValidationEvidence(
        scope_target, "scope", "explicit_source" if item.strength == "direct" else "source_context",
        item.kind, item.text, item.page_number, claim=item.scope,
    ) for item in record.scope_evidence)


def _restrictions(analysis, inputs, batch, accounting):
    restrictions = defaultdict(list)
    explicit = tuple(dict.fromkeys(inputs.use_restrictions))
    reviewed_comparisons = {(item.target, item.finding_id) for item in explicit if "comparison" in item.uses}
    for group in analysis.groups:
        for pair in group.comparisons:
            if pair.relationship != "cross_report_discrepancy":
                continue
            label = inputs.comparison_labels.get(pair.finding_id, pair.finding_id)
            proof = tuple(ValidationEvidence(
                member.target, "comparative", "explicit_source", "comparative_value",
                f"{member.label} | {member.raw}", member.page, member.bbox,
            ) for member in (pair.left, pair.right))
            for member in (pair.left, pair.right):
                if (member.target, label) not in reviewed_comparisons:
                    restrictions[member.target].append(UseRestriction(
                        member.target, label, ("comparison",),
                        "Resolve the cross-report discrepancy before comparing or choosing an authoritative representation.",
                        proof,
                    ))
    for item in explicit:
        restrictions[item.target].append(item)
    for linked in batch:
        observation = linked.observation
        target = observation_target(observation)
        if (observation.canonical_account_code == "current_loans_receivable" and observation.source.note_reference
                and "conflicting_subsidiary_disclosures" in linked.identity.review_reasons):
            proof = tuple(entry.source for entry in linked.identity.contextual_evidence
                          if entry.source.method in {"no_subsidiaries", "subsidiary_lending"})
            if any("disclosure_analysis" in item.uses and item.evidence == proof for item in restrictions[target]):
                continue
            restrictions[target].append(UseRestriction(
                target, "subsidiary_lending_disclosure_conflict", ("disclosure_analysis",),
                "Clarify counterparty and subsidiary lending before disclosure-dependent interpretation.", proof,
            ))
    for finding in accounting:
        if finding.outcome != "within_tolerance" or not finding.residual:
            continue
        for target in finding.participants:
            if not any(not item.uses and item.evidence == finding.evidence for item in restrictions[target]):
                restrictions[target].append(UseRestriction(
                    target, finding.finding_id, (), "Retain the residual and source-supported rounding evidence.",
                    finding.evidence,
                ))
    return restrictions


def _run(documents, inputs, started, upstream_errors=(), *, fresh=False):
    evaluated = {"documents": {}, "layouts": None}
    submitted = _json_ready({
        "documents": {key: asdict(value) for key, value in inputs.documents.items()},
        "account_context": [{"target": asdict(key), "evidence": [asdict(item) for item in value]}
                            for key, value in sorted(inputs.account_context.items(), key=lambda entry: repr(entry[0]))],
        "company_bindings": [{"target": asdict(key), "binding": asdict(value)}
                             for key, value in sorted(inputs.company_bindings.items(), key=lambda entry: repr(entry[0]))],
        "layouts": None if inputs.layouts is None else [asdict(item) for item in inputs.layouts],
        "revisions": [asdict(item) for item in inputs.revisions],
        "use_restrictions": [asdict(item) for item in inputs.use_restrictions],
        "comparison_labels": dict(inputs.comparison_labels),
    })
    validation_started = perf_counter()
    errors = list(upstream_errors)
    warnings = []
    available = []
    for doc in documents:
        if doc.status in {"ingestion_failed", "financial_extraction_failed"}:
            errors.extend(PipelineError("financial_extraction", entry.exception_type or entry.code,
                                        entry.message, str(doc.source_path)) for entry in doc.pipeline_errors)
            if not doc.pipeline_errors:
                errors.append(PipelineError("financial_extraction", doc.status, doc.status, str(doc.source_path)))
        else:
            available.append(doc)
            if doc.status == "partial":
                errors.append(PipelineError("financial_extraction", "partial", "Extraction returned partial source data.",
                                            str(doc.source_path)))
        if doc.metrics.warning_count:
            warnings.append(f"{doc.source_path.name}: {doc.metrics.warning_count} upstream warning occurrences")
    stages = []
    stage_failed = False
    has_rows = False

    def stage(name, operation):
        nonlocal stage_failed
        if stage_failed or (name != "source_integrity" and not has_rows):
            reason = "prerequisite_unavailable" if stage_failed or errors else "no_observations"
            stages.append(StageResult(name, "skipped", 0, reason))
            return None
        before = perf_counter()
        try:
            result = operation()
        except Exception as exc:
            errors.append(PipelineError(name, type(exc).__name__, str(exc)))
            stages.append(StageResult(name, "failed", perf_counter() - before, "execution_error"))
            stage_failed = True
            return None
        stages.append(StageResult(name, "completed", perf_counter() - before))
        return result

    records = stage("source_integrity", lambda: _source_rows(tuple(available))) or {}
    has_rows = bool(records)
    by_doc = {doc.document_id: doc for doc in available if doc.financial and doc.observations}
    members = defaultdict(list)
    for target, record in records.items():
        members[target.document_id, target.statement_set_key].append(record.observation)

    def currencies():
        output = {}
        for key, doc in by_doc.items():
            override = inputs.documents.get(key, DocumentEvidence()).currency_units
            declarations = collect_unit_declarations(doc.ingestion) if override is None else override
            evaluated["documents"].setdefault(key, {})["currency_units"] = {
                "selection": "automatic" if override is None else "explicit",
                "declarations": [asdict(item) for item in declarations],
            }
            output.update((observation_target(obs), resolve_currency_units(obs, declarations)) for obs in doc.observations)
        return output

    def resolve_entities():
        output = {}
        for key, doc in by_doc.items():
            override = inputs.documents.get(key, DocumentEvidence()).entity_scope
            declarations = collect_entity_scope_evidence(doc.ingestion) if override is None else override
            evaluated["documents"].setdefault(key, {})["entity_scope"] = {
                "selection": "automatic" if override is None else "explicit",
                "declarations": [asdict(item) for item in declarations],
            }
            for group in doc.ingestion.statement_sets:
                if (key, group.statement_set_key) in members:
                    output[key, group.statement_set_key] = resolve_entity_scope(
                        key, group, declarations, tuple(members[key, group.statement_set_key]),
                    )
        return output

    def fiscal_periods():
        output = {}
        for key, doc in by_doc.items():
            columns = collect_fiscal_columns(doc.ingestion)
            override = inputs.documents.get(key, DocumentEvidence()).fiscal_periods
            declarations = collect_fiscal_declarations(doc.ingestion) if override is None else override
            evaluated["documents"].setdefault(key, {})["fiscal_periods"] = {
                "selection": "automatic" if override is None else "explicit",
                "declarations": [asdict(item) for item in declarations],
            }
            for obs in doc.observations:
                target = observation_target(obs)
                # Columns come from this same ingestion result before any database IDs are assigned.
                column = columns.get(replace(target, row_id=None, ingestion_run_id=None))
                output[target] = verify_fiscal_period(obs, column, declarations)
        return output

    currency = stage("currency_units", currencies) or {}
    entity = stage("entity_scope", resolve_entities) or {}
    fiscal = stage("fiscal_periods", fiscal_periods) or {}
    normalized = stage("normalization", lambda: {
        target: normalize_financial_value(record.observation, currency[target]) for target, record in records.items()
    }) or {}

    batch = ()
    def comparisons():
        nonlocal batch
        ends = {(key, group.statement_set_key): parse_reporting_date(group.period_end or "")
                for key, doc in by_doc.items() for group in doc.ingestion.statement_sets}
        batch = tuple(ComparativeInput(
            record.observation, entity[target.document_id, target.statement_set_key],
            fiscal[target], normalized[target], ends[target.document_id, target.statement_set_key],
        ) for target, record in records.items())
        return analyze_comparatives(batch, revisions=inputs.revisions)

    def reconciliations():
        layouts = inputs.layouts
        if layouts is None:
            scoped = defaultdict(list)
            for item in batch:
                scoped[item.observation.source.document_id].append(item)
            layouts = tuple(layout for key, doc in by_doc.items() for layout in collect_source_layouts(
                tuple(scoped[key]), {page.page_number: page.text for page in doc.ingestion.document.pages},
            ))
        evaluated["layouts"] = [asdict(item) for item in layouts]
        return reconcile(batch, layouts=layouts)

    comparative = stage("comparative_analysis", comparisons)
    accounting = stage("reconciliation", reconciliations)
    context = stage("account_context", lambda: {
        target: verify_account_context(record.observation, record.mapping, inputs.account_context.get(target, ()))
        for target, record in records.items()
    }) or {}

    def reviews():
        applicable = index_reconciliations(batch, accounting)
        restrictions = _restrictions(comparative, inputs, batch, accounting)
        output = {}
        for target, record in records.items():
            decision = _assess_review(
                record.observation, context[target], currency_units=currency[target],
                entity_scope=entity[target.document_id, target.statement_set_key], fiscal_period=fiscal[target],
                normalization=normalized[target], reconciliation=applicable[target],
                company_binding=inputs.company_bindings.get(target), restrictions=tuple(restrictions[target]),
                evidence=_scope_evidence(target, record),
            )
            if errors:
                decision = replace(decision, outcome="withheld", blockers=(*decision.blockers, "pipeline.partial_execution"))
            output[target] = decision
        return output

    review = stage("approval_readiness", reviews) or {}
    rows = tuple(ObservationValidation(target, currency.get(target), fiscal.get(target), normalized.get(target),
                                      context.get(target), review.get(target)) for target in records)
    if stage_failed:
        status = "partial" if rows and any((currency, entity, fiscal, normalized)) else "validation_failed"
    elif errors:
        status = "partial" if available else "financial_extraction_failed"
    elif not rows:
        status = "no_observations"
    elif any(decision.blockers or any(item.uses for item in decision.use_restrictions) for decision in review.values()):
        status = "completed_with_unresolved"
    else:
        status = "completed"

    decisions = tuple(review.values())
    checks = [check for decision in decisions for check in decision.validation.checks]
    pairs = [pair for group in comparative.groups for pair in group.comparisons] if comparative else []
    upstream_ingest = sum(doc.metrics.ingestion_seconds for doc in documents) if fresh else 0
    upstream_extract = sum(doc.metrics.financial_extraction_seconds for doc in documents) if fresh else 0
    outcomes = dict.fromkeys(_OUTCOMES, 0) | dict(Counter(check.outcome for check in checks))
    metrics = PipelineMetrics(
        len(documents) + len(upstream_errors), len(by_doc) if records else 0, len(rows), len(decisions),
        sum(any(check.blocked_uses for check in item.validation.checks) for item in decisions),
        sum(bool(item.blockers) for item in decisions),
        sum(item.status == "normalized" for item in normalized.values()),
        sum(item.status == "verified" for item in fiscal.values()),
        sum(doc.financial.summary.excluded for doc in documents if doc.financial),
        outcomes,
        dict(Counter(check.policy.rule_id for check in checks if check.severity != "informational")),
        dict(Counter(check.policy.rule_id for check in checks if check.blocked_uses)),
        dict(Counter(blocker for item in decisions for blocker in item.blockers)),
        len(comparative.groups) if comparative else 0, len(pairs),
        sum(pair.relationship == "cross_report_discrepancy" for pair in pairs),
        dict(Counter(item.outcome for item in accounting or ())),
        dict(Counter(item.outcome for item in decisions)),
        sum(item.interpretation.review_status == "approved" for item in decisions),
        upstream_ingest, upstream_extract, perf_counter() - validation_started, perf_counter() - started,
    )
    comparison_status = ("not_evaluated" if comparative is None else
                         "single_document" if len(by_doc) == 1 else "multi_document")
    return ValidationPipelineResult(
        status, documents, rows, tuple(entity.values()), comparative, comparison_status,
        accounting, tuple(stages), tuple(warnings), tuple(errors), metrics, batch, submitted, _json_ready(evaluated),
    )


def validate_financial_results(
    results: Sequence[FinancialPipelineResult], *, evidence: ValidationInputs | None = None,
) -> ValidationPipelineResult:
    """Validate already assembled results without reopening or extracting PDFs."""
    if not results:
        raise ValueError("Supply at least one financial extraction result.")
    return _run(tuple(results), evidence or ValidationInputs(), perf_counter())


def validate_pdfs(
    paths: str | Path | Sequence[str | Path], *, evidence: ValidationInputs | None = None,
) -> ValidationPipelineResult:
    """Extract supplied PDFs once and validate the results as a single batch."""
    if isinstance(paths, (str, Path)):
        paths = (paths,)
    if not paths:
        raise ValueError("Supply at least one PDF path.")
    started = perf_counter()
    results, errors = [], []
    for path in paths:
        try:
            results.append(extract_financial_document(path))
        except Exception as exc:
            errors.append(PipelineError("financial_extraction", type(exc).__name__, str(exc), str(path)))
    return _run(tuple(results), evidence or ValidationInputs(), started, tuple(errors), fresh=True)


def _save(result: ValidationPipelineResult, payload: str) -> Path:
    root = Path(__file__).resolve().parents[3]
    directory = root / "data" / "processed" / "validation"
    ids = tuple((doc.document_id, str(doc.source_path) if doc.document_id is None else None) for doc in result.documents)
    name = sha256(repr((ids, tuple(error.source for error in result.errors))).encode()).hexdigest()[:16]
    target = directory / f"validation-{name}.json"
    if not target.resolve().is_relative_to(directory) or subprocess.run(
        ["git", "check-ignore", "-q", "--", str(target)], cwd=root, check=False,
    ).returncode != 0:
        raise OSError(f"Expected Git-ignored validation directory: {target}")
    directory.mkdir(parents=True, exist_ok=True)
    target.write_text(payload + "\n", encoding="utf-8")
    return target


def main(argv: Sequence[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("pdf", type=Path, nargs="+")
    parser.add_argument("--save", action="store_true", help="Save JSON under data/processed/validation/")
    args = parser.parse_args(argv)
    result = validate_pdfs(args.pdf)
    try:
        payload = json.dumps(result.to_dict(), ensure_ascii=True, indent=2, allow_nan=False)
        if args.save:
            print(f"Saved {_save(result, payload)}", file=sys.stderr)
        else:
            print(payload)
    except (OSError, TypeError, ValueError) as exc:
        print(f"Could not write validation output: {exc}", file=sys.stderr)
        return 4
    metrics = result.metrics
    print(f"{result.status} | {metrics.documents_assessed}/{metrics.documents_received} documents | "
          f"{metrics.observations} observations | {metrics.normalized} normalized | "
          f"{metrics.verified_periods} verified periods | {metrics.comparative_discrepancies} comparative discrepancies | "
          f"reconciliation {metrics.reconciliation_outcomes} | {sum(metrics.validation_blockers.values())} validation blockers | "
          f"{sum(metrics.readiness_blockers.values())} readiness blockers | {metrics.approved} approved | "
          f"{len(result.warnings)} warnings | {len(result.errors)} errors | {metrics.total_seconds:.3f}s", file=sys.stderr)
    return {"financial_extraction_failed": 1, "partial": 3, "validation_failed": 5}.get(result.status, 0)


if __name__ == "__main__":
    raise SystemExit(main())
