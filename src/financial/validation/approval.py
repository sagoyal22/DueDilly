"""Assess readiness for explicit financial review without granting approval."""

from dataclasses import dataclass, replace
from typing import Literal

from src.financial.account_mapper import AccountMappingDecision
from src.financial.models import FinancialObservation
from src.financial.taxonomy import MetricKind
from src.financial.validation.account_context import AccountContextDecision, AccountContextEvidence, verify_account_context
from src.financial.validation.currency_units import CurrencyUnitResolution, observation_target
from src.financial.validation.entity_scope import EntityScopeDecision
from src.financial.validation.fiscal_periods import FiscalPeriodDecision
from src.financial.validation.models import FinancialUse, ValidationEvidence, ValidationResult, ValidationTarget
from src.financial.validation.normalizer import NormalizationDecision
from src.financial.validation.policies import POLICIES, assess_observation
from src.financial.validation.reconciliation import ObservationReconciliation

APPROVAL_POLICY_VERSION = "financial-review-v1"
_REQUIRED = frozenset(policy.rule_id for policy in POLICIES if "calculation_approval" in policy.blocks) | {
    "accounting_consistency.reconciliation",
}


@dataclass(frozen=True)
class CompanyBinding:
    """A reviewed link from the source issuer to an existing company record."""

    company_id: int
    corporate_identity_number: str
    evidence: ValidationEvidence


@dataclass(frozen=True)
class UseRestriction:
    target: ValidationTarget
    finding_id: str
    uses: tuple[FinancialUse, ...]
    reason: str
    evidence: tuple[ValidationEvidence, ...]


@dataclass(frozen=True)
class ApprovalDecision:
    target: ValidationTarget
    original: FinancialObservation
    interpretation: FinancialObservation
    validation: ValidationResult
    outcome: Literal["approval_ready", "withheld"]
    blockers: tuple[str, ...]
    use_restrictions: tuple[UseRestriction, ...]
    company_binding: CompanyBinding | None
    review_requirement: str = "explicit_authorized_human_review"
    method: str = "automated_policy_assessment"
    policy_version: str = APPROVAL_POLICY_VERSION


def required_check_blockers(result: ValidationResult, metric: MetricKind | None) -> tuple[str, ...]:
    """Summarize required findings. Only documented exemptions satisfy a gate."""
    checks = {check.policy.rule_id: check for check in result.checks}
    blockers = []
    for rule in sorted(_REQUIRED):
        check = checks.get(rule)
        if check is None:
            blockers.append(f"{rule}:missing")
            continue
        exempt = metric in {MetricKind.PER_SHARE, MetricKind.SHARE_COUNT, MetricKind.PERCENTAGE, MetricKind.RATIO}
        valid_exemption = check.outcome == "not_applicable" and (
            rule == "accounting_consistency.reconciliation" and exempt
            and check.reason == "Additive monetary statement equations do not apply to this metric."
            or rule == "currency_units.currency" and exempt
        )
        if not valid_exemption and check.outcome != "passed":
            blockers.append(f"{rule}:{check.outcome}")
    return tuple(blockers)


def assess_approval(
    observation: FinancialObservation,
    mapping: AccountMappingDecision,
    *,
    attestations: tuple[AccountContextEvidence, ...] = (),
    currency_units: CurrencyUnitResolution | None = None,
    entity_scope: EntityScopeDecision | None = None,
    fiscal_period: FiscalPeriodDecision | None = None,
    normalization: NormalizationDecision | None = None,
    reconciliation: ObservationReconciliation | None = None,
    company_binding: CompanyBinding | None = None,
    restrictions: tuple[UseRestriction, ...] = (),
    evidence: tuple[ValidationEvidence, ...] = (),
) -> ApprovalDecision:
    """Recompute validation and return a derived review result for the same source cell."""
    return _assess_review(
        observation, verify_account_context(observation, mapping, attestations), currency_units=currency_units,
        entity_scope=entity_scope, fiscal_period=fiscal_period, normalization=normalization,
        reconciliation=reconciliation, company_binding=company_binding, restrictions=restrictions, evidence=evidence,
    )


def _assess_review(
    observation: FinancialObservation, context: AccountContextDecision, *,
    currency_units: CurrencyUnitResolution | None = None,
    entity_scope: EntityScopeDecision | None = None,
    fiscal_period: FiscalPeriodDecision | None = None,
    normalization: NormalizationDecision | None = None,
    reconciliation: ObservationReconciliation | None = None,
    company_binding: CompanyBinding | None = None,
    restrictions: tuple[UseRestriction, ...] = (),
    evidence: tuple[ValidationEvidence, ...] = (),
) -> ApprovalDecision:
    """Apply the same gate to context verified by the immediately preceding stage."""
    target = observation_target(observation)
    validation = assess_observation(
        observation, evidence=evidence, currency_units=currency_units, entity_scope=entity_scope,
        fiscal_period=fiscal_period, normalization=normalization, reconciliation=reconciliation,
        account_context=context, review_reconciliation_coverage=True,
    )
    blockers = list(required_check_blockers(validation, observation.value.metric_kind))
    applicable = tuple(item for item in restrictions if item.target == target)
    if any("calculation_approval" in item.uses for item in applicable):
        blockers.append("finding_restricts_calculation_approval")
    if observation.review_status == "rejected":
        blockers.append("source_interpretation_rejected")

    passed = {check.policy.rule_id for check in validation.checks if check.outcome == "passed"}
    entity_verified = entity_scope is not None and "entity_scope.verification" in passed
    scope = entity_scope.resolved_scope if entity_verified else observation.reporting_scope
    known_company = None
    if company_binding and entity_verified:
        binding = company_binding.evidence
        if (type(company_binding.company_id) is int and company_binding.company_id > 0
                and bool(company_binding.corporate_identity_number)
                and company_binding.corporate_identity_number == entity_scope.corporate_identity_number
                and binding.basis == "verified_external" and binding.target == target
                and binding.claim == str(company_binding.company_id)
                and company_binding.corporate_identity_number in binding.excerpt
                and observation.reporting_company_id in {None, company_binding.company_id}):
            known_company = company_binding.company_id
    if known_company is None:
        blockers.append("review.company_binding:unverified")
    normalized = normalization is not None and "normalization.trace" in passed
    period_verified = fiscal_period is not None and "period.verification" in passed
    resolved = set()
    if entity_verified:
        resolved.add("reporting_scope")
    if known_company:
        resolved.add("reporting_company_id")
    if normalized:
        resolved.update(("units", "currency"))
    if period_verified:
        resolved.add("reporting_period")
    interpretation = replace(
        observation, reporting_scope=scope, reporting_company_id=known_company or observation.reporting_company_id,
        reporting_entity=entity_scope.legal_company_name if entity_verified else observation.reporting_entity,
        value=normalization.value if normalized else observation.value,
        period=fiscal_period.period if period_verified else observation.period,
        unresolved_fields=tuple(field for field in observation.unresolved_fields if field not in resolved),
        review_status="rejected" if observation.review_status == "rejected" else "needs_review",
    )
    # Preserve the existing domain invariant as a second, structural gate.
    if not blockers:
        try:
            interpretation._validate_approval()
        except ValueError:
            blockers.append("review.structural_approval_requirements")
    return ApprovalDecision(target, observation, interpretation, validation,
                            "withheld" if blockers else "approval_ready", tuple(blockers), applicable, company_binding)
