"""Review policy gates, independently located account evidence and immutable decisions."""

from dataclasses import replace

import pytest

from test_comparative_analysis import BOX, item
from src.financial.account_mapper import AccountMappingInput, map_account
from src.financial.validation.account_context import AccountContextEvidence, verify_account_context
from src.financial.validation.approval import CompanyBinding, UseRestriction, assess_approval, required_check_blockers
from src.financial.validation.currency_units import UnitDeclaration, observation_target, resolve_currency_units
from src.financial.validation.models import ValidationEvidence, ValidationResult, ValidationTarget
from src.financial.validation.normalizer import normalize_financial_value
from src.financial.validation.reconciliation import ObservationReconciliation, index_reconciliations, reconcile
from src.ingestion.table_extractor import SourceText


def ready_case():
    entry = item()
    observation = entry.observation
    target = observation_target(observation)
    mapping = map_account(AccountMappingInput(observation.original_account_label, observation.statement_type))
    row = ValidationEvidence(target, "account_context", "explicit_source", "independent_pdf",
                             observation.original_account_label, observation.source.page_number,
                             BOX, claim=observation.canonical_account_code)
    attestation = AccountContextEvidence(observation.canonical_account_code, row)
    legend = ValidationEvidence(ValidationTarget(target.document_id, "s1"), "unit", "explicit_source",
                                "legend", "INR base units", 10, BOX)
    units = resolve_currency_units(observation, (UnitDeclaration(legend, "statement_set"),))
    normal = normalize_financial_value(observation, units)
    items = (entry, item(code="other_income", raw="5", row="r2"), item(code="total_income", raw="105", row="r3"))
    rule_results = reconcile(items)
    reconciliation = index_reconciliations(items, rule_results)[target]
    cin = entry.identity.corporate_identity_number
    binding = CompanyBinding(5, cin, ValidationEvidence(
        target, "company_binding", "verified_external", "registry_match", f"{cin} is registered to company 5", claim="5",
    ))
    return observation, mapping, dict(attestations=(attestation,), currency_units=units, entity_scope=entry.identity,
                                      fiscal_period=entry.fiscal, normalization=normal, reconciliation=reconciliation,
                                      company_binding=binding)


def test_supported_observation_is_ready_without_human_approval():
    observation, mapping, options = ready_case()
    decision = assess_approval(observation, mapping, **options)
    assert decision.outcome == "approval_ready" and not decision.blockers
    assert decision.policy_version and decision.review_requirement == "explicit_authorized_human_review"
    assert decision.interpretation.review_status == "needs_review"
    assert decision.interpretation.reporting_company_id == 5
    assert decision.original is observation and observation.value.normalized_amount is None
    assert decision == assess_approval(observation, mapping, **options)


@pytest.mark.parametrize(("drop", "blocker"), [
    ("attestations", "account.context:unresolved"),
    ("company_binding", "review.company_binding:unverified"),
    ("normalization", "normalization.trace:not_evaluated"),
    ("currency_units", "currency_units.currency:unresolved"),
    ("fiscal_period", "period.verification:not_evaluated"),
    ("entity_scope", "entity_scope.scope:unresolved"),
    ("reconciliation", "accounting_consistency.reconciliation:not_evaluated"),
])
def test_missing_evidence_cannot_grant_approval(drop, blocker):
    observation, mapping, options = ready_case()
    options.pop(drop)
    assert blocker in assess_approval(observation, mapping, **options).blockers


@pytest.mark.parametrize("status", ["failed", "unresolved", "not_evaluated", "not_applicable"])
def test_required_gate_rejects_unsatisfied_checks(status):
    observation, mapping, options = ready_case()
    passed = assess_approval(observation, mapping, **options).validation
    checks = tuple(replace(c, outcome=status) if c.policy.rule_id == "account.context" else c for c in passed.checks)
    assert f"account.context:{status}" in required_check_blockers(ValidationResult(passed.target, checks),
                                                                  observation.value.metric_kind)
    assert "account.context:missing" in required_check_blockers(ValidationResult(passed.target, ()),
                                                                observation.value.metric_kind)


def test_reconciliation_coverage_and_genuine_exemption():
    observation, mapping, options = ready_case()
    options["reconciliation"] = ObservationReconciliation(observation_target(observation), ())
    decision = assess_approval(observation, mapping, **options)
    assert decision.validation.checks[-1].outcome == "not_evaluated"
    eps = item(code="basic_eps").observation
    result = assess_approval(eps, map_account(AccountMappingInput(eps.original_account_label, eps.statement_type)),
                             reconciliation=ObservationReconciliation(observation_target(eps), ()))
    assert result.validation.checks[-1].outcome == "not_applicable"
    assert not any(reason.startswith("accounting_consistency.reconciliation") for reason in result.blockers)


def test_conflicting_hierarchy_and_missing_bounds():
    base = item(code="current_other_financial_assets").observation
    label = "Other financial assets"
    heading = SourceText("Current assets", (1, 0, 8, 1))
    opposite = SourceText("Non-current assets", (1, 0, 8, 1))
    source = replace(base.source, evidence=(SourceText(label, BOX), heading, opposite))
    observation = replace(base, original_account_label=label, source=source)
    mapping = map_account(AccountMappingInput(label, "balance_sheet", neighboring_headings=("Current assets",)))
    target = observation_target(observation)
    row = ValidationEvidence(target, "account_context", "explicit_source", "pdf", label, 10, BOX,
                             claim=observation.canonical_account_code)
    correct = replace(row, excerpt=heading.raw_text, bbox=heading.bbox)
    wrong = replace(row, excerpt=opposite.raw_text, bbox=opposite.bbox)
    assert verify_account_context(observation, mapping, (AccountContextEvidence(row.claim, row, (correct,)),)).status == "passed"
    assert verify_account_context(observation, mapping, (AccountContextEvidence(row.claim, row, (wrong,)),)).status == "failed"
    assert verify_account_context(observation, mapping, (AccountContextEvidence(row.claim, replace(row, bbox=None)),)).status == "unresolved"


def test_unresolved_comparative_finding_restricts_its_use_without_selecting_a_record():
    observation, mapping, options = ready_case()
    target = observation_target(observation)
    citation = options["attestations"][0].row
    restriction = UseRestriction(target, "comparison-finding", ("comparison",), "Published comparatives differ.", (citation,))
    decision = assess_approval(observation, mapping, restrictions=(restriction,), **options)
    assert decision.outcome == "approval_ready"
    assert decision.use_restrictions == (restriction,)
    assert decision.interpretation.review_status == "needs_review"
    blocking = replace(restriction, uses=("calculation_approval",))
    assert assess_approval(observation, mapping, restrictions=(blocking,), **options).outcome == "withheld"


def test_failed_reconciliation_cannot_be_overridden():
    observation, mapping, options = ready_case()
    original = options["reconciliation"]
    for status in ("missing", "discrepancy"):
        changed = replace(original.findings[0], outcome=status)
        decision = assess_approval(observation, mapping, **{**options, "reconciliation": replace(original, findings=(changed,))})
        assert decision.outcome == "withheld"
        assert decision.validation.checks[-1].outcome == ("failed" if status == "discrepancy" else "unresolved")


def test_stale_or_unverified_company_binding_is_not_accepted():
    observation, mapping, options = ready_case()
    binding = options["company_binding"]
    options["company_binding"] = replace(binding, corporate_identity_number="different")
    assert "review.company_binding:unverified" in assess_approval(observation, mapping, **options).blockers


def test_incomplete_period_does_not_change_enriched_value_or_clear_period_gate():
    observation, mapping, options = ready_case()
    period = options["fiscal_period"]
    options["fiscal_period"] = replace(period, status="partial", period=replace(period.period, start=None))
    decision = assess_approval(observation, mapping, **options)
    assert decision.interpretation.value.normalized_amount == options["normalization"].value.normalized_amount
    assert "period.boundaries:unresolved" in decision.blockers
    assert "period.verification:unresolved" in decision.blockers
