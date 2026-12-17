"""Group source-linked financial observations without selecting a surviving record."""

import json
import re
from collections import defaultdict
from dataclasses import asdict, dataclass, replace
from datetime import date
from decimal import Context, Decimal, MAX_EMAX, MIN_EMIN, ROUND_HALF_EVEN
from hashlib import sha256
from itertools import combinations
from typing import Literal

from src.financial.models import FinancialObservation
from src.financial.taxonomy import ACCOUNTS_BY_CODE, MetricKind, PeriodKind, PeriodSemantics
from src.financial.validation.currency_units import observation_target
from src.financial.validation.entity_scope import EntityScopeDecision
from src.financial.validation.fiscal_periods import FiscalPeriodDecision
from src.financial.validation.models import ValidationEvidence, ValidationTarget
from src.financial.validation.normalizer import NormalizationDecision

# These canonical lines both report total closing cash equivalents. Components
# and borrowing roll-forwards retain their own account and disclosure dimensions.
_EQUIVALENT_PRESENTATIONS = {"cf_cash_breakdown_closing": "cf_closing_cash"}
_RELATIVE_PRECISION = 34


@dataclass(frozen=True)
class ComparativeInput:
    observation: FinancialObservation
    identity: EntityScopeDecision
    fiscal: FiscalPeriodDecision
    normalization: NormalizationDecision
    source_reporting_end: date | None = None
    dimensions: tuple[tuple[str, str], ...] = ()
    published_on: date | None = None


@dataclass(frozen=True)
class EconomicKey:
    entity: str
    scope: str
    statement: str
    account: str
    category: str
    line_kind: str
    period_kind: PeriodKind
    start: date | None
    end: date
    semantics: PeriodSemantics
    metric: MetricKind
    currency: str | None
    unit: str
    dimensions: tuple[tuple[str, str], ...] = ()


@dataclass(frozen=True)
class ComparativeValue:
    target: ValidationTarget
    page: int
    bbox: tuple[float, float, float, float]
    label: str
    raw: str
    reported: Decimal
    scale: int
    amount: Decimal
    factor: Decimal
    unit: str
    displayed_increment: Decimal
    source_account: str
    presentation: str
    designation: str | None
    source_reporting_end: date | None
    published_on: date | None


@dataclass(frozen=True)
class Comparability:
    target: ValidationTarget
    key: EconomicKey | None
    value: ComparativeValue | None
    reasons: tuple[str, ...] = ()


@dataclass(frozen=True)
class RevisionEvidence:
    """An explicitly sourced, already-associated revision declaration."""

    original: ValidationTarget
    revision: ValidationTarget
    kind: Literal["restatement", "revision"]
    source: ValidationEvidence


@dataclass(frozen=True)
class Comparison:
    finding_id: str
    left: ComparativeValue
    right: ComparativeValue
    relationship: str
    comparable: bool
    absolute_difference: Decimal | None = None
    relative_difference: Decimal | None = None
    possible_display_rounding: bool = False
    review_reasons: tuple[str, ...] = ()
    evidence: tuple[ValidationEvidence, ...] = ()


@dataclass(frozen=True)
class CandidateGroup:
    finding_id: str
    key: EconomicKey
    members: tuple[ComparativeValue, ...]
    comparisons: tuple[Comparison, ...]


@dataclass(frozen=True)
class ReclassificationCandidate:
    finding_id: str
    groups: tuple[str, str]
    comparisons: tuple[str, str]
    targets: tuple[ValidationTarget, ...]
    method: Literal["reciprocal_values", "offsetting_maturity_buckets"]
    reason: str


@dataclass(frozen=True)
class ComparativeAnalysis:
    groups: tuple[CandidateGroup, ...]
    withheld: tuple[Comparability, ...]
    repeated_references: tuple[tuple[ValidationTarget, int], ...]
    reclassifications: tuple[ReclassificationCandidate, ...]


def assess_comparability(item: ComparativeInput) -> Comparability:
    """Use verified dimensions and retain the original disclosure context."""
    observation, identity, fiscal, normalized = item.observation, item.identity, item.fiscal, item.normalization
    target = observation_target(observation)
    account = ACCOUNTS_BY_CODE.get(observation.canonical_account_code or "")
    value, trace, period = normalized.value, normalized.trace, fiscal.period
    cell = observation.source.cell
    reasons = []
    if (target not in identity.affected_observations or
            (identity.target.document_id, identity.target.statement_set_key) != (target.document_id, target.statement_set_key)
            or identity.ingestion_scope != observation.reporting_scope):
        reasons.append("identity_evidence_mismatch")
    if (identity.entity_status != "verified" or not identity.legal_company_name or
            not (identity.corporate_identity_number or observation.reporting_company_id)):
        reasons.append("stable_reporting_entity_unverified")
    if identity.scope_status != "verified" or identity.resolved_scope not in {"standalone", "consolidated"}:
        reasons.append("scope_unverified")
    if (fiscal.target != target or fiscal.original != observation.period or fiscal.status != "verified"
            or period.kind is None or period.end is None or period.kind is PeriodKind.INTERVAL and period.start is None):
        reasons.append("period_incomplete_or_unverified")
    if (observation.mapping_status != "mapped" or observation.ambiguity_indicators or account is None
            or account.statement_type != observation.statement_type or account.metric_kind != observation.value.metric_kind):
        reasons.append("account_definition_or_context_ambiguous")
    elif (period.kind != account.period_semantics.kind or period.kind == PeriodKind.INSTANT
          and period.instant_role != account.period_semantics):
        reasons.append("period_semantics_conflict")
    if (normalized.target != target or normalized.raw_value != cell.raw_text or normalized.status != "normalized"
            or not value or not trace or value.metric_kind != observation.value.metric_kind
            or value.normalized_amount is None or not value.normalized_unit or not value.units_verified
            or not trace.unit_evidence or not trace.convention_evidence or not trace.factor.is_finite()
            or trace.factor <= 0 or not trace.displayed_increment.is_finite() or trace.displayed_increment <= 0
            or value.reported_amount is None or value.reported_scale is None
            or observation.value.reported_amount is None
            or value.reported_amount.as_tuple() != observation.value.reported_amount.as_tuple()
            or value.reported_scale != observation.value.reported_scale
            or value.metric_kind in {MetricKind.MONETARY, MetricKind.PER_SHARE}
            and not (value.currency_verified and value.currency_code)):
        reasons.append("normalization_unverified_or_mismatched")
    if not (cell.eligibility and cell.eligibility.eligible and cell.bbox and cell.raw_text
            and observation.original_account_label):
        reasons.append("source_evidence_incomplete")
    if len(dict(item.dimensions)) != len(item.dimensions) or any(not k.strip() or not v.strip()
                                                                for k, v in item.dimensions):
        reasons.append("disclosure_dimensions_ambiguous")
    if reasons:
        return Comparability(target, None, None, tuple(reasons))

    economic = ACCOUNTS_BY_CODE[_EQUIVALENT_PRESENTATIONS.get(account.code, account.code)]
    entity = (f"cin:{identity.corporate_identity_number}" if identity.corporate_identity_number
              else f"company:{observation.reporting_company_id}")
    key = EconomicKey(entity, identity.resolved_scope, economic.statement_type, economic.code,
                      economic.category, economic.line_kind, period.kind, period.start, period.end,
                      economic.period_semantics, value.metric_kind, value.currency_code,
                      value.normalized_unit, tuple(sorted(item.dimensions)))
    member = ComparativeValue(target, observation.source.page_number, cell.bbox, observation.original_account_label,
                              cell.raw_text, value.reported_amount, value.reported_scale, value.normalized_amount,
                              trace.factor, value.normalized_unit, trace.displayed_increment, account.code,
                              account.category, period.column_context, item.source_reporting_end, item.published_on)
    return Comparability(target, key, member)


def _identifier(kind: str, *fields) -> str:
    payload = json.dumps(fields, sort_keys=True, default=str, ensure_ascii=False, separators=(",", ":"))
    return f"{kind}-{sha256(payload.encode('utf-8')).hexdigest()}"


def _target_order(target: ValidationTarget) -> tuple[str, ...]:
    return tuple(str(value) if value is not None else "" for value in asdict(target).values())


def _member_order(member: ComparativeValue) -> tuple:
    return member.published_on or member.source_reporting_end or date.min, _target_order(member.target)


def compare_observations(
    left: Comparability, right: Comparability, *, revisions: tuple[RevisionEvidence, ...] = (),
    ambiguous: bool = False,
) -> Comparison:
    """Compare a proposed pair after identity, granularity and period checks."""
    if left.value is None or right.value is None:
        raise ValueError("A numerical comparison requires two eligible candidates.")
    first, second = sorted((left.value, right.value), key=_member_order)
    finding_id = _identifier("pair", asdict(first.target), asdict(second.target))
    if left.target == right.target:
        return Comparison(finding_id, first, second, "repeated_source_reference", False)
    if left.key != right.key:
        return Comparison(finding_id, first, second, "incompatible_reporting_context", False,
                          review_reasons=("economic_dimensions_differ",))
    same_document = first.target.document_id == second.target.document_id
    if ambiguous or same_document and first.target.statement_set_key != second.target.statement_set_key:
        return Comparison(finding_id, first, second, "ambiguous_economic_equivalence", False,
                          review_reasons=("duplicate_granularity_or_statement_set_requires_review",))

    # Size subtraction for both coefficients at their finer common exponent.
    high = max(first.amount.adjusted(), second.amount.adjusted(), first.displayed_increment.adjusted(),
               second.displayed_increment.adjusted())
    low = min(v.as_tuple().exponent for v in (first.amount, second.amount, first.displayed_increment,
                                             second.displayed_increment))
    exact = Context(prec=max(1, high - low + 4), Emax=MAX_EMAX, Emin=MIN_EMIN)
    delta = exact.subtract(second.amount, first.amount).copy_abs()
    relative_context = Context(prec=_RELATIVE_PRECISION, rounding=ROUND_HALF_EVEN, Emax=MAX_EMAX, Emin=MIN_EMIN)
    relative = relative_context.divide(delta, first.amount.copy_abs()) if first.amount else None
    display_limit = exact.divide(exact.add(first.displayed_increment, second.displayed_increment), Decimal(2))
    between_reports = not same_document
    different_presentation = first.presentation != second.presentation
    declarations = tuple(item for item in revisions if (item.original, item.revision) == (first.target, second.target)
                         and item.source.basis == "explicit_source" and item.source.page_number is not None
                         and item.source.target.document_id == second.target.document_id
                         and item.source.target.statement_set_key == second.target.statement_set_key
                         and all(getattr(item.source.target, field) in {None, getattr(second.target, field)}
                                 for field in ("statement_id", "block_id", "row_id", "column_id", "ingestion_run_id"))
                         and re.search(r"\brestat(?:ed|ement|ing)\b" if item.kind == "restatement"
                                       else r"\brevis(?:ed|ion|ing)\b", item.source.excerpt, re.I))
    evidence = tuple(item.source for item in declarations)
    if delta == 0:
        relationship = ("cross_report_agreement" if between_reports else
                        "primary_supporting_agreement" if different_presentation else "equivalent_distinct_source")
        return Comparison(finding_id, first, second, relationship, True, delta, relative)
    kinds = {item.kind for item in declarations}
    if len(kinds) == 1:
        return Comparison(finding_id, first, second, f"source_confirmed_{next(iter(kinds))}", True, delta, relative,
                          evidence=evidence)
    relationship = "cross_report_discrepancy" if between_reports else "unresolved_discrepancy"
    reasons = ("conflicting_revision_declarations",) if len(kinds) > 1 else ("cause_unconfirmed",)
    return Comparison(finding_id, first, second, relationship, True, delta, relative, delta <= display_limit,
                      reasons, evidence)


def _reclassifications(groups: tuple[CandidateGroup, ...]) -> tuple[ReclassificationCandidate, ...]:
    swaps, offsets = defaultdict(list), defaultdict(list)
    for group in groups:
        for comparison in group.comparisons:
            if comparison.relationship != "cross_report_discrepancy" or comparison.possible_display_rounding:
                continue
            left, right = comparison.left, comparison.right
            if (left.designation, right.designation) != ("current", "comparative"):
                continue
            key = (replace(group.key, account=""), left.target.document_id, right.target.document_id,
                   left.amount, right.amount)
            swaps[key].append((group, comparison))
            bucket = group.key.category.split(".")[-1]
            if bucket in {"current", "noncurrent"} and group.key.statement == "balance_sheet":
                family = re.sub(r"(^|_)(?:noncurrent|current)_", r"\1", group.key.account)
                if family == group.key.account:
                    family = re.sub(r"_(?:noncurrent|current)$", "", family)
                if family == group.key.account:
                    continue
                shared = replace(group.key, account=family, category=group.key.category.rsplit(".", 1)[0])
                delta = comparison.absolute_difference
                signed = delta if right.amount > left.amount else delta.copy_negate()
                offset_key = (shared, left.target.document_id, right.target.document_id, bucket, signed)
                offsets[offset_key].append((group, comparison))
    results = {}

    def register(pairs, match, method, reason):
        # Multiple exact swaps are ambiguous as a signature. Leave the base
        # discrepancies in place without proposing arbitrary account pairings.
        if len(pairs) != 1 or len(match) != 1:
            return
        (group, pair), = pairs
        (other, reciprocal), = match
        if group.key.account == other.key.account:
            return
        group_ids = tuple(sorted((group.finding_id, other.finding_id)))
        pair_ids = tuple(sorted((pair.finding_id, reciprocal.finding_id)))
        finding_id = _identifier("swap", *pair_ids)
        targets = tuple(sorted((pair.left.target, pair.right.target, reciprocal.left.target, reciprocal.right.target),
                               key=_target_order))
        results[finding_id] = ReclassificationCandidate(finding_id, group_ids, pair_ids, targets, method, reason)

    for key, pairs in swaps.items():
        inverse = (*key[:-2], key[-1], key[-2])
        register(pairs, swaps.get(inverse, ()), "reciprocal_values",
                 "Two distinct accounts exchange exact values across reports. Cause requires source confirmation.")
    for key, pairs in offsets.items():
        shared, left, right, bucket, delta = key
        opposite = "noncurrent" if bucket == "current" else "current"
        register(pairs, offsets.get((shared, left, right, opposite, delta.copy_negate()), ()),
                 "offsetting_maturity_buckets",
                 "The related current and non-current accounts change by opposite amounts. Review the underlying notes.")
    return tuple(results[key] for key in sorted(results))


def analyze_comparatives(
    observations: tuple[ComparativeInput, ...], *, revisions: tuple[RevisionEvidence, ...] = (),
) -> ComparativeAnalysis:
    """Hash-group candidates, compare within a key and surface reciprocal discrepancies."""
    sources = defaultdict(list)
    for observation in observations:
        sources[observation_target(observation.observation)].append(observation)
    grouped, withheld, repeated = defaultdict(list), [], []
    for target in sorted(sources, key=_target_order):
        entries = sources[target]
        if len(entries) > 1:
            repeated.append((target, len(entries)))
        if any(entry != entries[0] for entry in entries[1:]):
            withheld.append(Comparability(target, None, None, ("repeated_source_has_conflicting_interpretations",)))
            continue
        candidate = assess_comparability(entries[0])
        if candidate.key is None:
            withheld.append(candidate)
        else:
            grouped[candidate.key].append(candidate)
    groups = []
    for key, candidates in grouped.items():
        members = tuple(sorted((candidate.value for candidate in candidates), key=_member_order))
        presentations = defaultdict(int)
        for member in members:
            presentations[(member.target.document_id, member.presentation)] += 1
        ambiguous = any(count > 1 for count in presentations.values())
        pairs = tuple(compare_observations(first, second, revisions=revisions, ambiguous=ambiguous)
                      for first, second in combinations(sorted(candidates, key=lambda item: _member_order(item.value)), 2))
        groups.append(CandidateGroup(_identifier("group", asdict(key)), key, members, pairs))
    ordered = tuple(sorted(groups, key=lambda group: group.finding_id))
    return ComparativeAnalysis(ordered, tuple(withheld), tuple(repeated), _reclassifications(ordered))
