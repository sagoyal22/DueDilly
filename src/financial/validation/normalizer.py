"""Exactly rescale source-backed amounts while preserving the draft and its evidence."""

import re
from dataclasses import dataclass, replace
from decimal import Context, Decimal, DecimalException, MAX_EMAX, MIN_EMIN, Rounded
from typing import Literal

from src.financial.models import FinancialObservation, FinancialValue
from src.financial.taxonomy import ACCOUNTS_BY_CODE, MetricKind
from src.financial.validation.currency_units import (
    CurrencyUnitResolution, observation_target, reporting_multiplier, resolve_currency_units, unit_evidence_applies,
)
from src.financial.validation.models import ValidationEvidence, ValidationTarget
from src.financial.value_parser import parse_financial_cell

NORMALIZATION_VERSION = "unit-normalization-v1"
Status = Literal["normalized", "unresolved", "conflicting", "unsupported", "invalid", "not_applicable"]
_CONVENTIONS = {
    MetricKind.MONETARY: "reported_monetary_scale",
    MetricKind.PER_SHARE: "currency_per_share",
    MetricKind.SHARE_COUNT: "reported_share_count",
    MetricKind.PERCENTAGE: "reported_percent",
    MetricKind.RATIO: "reported_times",
}


@dataclass(frozen=True)
class NormalizationTrace:
    """References for replaying the transformation recorded in the derived FinancialValue."""

    method: str
    convention: str
    factor: Decimal
    displayed_increment: Decimal
    currency_evidence: tuple[ValidationEvidence, ...]
    unit_evidence: tuple[ValidationEvidence, ...]
    convention_evidence: tuple[ValidationEvidence, ...]


@dataclass(frozen=True)
class NormalizationDecision:
    target: ValidationTarget
    raw_value: str | None
    status: Status
    value: FinancialValue | None = None
    trace: NormalizationTrace | None = None
    review_reasons: tuple[str, ...] = ()
    evidence: tuple[ValidationEvidence, ...] = ()


def _multiply_exact(amount: Decimal, factor: Decimal) -> Decimal:
    """Use a private context sized for the entire coefficient product."""
    precision = len(amount.as_tuple().digits) + len(factor.as_tuple().digits)
    context = Context(prec=precision, Emax=MAX_EMAX, Emin=MIN_EMIN)
    context.traps[Rounded] = True
    return context.multiply(amount, factor)


def normalize_financial_value(
    observation: FinancialObservation, resolution: CurrencyUnitResolution | None,
) -> NormalizationDecision:
    """Transform an eligible numeric source into canonical units without approving it."""
    source, value = observation.source, observation.value
    cell, metric = source.cell, value.metric_kind
    target = observation_target(observation)
    evidence: tuple[ValidationEvidence, ...] = ()

    def withhold(status: Status, reason: str) -> NormalizationDecision:
        return NormalizationDecision(target, cell.raw_text, status, review_reasons=(reason,), evidence=evidence)

    if not cell.eligibility or not cell.eligibility.eligible or cell.status not in {"reported", "zero"}:
        status = "not_applicable" if cell.eligibility is not None and not cell.eligibility.eligible else "unresolved"
        return withhold(status, "original_source_not_eligible")
    if not source.statement_set_key or cell.bbox is None:
        return withhold("unresolved", "source_identity_or_coordinates_missing")
    if metric is None:
        return withhold("unresolved", "metric_kind_unresolved")
    account = ACCOUNTS_BY_CODE.get(observation.canonical_account_code or "")
    if account and (account.metric_kind != metric or account.statement_type != observation.statement_type):
        return withhold("conflicting", "mapped_account_conflicts_with_metric")
    if observation.mapping_status == "ambiguous":
        return withhold("unresolved", "metric_context_ambiguous")

    amount, scale = value.reported_amount, value.reported_scale
    parsed = parse_financial_cell(cell, metric_kind=metric)
    if parsed.status == "invalid":
        return withhold("invalid", ",".join(parsed.review_reasons))
    if amount is None or scale is None:
        return withhold("unresolved", "reported_amount_or_scale_missing")
    if not isinstance(amount, Decimal) or not amount.is_finite():
        return withhold("invalid", "reported_amount_is_not_finite_decimal")
    if (parsed.status != "parsed" or parsed.amount.as_tuple() != amount.as_tuple()
            or parsed.reported_scale != scale):
        return withhold("invalid", "reported_amount_or_scale_disagrees_with_source")
    if resolution is None:
        return withhold("unresolved", "verified_currency_and_units_missing")
    if resolution.target != target or resolution.metric_kind != metric:
        return withhold("conflicting", "currency_unit_resolution_identity_or_metric_conflict")

    currency_required = metric in {MetricKind.MONETARY, MetricKind.PER_SHARE}
    required = (resolution.units, resolution.convention)
    if currency_required:
        required = (resolution.currency, *required)
    evidence = tuple(dict.fromkeys(item for decision in required for item in decision.evidence))
    if any(decision.status == "conflicting" or decision.conflicting for decision in required):
        return withhold("conflicting", "denomination_evidence_conflict")
    if any(decision.status != "verified" or not decision.supporting for decision in required):
        return withhold("unresolved", "denomination_evidence_unverified")
    if any(item not in resolution.candidates or not unit_evidence_applies(item, observation)
           for decision in required for item in decision.supporting):
        return withhold("conflicting", "denomination_evidence_not_applicable")

    code = resolution.currency.value
    unit = resolution.units.value
    convention = resolution.convention.value
    if convention != _CONVENTIONS.get(metric) or not unit:
        return withhold("unsupported", "unsupported_metric_convention")
    if currency_required and (not code or not re.fullmatch(r"[A-Z]{3}", code)):
        return withhold("invalid", "verified_currency_code_missing_or_invalid")
    if not currency_required and resolution.currency.status != "not_applicable":
        return withhold("conflicting", "unexpected_currency_for_nonmonetary_metric")
    if ((value.currency_verified and value.currency_code != code)
            or (value.units_verified and (
                value.reported_unit is not None and value.reported_unit != unit
                or value.unit_multiplier is not None and value.unit_multiplier != resolution.multiplier
            ))):
        return withhold("conflicting", "recorded_denomination_conflicts_with_verification")

    multiplier = resolution.multiplier
    if metric in {MetricKind.PERCENTAGE, MetricKind.RATIO}:
        normalized_unit = "percent" if metric == MetricKind.PERCENTAGE else "times"
        if unit != normalized_unit or multiplier is not None:
            return withhold("unsupported", "unexpected_scaling_for_rate_or_ratio")
        factor, method = Decimal(1), "preserve_verified_magnitude"
    else:
        expected = reporting_multiplier(metric, unit)
        if expected is None:
            return withhold("unsupported", "unsupported_reporting_unit")
        if multiplier is None:
            return withhold("unresolved", "verified_multiplier_missing")
        if not isinstance(multiplier, Decimal) or not multiplier.is_finite() or multiplier <= 0:
            return withhold("invalid", "invalid_reporting_multiplier")
        if multiplier != expected:
            return withhold("conflicting", "multiplier_disagrees_with_verified_unit")
        normalized_unit = {MetricKind.MONETARY: code, MetricKind.PER_SHARE: f"{code}/share",
                           MetricKind.SHARE_COUNT: "shares"}[metric]
        factor, method = Decimal(int(multiplier)), "multiply_by_verified_factor"

    replay = resolve_currency_units(observation, resolution.candidates)
    if (replay.currency, replay.units, replay.convention) != (
        resolution.currency, resolution.units, resolution.convention,
    ):
        return withhold("conflicting", "verified_claims_disagree_with_source_evidence")

    try:
        result = _multiply_exact(amount, factor)
        increment = _multiply_exact(Decimal((0, (1,), -scale)), factor)
    except (DecimalException, ValueError, OverflowError):
        return withhold("invalid", "exact_decimal_arithmetic_limit")

    enriched = replace(value, currency_code=code if currency_required else None,
                       currency_verified=currency_required, reported_unit=unit, unit_multiplier=multiplier,
                       units_verified=True, normalized_amount=result, normalized_unit=normalized_unit,
                       normalization_convention_version=NORMALIZATION_VERSION)
    trace = NormalizationTrace(method, convention, factor, increment, resolution.currency.evidence if currency_required else (),
                               resolution.units.evidence, resolution.convention.evidence)
    return NormalizationDecision(target, cell.raw_text, "normalized", enriched, trace, evidence=evidence)


def verify_normalization_trace(
    observation: FinancialObservation, resolution: CurrencyUnitResolution | None,
    decision: NormalizationDecision,
) -> bool:
    """Replay the transformation and compare exact Decimal representations and evidence."""
    expected = normalize_financial_value(observation, resolution)
    if expected.status != "normalized" or expected != decision:
        return False
    return all(left.as_tuple() == right.as_tuple() for left, right in (
        (expected.value.reported_amount, decision.value.reported_amount),
        (expected.value.normalized_amount, decision.value.normalized_amount),
        (expected.trace.displayed_increment, decision.trace.displayed_increment),
    ))
