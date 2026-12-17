"""Assess existing evidence without resolving, normalizing, or approving it."""

from src.financial.models import FinancialObservation
from src.financial.taxonomy import ACCOUNTS_BY_CODE, MetricKind, PeriodKind, PeriodSemantics
from src.financial.validation.account_context import AccountContextDecision
from src.financial.validation.currency_units import CurrencyUnitResolution, observation_target
from src.financial.validation.entity_scope import EntityScopeDecision
from src.financial.validation.fiscal_periods import FiscalPeriodDecision
from src.financial.validation.normalizer import NormalizationDecision, verify_normalization_trace
from src.financial.validation.reconciliation import ObservationReconciliation
from src.financial.validation.models import (
    Outcome, ValidationCheck, ValidationEvidence, ValidationPolicy, ValidationResult,
)
from src.financial.value_parser import parse_financial_cell

_APPROVAL = ("calculation_approval", "comparison", "reconciliation")
_NUMERIC = ("normalization", "account_analysis", *_APPROVAL)
_POLICIES = (
    ValidationPolicy("source.reference", "source", "Source cell and citation are present.", _NUMERIC),
    ValidationPolicy("source.eligibility", "source", "Existing source eligibility permits value use.", _NUMERIC),
    ValidationPolicy("source.note_link", "source", "A requested disclosure link is available.", ("disclosure_analysis",)),
    ValidationPolicy("numerical.reported_value", "numerical", "Reported Decimal, scale and sign agree with source text.", _NUMERIC),
    ValidationPolicy("account.identity", "account", "Mapped account agrees with statement and metric.", _NUMERIC),
    ValidationPolicy("account.context", "account", "Context and mapping conflicts have been independently checked.", _NUMERIC),
    ValidationPolicy("entity_scope.company", "entity_scope", "A reporting company identifier is present.", _APPROVAL),
    ValidationPolicy("entity_scope.scope", "entity_scope", "Reporting scope is known and free of flagged contradictions.", _APPROVAL),
    ValidationPolicy("entity_scope.verification", "entity_scope", "Company, scope and comparison compatibility are verified.", _APPROVAL),
    ValidationPolicy("period.boundaries", "period", "Reporting dates and roles are structurally complete.", _APPROVAL),
    ValidationPolicy("period.verification", "period", "Fiscal boundaries and comparative context are verified.", _APPROVAL),
    ValidationPolicy("currency_units.currency", "currency_units", "Required currency verification is recorded.", ("normalization", *_APPROVAL)),
    ValidationPolicy("currency_units.units", "currency_units", "Unit verification is recorded.", ("normalization", *_APPROVAL)),
    ValidationPolicy("currency_units.metric_convention", "currency_units",
                     "Metric-specific scaling is verified; monetary scales never transfer to per-share or nonmonetary values.",
                     ("normalization", *_APPROVAL)),
    ValidationPolicy("normalization.recorded", "normalization", "A normalized value, unit and convention version are recorded.", _APPROVAL),
    ValidationPolicy("normalization.trace", "normalization", "Conversion method and factors are supported by evidence.", _APPROVAL),
    ValidationPolicy("accounting_consistency.reconciliation", "accounting_consistency",
                     "Applicable statement-level relationships are reconciled.", ("reconciliation",)),
)
POLICIES = _POLICIES
_BY_ID = {policy.rule_id: policy for policy in POLICIES}


def _numerical(observation: FinancialObservation) -> tuple[Outcome, str]:
    cell, value = observation.source.cell, observation.value
    parsed = parse_financial_cell(cell, metric_kind=value.metric_kind)
    if parsed.status == "invalid":
        return "failed", ", ".join(parsed.review_reasons)
    if parsed.status != "parsed":
        if value.reported_amount is not None:
            return "failed", "An unparsed, missing or withheld source has a reported amount."
        return "unresolved", "The source token does not establish a numeric value."
    if value.reported_amount is None or value.reported_scale is None:
        return "unresolved", "Reported amount or displayed scale is missing."
    if (value.reported_amount != parsed.amount or value.reported_scale != parsed.reported_scale
            or value.reported_amount.is_signed() != parsed.amount.is_signed()):
        return "failed", "Stored amount, sign or scale differs from the source parse."
    return "passed", "Existing exact amount, sign and displayed scale agree with the source parse."


def _period(observation: FinancialObservation) -> tuple[Outcome, str]:
    period = observation.period
    account = ACCOUNTS_BY_CODE.get(observation.canonical_account_code or "")
    if period.kind is None or period.end is None or (period.kind is PeriodKind.INTERVAL and period.start is None):
        return "unresolved", "Required reporting boundaries are missing."
    if account:
        semantics = account.period_semantics
        if (period.kind != semantics.kind
                or semantics in {PeriodSemantics.OPENING, PeriodSemantics.CLOSING} and period.instant_role != semantics
                or semantics is PeriodSemantics.AS_OF and period.instant_role not in {None, PeriodSemantics.AS_OF}):
            return "failed", "Period type or instant role conflicts with the mapped account."
    return "passed", "Required endpoints are present. Their source interpretation is a separate check."


def assess_observation(
    observation: FinancialObservation, *, evidence: tuple[ValidationEvidence, ...] = (),
    disclosure_required: bool = False,
    currency_units: CurrencyUnitResolution | None = None,
    entity_scope: EntityScopeDecision | None = None,
    fiscal_period: FiscalPeriodDecision | None = None,
    normalization: NormalizationDecision | None = None,
    reconciliation: ObservationReconciliation | None = None,
    account_context: AccountContextDecision | None = None,
    review_reconciliation_coverage: bool = False,
) -> ValidationResult:
    """Report field-level checks and deferred checks, without changing review status."""
    source, value = observation.source, observation.value
    cell = source.cell
    target = observation_target(observation)
    if currency_units is not None and (
        currency_units.target != target or currency_units.metric_kind != value.metric_kind
    ):
        raise ValueError("Currency and unit decisions must match the source identity and metric.")
    checks = []

    def add(rule_id: str, outcome: Outcome, reason: str, items: tuple[ValidationEvidence, ...] = ()) -> None:
        checks.append(ValidationCheck(_BY_ID[rule_id], target, outcome, reason, items))

    identity_fields = ("document_id", "statement_set_key", "statement_id", "block_id",
                       "row_id", "column_id", "ingestion_run_id")
    if any(getattr(item.target, key) is not None and getattr(item.target, key) != getattr(target, key)
           for item in evidence for key in identity_fields):
        raise ValueError("Supplied evidence must apply to the assessed source identity.")
    raw = (ValidationEvidence(target, "raw_cell", "explicit_source", "ingested_cell",
                              cell.raw_text, source.page_number, cell.bbox),) if (cell.raw_text or "").strip() else ()
    units = tuple(ValidationEvidence(target, "currency_units", "explicit_source", "ingested_caption",
                                    text.raw_text, source.page_number, text.bbox)
                  for text in source.unit_evidence if text.raw_text.strip())
    header = observation.period.header
    # The period header can originate on another page. Its bounding rectangle
    # and exact page identity are carried by the resolver, not inferred here.
    dates = (ValidationEvidence(target, "period", "explicit_source", "ingested_header",
                                header.raw_text),) if header and header.raw_text.strip() else ()
    add("source.reference", "passed" if source.statement_set_key and cell.bbox is not None and raw else "unresolved",
        "Checked for a statement-set key, original value and PDF bounds on the typed source.", raw)
    if cell.eligibility is None:
        add("source.eligibility", "unresolved", "No source eligibility decision was supplied.", raw)
    else:
        valid_source = cell.eligibility.eligible and cell.status in {"reported", "zero"}
        add("source.eligibility", "passed" if valid_source else "failed",
            "Checked the original eligibility decision and extraction status.", raw)
    add("source.note_link", ("passed" if source.note_reference else "unresolved") if disclosure_required else "not_applicable",
        "A note link is required only for a disclosure-dependent use.")
    outcome, reason = _numerical(observation)
    add("numerical.reported_value", outcome, reason, raw)

    account = ACCOUNTS_BY_CODE.get(observation.canonical_account_code or "")
    mapped = observation.mapping_status == "mapped"
    if mapped and (account is None or account.statement_type != observation.statement_type
                   or value.metric_kind is not None and value.metric_kind != account.metric_kind):
        add("account.identity", "failed", "Mapped code, statement or metric is incompatible.")
    elif not mapped or value.metric_kind is None or not (observation.original_account_label or "").strip():
        add("account.identity", "unresolved", "A mapped account, source label and metric are required.")
    else:
        add("account.identity", "passed", "The mapped code, statement and metric agree with the taxonomy.")
    if account_context is None:
        add("account.context", "unresolved" if observation.ambiguity_indicators else "not_evaluated",
            "Retain mapping context and ambiguity; independent context verification is pending.", evidence)
    else:
        if account_context.target != target or account_context.account_code != observation.canonical_account_code:
            raise ValueError("Account-context decision must match the assessed source and account.")
        add("account.context", account_context.status, account_context.reason, account_context.evidence)
    company_id = observation.reporting_company_id
    scope_conflict = "conflicting_scope" in (*observation.review_reasons, *observation.ambiguity_indicators)
    scope_evidence = tuple(item for item in evidence if item.kind == "scope")
    direct_claims = {item.claim for item in scope_evidence if item.basis == "explicit_source"
                     and item.claim in {"standalone", "consolidated"}}
    expected_scope = entity_scope.resolved_scope if entity_scope else observation.reporting_scope
    scope_conflict |= bool(direct_claims - {expected_scope})
    if entity_scope is None:
        add("entity_scope.company", "passed" if type(company_id) is int and company_id > 0 else "unresolved",
            "Checks for an established company identifier only.")
        add("entity_scope.scope", "unresolved" if observation.reporting_scope == "unknown" or scope_conflict else "passed",
            "Checks the recorded scope and any explicitly flagged scope conflict.", scope_evidence)
        add("entity_scope.verification", "not_evaluated", "Independent entity and scope verification and comparability are deferred.",
            scope_evidence)
    else:
        set_target = entity_scope.target
        if ((set_target.document_id, set_target.statement_set_key) != (target.document_id, target.statement_set_key)
                or target not in entity_scope.affected_observations
                or entity_scope.ingestion_scope != observation.reporting_scope):
            raise ValueError("Entity and scope decisions must apply to the assessed source and recorded scope.")
        entity_items = tuple(item.source for item in (*entity_scope.entity_support, *entity_scope.entity_conflicts))
        scope_items = tuple(item.source for item in (*entity_scope.scope_support, *entity_scope.scope_conflicts,
                                                     *entity_scope.contextual_evidence))
        verified_company = entity_scope.entity_status == "verified"
        verified_scope = entity_scope.scope_status == "verified" and not scope_conflict
        add("entity_scope.company", "passed" if verified_company else "unresolved",
            f"Source-document company identity is {entity_scope.entity_status}.", entity_items)
        add("entity_scope.scope", "passed" if verified_scope else "unresolved",
            f"Applicable source reporting scope is {entity_scope.resolved_scope}.", scope_items)
        add("entity_scope.verification", "passed" if verified_company and verified_scope else "unresolved",
            "Assesses source-document identity and perimeter together.", tuple(dict.fromkeys((*entity_items, *scope_items))))
    if fiscal_period is None:
        outcome, reason = _period(observation)
        add("period.boundaries", outcome, reason, dates)
        add("period.verification", "not_evaluated", "Fiscal windows and comparative alignment require separate evidence.", dates)
    else:
        if fiscal_period.target != target or fiscal_period.original != observation.period:
            raise ValueError("Fiscal period decisions must apply to the original source and period.")
        period_items = tuple(dict.fromkeys((*fiscal_period.evidence, *fiscal_period.conflicts)))
        outcome = "passed" if fiscal_period.status == "verified" else "unresolved"
        add("period.boundaries", outcome, fiscal_period.method, period_items)
        add("period.verification", outcome, f"{fiscal_period.status}: {fiscal_period.method}", period_items)

    if value.metric_kind is None:
        currency: Outcome = "unresolved"
    elif value.metric_kind not in {MetricKind.MONETARY, MetricKind.PER_SHARE}:
        currency = "not_applicable"
    else:
        currency = "passed" if value.currency_verified else "unresolved"
    if currency_units is None:
        add("currency_units.currency", currency, "Currency is required for monetary and per-share metrics.", units)
        add("currency_units.units", "passed" if value.units_verified else "unresolved",
            "Checks the recorded unit-verification flag. A caption alone does not verify it.", units)
        add("currency_units.metric_convention", "not_evaluated", "Metric-specific scaling has not been assessed.", units)
    else:
        for name, decision in (
            ("currency", currency_units.currency), ("units", currency_units.units),
            ("metric_convention", currency_units.convention),
        ):
            outcome = {"verified": "passed", "not_applicable": "not_applicable"}.get(decision.status, "unresolved")
            add(f"currency_units.{name}", outcome,
                f"{decision.status}: {decision.value or decision.method}", decision.evidence)
    if normalization is None:
        complete = (value.normalized_amount is not None and bool((value.normalized_unit or "").strip())
                    and bool((value.normalization_convention_version or "").strip()))
        add("normalization.recorded", "passed" if complete else "unresolved",
            "Checks for a recorded normalized amount, unit and convention version.")
        add("normalization.trace", "not_evaluated", "No conversion or conversion-factor audit is performed.")
    else:
        if normalization.target != target or normalization.raw_value != cell.raw_text:
            raise ValueError("Normalization decisions must apply to the original source value.")
        success = normalization.status == "normalized"
        outcome = ("passed" if verify_normalization_trace(observation, currency_units, normalization) else "failed"
                   ) if success else "failed" if normalization.status == "invalid" else "unresolved"
        reason = ("Replayed the exact transformation from verified source evidence." if outcome == "passed"
                  else ", ".join(normalization.review_reasons) or "Normalization trace does not match the source.")
        add("normalization.recorded", outcome, reason, normalization.evidence)
        add("normalization.trace", outcome, reason, normalization.evidence)
    rule = "accounting_consistency.reconciliation"
    if reconciliation is None:
        add(rule, "not_evaluated", "An observation alone cannot establish statement reconciliation.")
    else:
        if reconciliation.target != target:
            raise ValueError("Accounting reconciliation must apply to the original source.")
        findings = reconciliation.findings
        statuses = {finding.outcome for finding in findings}
        items = tuple(dict.fromkeys(item for finding in findings for item in finding.evidence))
        reason = ", ".join(f"{finding.rule_id}={finding.outcome}" for finding in findings)
        if "discrepancy" in statuses:
            add(rule, "failed", reason, items)
        elif "execution_error" in statuses:
            checks.append(ValidationCheck(_BY_ID[rule], target, "not_evaluated", reason, items, execution_error=True))
        elif statuses - {"exact", "within_tolerance"}:
            add(rule, "unresolved", reason, items)
        elif findings:
            add(rule, "passed", reason, items)
        elif review_reconciliation_coverage and value.metric_kind not in {
            MetricKind.PER_SHARE, MetricKind.SHARE_COUNT, MetricKind.PERCENTAGE, MetricKind.RATIO,
        }:
            add(rule, "not_evaluated", "No implemented equation covers this monetary or unresolved metric.")
        elif review_reconciliation_coverage:
            add(rule, "not_applicable", "Additive monetary statement equations do not apply to this metric.")
        else:
            add(rule, "not_applicable", "No implemented accounting equation applies to this source.")
    return ValidationResult(target, tuple(checks))
