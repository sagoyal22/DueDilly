import json
from dataclasses import asdict, replace
from datetime import date
from decimal import Decimal

import pytest

from src.financial.models import FinancialObservation, FinancialSource, FinancialValue, ReportingPeriod
from src.financial.taxonomy import MetricKind, PeriodKind
from src.financial.validation import assess_observation
from src.financial.validation.models import ValidationCheck, ValidationEvidence, ValidationResult, ValidationTarget
from src.financial.validation.policies import POLICIES
from src.ingestion.table_extractor import FinancialCell, ValueEligibility


@pytest.fixture
def draft():
    source = FinancialSource(
        "hash", "set-0001", "stmt", "block", "row", 4,
        FinancialCell("value_1", "(1,235.00)", (1, 2, 3, 4), "reported", ValueEligibility(True, (), ())),
    )
    return FinancialObservation(
        source, "profit_and_loss", canonical_account_code="revenue", original_account_label="Revenue",
        mapping_status="mapped", review_status="needs_review",
        period=ReportingPeriod(PeriodKind.INTERVAL, end=date(2025, 3, 31)),
        value=FinancialValue(Decimal("-1235.00"), 2, MetricKind.MONETARY),
    )


def checked(observation):
    result = assess_observation(observation)
    return {check.policy.rule_id: check for check in result.checks}


def test_taxonomy_precision_and_pending_approval_are_separate(draft):
    snapshot = asdict(draft)
    result = assess_observation(draft)
    assert result == assess_observation(draft)
    assert asdict(draft) == snapshot and draft.review_status == "needs_review"
    assert str(draft.value.reported_amount) == "-1235.00"
    assert len({p.rule_id for p in POLICIES}) == len(POLICIES) == len(result.checks)
    assert json.loads(json.dumps(asdict(result)))["checks"][0]["policy"]["rule_id"] == "source.reference"
    checks = checked(draft)
    assert checks["numerical.reported_value"].outcome == "passed"
    assert checks["period.boundaries"].outcome == "unresolved"
    assert checks["entity_scope.scope"].outcome == "unresolved"
    assert checks["currency_units.currency"].outcome == "unresolved"
    assert checks["currency_units.units"].severity == "blocking"
    assert checks["currency_units.units"] in result.blockers_for("normalization")
    assert checks["accounting_consistency.reconciliation"].outcome == "not_evaluated"
    with pytest.raises(ValueError, match="Cannot approve"):
        replace(draft, review_status="approved")


def test_scope_presence_does_not_verify_scope_and_conflicts_are_retained(draft):
    scoped = replace(draft, reporting_scope="standalone")
    assert checked(scoped)["entity_scope.scope"].outcome == "passed"
    assert checked(scoped)["entity_scope.verification"].outcome == "not_evaluated"
    conflict = replace(scoped, review_reasons=("conflicting_scope",))
    evidence = ValidationEvidence(ValidationTarget("hash"), "scope", "explicit_source",
                                  "disclosure_heading", "Consolidated statements", 8, claim="consolidated")
    result = assess_observation(conflict, evidence=(evidence,))
    check = next(c for c in result.checks if c.policy.rule_id == "entity_scope.scope")
    assert check.outcome == "unresolved" and check.evidence == (evidence,)
    assert check in result.blockers_for("comparison")
    unflagged = assess_observation(scoped, evidence=(evidence,))
    assert next(c for c in unflagged.checks if c.policy.rule_id == "entity_scope.scope").outcome == "unresolved"
    with pytest.raises(ValueError, match="assessed source"):
        assess_observation(draft, evidence=(replace(evidence, target=ValidationTarget("different")),))


def test_nonmonetary_draft_and_disclosure_blocks_are_use_specific(draft):
    nonmonetary = replace(draft, value=replace(draft.value, metric_kind=MetricKind.RATIO),
                          canonical_account_code=None, mapping_status="unmapped")
    currency = checked(nonmonetary)["currency_units.currency"]
    assert currency.outcome == "not_applicable" and currency.blocked_uses == ()
    assert checked(nonmonetary)["currency_units.units"].outcome == "unresolved"
    assert checked(draft)["source.note_link"].outcome == "not_applicable"
    result = assess_observation(draft, disclosure_required=True)
    (check,) = result.blockers_for("disclosure_analysis")
    assert check.policy.rule_id == "source.note_link"
    assert "calculation_approval" not in check.blocked_uses


@pytest.mark.parametrize(("token", "status", "amount", "eligible", "expected"), [
    ("-", "dash", Decimal("0"), False, "failed"),
    ("1,2", "reported", None, True, "failed"),
    ("0.00", "zero", Decimal("0.00"), True, "passed"),
    ("(1,235.00)", "reported", Decimal("1235.00"), True, "failed"),
    ("1.00", "reported", Decimal("1.00"), False, "passed"),
])
def test_source_and_numeric_checks_are_independent(draft, token, status, amount, eligible, expected):
    cell = replace(draft.source.cell, raw_text=token, status=status,
                   eligibility=ValueEligibility(eligible, (), ()))
    updated = replace(draft, source=replace(draft.source, cell=cell),
                      value=replace(draft.value, reported_amount=amount))
    checks = checked(updated)
    assert checks["source.eligibility"].outcome == ("passed" if eligible else "failed")
    assert checks["numerical.reported_value"].outcome == expected


def test_check_result_invariants_and_execution_classification(draft):
    result = assess_observation(draft)
    check = result.checks[0]
    with pytest.raises(ValueError, match="only once"):
        ValidationResult(result.target, (check, check))
    with pytest.raises(ValueError, match="not-evaluated"):
        replace(check, execution_error=True)
    error = ValidationCheck(check.policy, check.target, "not_evaluated", "I/O error", execution_error=True)
    assert error.severity == "execution_error" and "normalization" in error.blocked_uses
    warning = ValidationCheck(replace(check.policy, blocks=()), check.target, "unresolved", "Optional evidence.")
    assert warning.severity == "warning" and warning.blocked_uses == ()
    assert replace(warning, outcome="not_applicable").severity == "informational"
