"""Read financial text as exact decimals while retaining extraction decisions."""

import re
from dataclasses import dataclass
from decimal import Decimal
from typing import Literal

from src.financial.taxonomy import MetricKind
from src.ingestion.table_extractor import CellStatus, FinancialCell, ValueEligibility

ParsingStatus = Literal["parsed", "dash", "empty", "invalid", "withheld"]
ParsingMethod = Literal["plain", "western_grouped", "indian_grouped"]
SignNotation = Literal["unsigned", "explicit_plus", "explicit_minus", "parentheses"]
_STATUSES = {"reported", "zero", "dash", "empty", "ambiguous", "failed"}
_DASHES = {"-", "–", "—", "−"}
_MINUSES = {"-", "−", "﹣", "－"}
_PLAIN = re.compile(r"[0-9]+")
_WESTERN = re.compile(r"[0-9]{1,3}(?:,[0-9]{3})+")
_INDIAN = re.compile(r"[0-9]{1,2}(?:,[0-9]{2})+,[0-9]{3}")
_NONFINITE = re.compile(r"(?:s?nan|inf(?:inity)?|∞)", re.I)


@dataclass(frozen=True)
class FinancialParsingResult:
    """A reading of one raw value. Parsing never changes source eligibility."""

    raw_text: str | None
    extraction_status: CellStatus
    status: ParsingStatus
    amount: Decimal | None = None
    reported_scale: int | None = None
    method: ParsingMethod | None = None
    sign_notation: SignNotation | None = None
    unit_marker: Literal["%"] | None = None
    metric_kind: MetricKind | None = None
    source_eligibility: ValueEligibility | None = None
    review_reasons: tuple[str, ...] = ()

    @property
    def ingestion_eligible(self) -> bool | None:
        """Expose the original decision, including when no decision was supplied."""
        return self.source_eligibility.eligible if self.source_eligibility is not None else None


def parse_financial_value(
    raw_text: str | None,
    extraction_status: CellStatus,
    *,
    metric_kind: MetricKind | None = None,
    source_eligibility: ValueEligibility | None = None,
) -> FinancialParsingResult:
    """Parse a dot-decimal financial token without interpreting currency or scale."""
    if extraction_status not in _STATUSES:
        raise ValueError(f"Unknown extraction status: {extraction_status!r}")
    if metric_kind is not None and not isinstance(metric_kind, MetricKind):
        raise ValueError("Metric kind must be a MetricKind.")

    text = (raw_text or "").strip()
    marker = "%" if "%" in text else None

    def outcome(status: ParsingStatus, *reasons: str) -> FinancialParsingResult:
        return FinancialParsingResult(
            raw_text, extraction_status, status, unit_marker=marker, metric_kind=metric_kind,
            source_eligibility=source_eligibility, review_reasons=reasons,
        )

    if extraction_status in {"ambiguous", "failed"}:
        return outcome("withheld", f"source_extraction_{extraction_status}")
    if extraction_status == "empty" and not text:
        return outcome("empty")
    if extraction_status == "dash" and text in _DASHES:
        return outcome("dash")
    if extraction_status in {"empty", "dash"} or not text or text in _DASHES:
        return outcome("invalid", "extraction_status_text_mismatch")

    sign: SignNotation = "unsigned"
    if text.startswith("("):
        if not text.endswith(")"):
            return outcome("invalid", "unbalanced_parentheses")
        sign, text = "parentheses", text[1:-1]
    elif text[0] in _MINUSES or text.startswith("+"):
        sign = "explicit_plus" if text[0] == "+" else "explicit_minus"
        text = text[1:]
    if "(" in text or ")" in text:
        return outcome("invalid", "unbalanced_or_nested_parentheses")
    if text and (text[0] in _MINUSES or text[0] == "+"):
        return outcome("invalid", "conflicting_signs")
    if marker:
        if not text.endswith("%") or text.count("%") != 1:
            return outcome("invalid", "unsupported_unit_marker_placement")
        if metric_kind is not MetricKind.PERCENTAGE:
            return outcome("withheld", "percentage_metric_context_required")
        text = text[:-1].rstrip()
    if _NONFINITE.fullmatch(text):
        return outcome("invalid", "nonfinite_value")
    if text.count(".") > 1:
        return outcome("invalid", "multiple_decimal_points")
    integer, dot, fraction = text.partition(".")
    if dot and not _PLAIN.fullmatch(fraction):
        return outcome("invalid", "invalid_decimal_fraction")

    method: ParsingMethod
    if _PLAIN.fullmatch(integer):
        method = "plain"
    elif _WESTERN.fullmatch(integer):
        method = "western_grouped"
    elif _INDIAN.fullmatch(integer):
        method = "indian_grouped"
    else:
        reason = "invalid_digit_grouping_or_decimal_separator" if "," in integer else "invalid_numeric_token"
        return outcome("invalid", reason)

    prefix = "-" if sign in {"parentheses", "explicit_minus"} else ""
    amount = Decimal(prefix + integer.replace(",", "") + dot + fraction)
    if extraction_status == "zero" and not amount.is_zero():
        return outcome("invalid", "extraction_zero_mismatch")
    return FinancialParsingResult(
        raw_text, extraction_status, "parsed", amount, len(fraction), method, sign, marker,
        metric_kind, source_eligibility,
    )


def parse_financial_cell(
    cell: FinancialCell, *, metric_kind: MetricKind | None = None,
) -> FinancialParsingResult:
    """Read a cell without mutating its raw text, status, or eligibility."""
    return parse_financial_value(
        cell.raw_text, cell.status, metric_kind=metric_kind, source_eligibility=cell.eligibility,
    )
