"""Evaluate source-scoped accounting identities without selecting or approving records."""

import re
from collections import defaultdict
from dataclasses import dataclass
from datetime import date
from decimal import Context, Decimal, DecimalException, MAX_EMAX, MIN_EMIN, ROUND_HALF_EVEN, Rounded
from hashlib import sha256
from typing import Literal

from src.financial.taxonomy import ACCOUNTS_BY_CODE, MetricKind, PeriodSemantics
from src.financial.validation.comparative_analysis import ComparativeInput, assess_comparability
from src.financial.validation.currency_units import observation_target
from src.financial.validation.models import ValidationEvidence, ValidationTarget

Status = Literal["exact", "within_tolerance", "discrepancy", "missing", "ambiguous",
                 "incompatible", "unresolved_period", "not_applicable", "execution_error"]
Term = tuple[str, int]


@dataclass(frozen=True)
class ReconciliationRule:
    rule_id: str
    statement: str
    reported: str
    terms: tuple[Term, ...]
    requires_layout: bool = False
    optional: tuple[str, ...] = ()
    window: str | None = None
    same_block: bool = False

    @property
    def description(self) -> str:
        operands = " ".join(f"{coefficient:+d} × {ACCOUNTS_BY_CODE[code].name}" for code, coefficient in self.terms)
        return f"{ACCOUNTS_BY_CODE[self.reported].name} equals {operands}."

    def __post_init__(self):
        codes = [code for code, _ in self.terms] + list(self.optional)
        if not self.rule_id or not self.terms or len(set(codes)) != len(codes) or self.reported in codes:
            raise ValueError("An equation requires distinct operands and a distinct reported result.")
        if any(code not in ACCOUNTS_BY_CODE or ACCOUNTS_BY_CODE[code].statement_type != self.statement
               for code in (*codes, self.reported)):
            raise ValueError("An equation requires known accounts from the declared statement.")
        if any(type(factor) is not int or factor == 0 for _, factor in self.terms):
            raise ValueError("Coefficients must be nonzero integers.")
        if self.window is not None and self.window not in codes:
            raise ValueError("A stock-flow period anchor must belong to the equation.")
        for code, coefficient in self.terms:
            total = ACCOUNTS_BY_CODE[code]
            if total.line_kind not in {"subtotal", "total"}:
                continue
            for other, other_coefficient in self.terms:
                component = ACCOUNTS_BY_CODE[other]
                included_category = (component.category.startswith(total.category + ".")
                                     or self.statement == "balance_sheet" and component.category == total.category)
                if other != code and coefficient * other_coefficient > 0 and included_category:
                    raise ValueError("Do not add a subtotal and its underlying components together.")


RULES = (
    ReconciliationRule("bs.equation", "balance_sheet", "total_assets", (("total_equity_and_liabilities", 1),)),
    ReconciliationRule("bs.equity_liabilities", "balance_sheet", "total_assets",
                       (("total_equity", 1), ("total_liabilities", 1))),
    ReconciliationRule("bs.asset_maturity", "balance_sheet", "total_assets",
                       (("total_current_assets", 1), ("total_noncurrent_assets", 1))),
    ReconciliationRule("bs.liability_maturity", "balance_sheet", "total_liabilities",
                       (("total_current_liabilities", 1), ("total_noncurrent_liabilities", 1))),
    ReconciliationRule("bs.equity", "balance_sheet", "total_equity", (("equity_share_capital", 1), ("other_equity", 1)), True),
    ReconciliationRule("pl.income", "profit_and_loss", "total_income", (("revenue", 1), ("other_income", 1))),
    ReconciliationRule("pl.expenses", "profit_and_loss", "total_expenses", (
        ("material_costs", 1), ("inventory_changes", 1), ("employee_benefits", 1), ("finance_costs", 1),
        ("depreciation_amortization", 1), ("other_expenses", 1)), True),
    ReconciliationRule("pl.before_tax", "profit_and_loss", "profit_before_tax",
                       (("total_income", 1), ("total_expenses", -1)), True),
    ReconciliationRule("pl.after_tax", "profit_and_loss", "net_income",
                       (("profit_before_tax", 1), ("current_tax", -1), ("deferred_tax_expense", -1)),
                       True, ("prior_year_tax",)),
    ReconciliationRule("cf.operating", "cash_flow", "cf_operating_cash",
                       (("cf_cash_generated_from_operations", 1), ("cf_income_taxes_paid", 1)), True),
    ReconciliationRule("cf.net", "cash_flow", "cf_net_cash_change",
                       (("cf_operating_cash", 1), ("cf_investing_cash", 1), ("cf_financing_cash", 1)), True),
    ReconciliationRule("cf.rollforward", "cash_flow", "cf_closing_cash",
                       (("cf_opening_cash", 1), ("cf_net_cash_change", 1)), True, window="cf_net_cash_change"),
    ReconciliationRule("cf.supporting_closing", "cash_flow", "cf_closing_cash", (("cf_cash_breakdown_closing", 1),)),
    ReconciliationRule("cf.supporting_components", "cash_flow", "cf_cash_breakdown_closing",
                       (("cf_cash_on_hand_component", 1),), True,
                       ("cf_bank_balance_component", "cf_current_account_component", "cf_cash_credit_component"),
                       same_block=True),
    ReconciliationRule("cf.borrowings", "cash_flow", "cf_debt_reconciliation_closing", (
        ("cf_debt_reconciliation_opening", 1), ("cf_debt_reconciliation_proceeds", 1),
        ("cf_debt_reconciliation_repayments", -1), ("cf_debt_fair_value_adjustment", 1)), True,
        ("cf_debt_reconciliation_current_proceeds", "cf_debt_reconciliation_current_net"),
        "cf_debt_reconciliation_repayments", same_block=True),
)


@dataclass(frozen=True)
class StatementContext:
    document_id: str
    statement_set_key: str
    statement_id: str
    statement: str
    designation: str | None
    run_id: int | None = None


@dataclass(frozen=True)
class ReviewedLayout:
    """Period-specific evidence of equation completeness and presented signs."""

    context: StatementContext
    rule_id: str
    source: tuple[ValidationEvidence, ...]
    optional_terms: tuple[Term, ...] = ()
    # For explicit source convention only. A general display legend alone is insufficient.
    nearest_rounding: ValidationEvidence | None = None
    rounding_scale: int | None = None


@dataclass(frozen=True)
class SelectedInput:
    target: ValidationTarget
    account: str
    page: int
    bbox: tuple[float, float, float, float]
    raw: str
    reported: Decimal
    scale: int
    amount: Decimal
    increment: Decimal
    factor: Decimal
    coefficient: int
    evidence: tuple[ValidationEvidence, ...]


@dataclass(frozen=True)
class ReconciliationResult:
    finding_id: str
    rule_id: str
    context: StatementContext
    outcome: Status
    participants: tuple[ValidationTarget, ...]
    inputs: tuple[SelectedInput, ...] = ()
    expected: Decimal | None = None
    reported: Decimal | None = None
    residual: Decimal | None = None
    absolute_residual: Decimal | None = None
    relative_residual: Decimal | None = None
    tolerance: Decimal | None = None
    unit: str | None = None
    reasons: tuple[str, ...] = ()
    evidence: tuple[ValidationEvidence, ...] = ()
    period_start: date | None = None
    period_end: date | None = None
    entity: str | None = None
    scope: str | None = None

    @property
    def severity(self) -> str:
        if self.outcome == "execution_error":
            return "execution_error"
        if self.outcome in {"exact", "within_tolerance", "not_applicable"}:
            return "informational"
        return "blocking"


@dataclass(frozen=True)
class ObservationReconciliation:
    target: ValidationTarget
    findings: tuple[ReconciliationResult, ...]

    def __post_init__(self):
        if any(self.target not in result.participants or result.outcome == "not_applicable" for result in self.findings):
            raise ValueError("A reconciliation must identify the observation as a participant.")


def statement_context(item: ComparativeInput) -> StatementContext:
    source = item.observation.source
    return StatementContext(source.document_id, source.statement_set_key, source.statement_id,
                            item.observation.statement_type, item.observation.period.column_context,
                            source.ingestion_run_id)


def _owned(evidence: ValidationEvidence, context: StatementContext) -> bool:
    target = evidence.target
    return (evidence.basis == "explicit_source" and evidence.page_number is not None
            and (target.document_id, target.statement_set_key) == (context.document_id, context.statement_set_key)
            and target.statement_id in {None, context.statement_id}
            and target.ingestion_run_id in {None, context.run_id}
            and target.block_id is None)


def _compute(
    rule: ReconciliationRule, context: StatementContext, candidates: dict[str | None, list[ComparativeInput]],
    layout: ReviewedLayout | None,
) -> ReconciliationResult:
    identifier = sha256(repr((rule.rule_id, context)).encode()).hexdigest()
    evidence = ()
    terms = rule.terms
    participants = ()
    context_dates = {}

    def result(outcome, *reasons, **values):
        return ReconciliationResult(identifier, rule.rule_id, context, outcome, participants,
                                    reasons=reasons, evidence=evidence, **(context_dates | values))

    codes = (rule.reported, *(code for code, _ in terms), *rule.optional)
    present = [item for code in codes for item in candidates.get(code, ())]
    participants = tuple(observation_target(item.observation) for item in present)
    if not present:
        return result("not_applicable", "no_known_operands")
    if layout:
        evidence = layout.source
        additions = [code for code, _ in layout.optional_terms]
        if (not evidence or not all(_owned(item, context) for item in evidence)
                or len(set(additions)) != len(additions)
                or any(code not in rule.optional or type(coefficient) is not int or coefficient == 0
                       for code, coefficient in layout.optional_terms)
                or any(candidates.get(code) and code not in additions for code in rule.optional)):
            return result("incompatible", "layout_evidence_or_optional_terms_incompatible")
        terms += layout.optional_terms
    required = (rule.reported, *(code for code, _ in terms))
    present = [item for code in required for item in candidates.get(code, ())]
    participants = tuple(observation_target(item.observation) for item in present)
    reported_candidates = candidates.get(rule.reported, ())
    if len(reported_candidates) == 1:
        period = reported_candidates[0].fiscal.period
        context_dates = {"period_start": period.start, "period_end": period.end}
    if any(len(candidates.get(code, ())) > 1 for code in required):
        return result("ambiguous", "multiple_source_candidates")
    missing = tuple(code for code in required if not candidates.get(code))
    if any(item.fiscal.status != "verified" for item in present):
        return result("unresolved_period", "verified_fiscal_evidence_required", *missing)
    if missing:
        return result("missing", *missing)
    if rule.requires_layout and layout is None:
        return result("missing", "reviewed_equation_presentation_required")
    if context.designation not in {"current", "comparative"}:
        return result("unresolved_period", "source_column_designation_required")
    if rule.same_block and len({item.observation.source.block_id for item in present}) != 1:
        return result("incompatible", "supporting_disclosure_block_mismatch")

    selected = {code: candidates[code][0] for code in required}
    checked = {code: assess_comparability(item) for code, item in selected.items()}
    if any(check.key is None for check in checked.values()):
        return result("incompatible", *(reason for check in checked.values() for reason in check.reasons))
    keys = [check.key for check in checked.values()]
    dimensions = {(k.entity, k.scope, k.currency, k.unit, k.metric, k.dimensions) for k in keys}
    if len(dimensions) != 1 or keys[0].metric is not MetricKind.MONETARY:
        return result("incompatible", "entity_scope_currency_unit_metric_or_disclosure_mismatch")

    anchor = checked[rule.window or rule.reported].key
    for key in keys:
        actual = anchor.start if key.semantics is PeriodSemantics.OPENING and rule.window else anchor.end
        if (key.end != actual or key.semantics is PeriodSemantics.INTERVAL and key.start != anchor.start
                or rule.window is None and key.period_kind != anchor.period_kind):
            return result("incompatible", "accounting_period_or_stock_flow_boundary_mismatch")

    operands = []
    for code, coefficient in (*terms, (rule.reported, -1)):
        member = checked[code].value
        trace = selected[code].normalization.trace
        proof = tuple(dict.fromkeys((*selected[code].fiscal.evidence, *trace.currency_evidence,
                                    *trace.unit_evidence, *trace.convention_evidence)))
        operands.append(SelectedInput(member.target, code, member.page, member.bbox, member.raw,
                                      member.reported, member.scale, member.amount, member.displayed_increment,
                                      member.factor, coefficient, proof))
    try:
        high = max(number.adjusted() for term in operands for number in (term.amount, term.increment))
        low = min(number.as_tuple().exponent for term in operands for number in (term.amount, term.increment))
        precision = high - low + len(str(sum(abs(term.coefficient) for term in operands))) + 4
        exact = Context(prec=precision, Emax=MAX_EMAX, Emin=MIN_EMIN)
        exact.traps[Rounded] = True
        expected = Decimal(0)
        for term in operands[:-1]:
            expected = exact.add(expected, exact.multiply(term.amount, Decimal(term.coefficient)))
        reported = operands[-1].amount
        residual = exact.subtract(expected, reported)
        absolute = residual.copy_abs()
        relative = (Context(prec=34, rounding=ROUND_HALF_EVEN, Emax=MAX_EMAX, Emin=MIN_EMIN)
                    .divide(absolute, reported.copy_abs()) if reported else None)
        tolerance = None
        rounding = layout.nearest_rounding if layout else None
        scale_matches = layout and layout.rounding_scale is not None and all(
            term.scale == layout.rounding_scale for term in operands
        )
        nearest = rounding and re.search(r"\bnearest\b", rounding.excerpt, re.I)
        displayed = rounding and re.search(r"\bnearest displayed increment\b", rounding.excerpt, re.I)
        if nearest and _owned(rounding, context) and (scale_matches or displayed):
            bound = Decimal(0)
            for term in operands:
                bound = exact.add(bound, exact.multiply(term.increment, Decimal(abs(term.coefficient))))
            tolerance = exact.divide(bound, Decimal(2))
            evidence += (rounding,)
    except (DecimalException, ValueError, OverflowError):
        return result("execution_error", "exact_decimal_arithmetic_limit", inputs=tuple(operands))

    outcome = "exact" if residual == 0 else "within_tolerance" if tolerance is not None and absolute <= tolerance else "discrepancy"
    reasons = () if residual == 0 else ("source_rounding_unverified",) if tolerance is None else (
        ("compatible_with_nearest_increment_rounding",) if outcome == "within_tolerance" else ("residual_exceeds_supported_bound",)
    )
    return result(outcome, *reasons, inputs=tuple(operands), expected=expected, reported=reported, residual=residual,
                  absolute_residual=absolute, relative_residual=relative, tolerance=tolerance, unit=anchor.unit,
                  period_start=anchor.start, period_end=anchor.end, entity=anchor.entity, scope=anchor.scope)


def reconcile(
    items: tuple[ComparativeInput, ...], *, rules: tuple[ReconciliationRule, ...] = RULES,
    layouts: tuple[ReviewedLayout, ...] = (),
) -> tuple[ReconciliationResult, ...]:
    """Evaluate each rule in a report, set, statement, run and source column."""
    if len({rule.rule_id for rule in rules}) != len(rules):
        raise ValueError("Reconciliation rules must have unique identifiers.")
    indexed = {}
    for layout in layouts:
        key = layout.context, layout.rule_id
        if key in indexed:
            raise ValueError("Multiple reviewed layouts for one rule and source context.")
        indexed[key] = layout
    groups = defaultdict(lambda: defaultdict(list))
    for item in sorted(items, key=lambda item: repr(observation_target(item.observation))):
        groups[statement_context(item)][item.observation.canonical_account_code].append(item)
    return tuple(_compute(rule, context, candidates, indexed.get((context, rule.rule_id)))
                 for context, candidates in sorted(groups.items(), key=lambda pair: repr(pair[0]))
                 for rule in rules if rule.statement == context.statement)


def index_reconciliations(items: tuple[ComparativeInput, ...], results: tuple[ReconciliationResult, ...]
                          ) -> dict[ValidationTarget, ObservationReconciliation]:
    by_target = defaultdict(list)
    for result in results:
        if result.outcome != "not_applicable":
            for target in dict.fromkeys(result.participants):
                by_target[target].append(result)
    return {target: ObservationReconciliation(target, tuple(by_target[target]))
            for target in (observation_target(item.observation) for item in items)}
