"""Resolve reporting dates from explicit column, statement and fiscal evidence."""

import re
from dataclasses import dataclass
from datetime import date
from typing import Literal

from src.financial.models import ReportingPeriod
from src.financial.taxonomy import CanonicalAccount, PeriodKind, PeriodSemantics
from src.ingestion.statement_detector import StatementType
from src.ingestion.table_extractor import SourceText

PeriodText = SourceText | str
ColumnContext = Literal["current", "comparative"]
ResolutionStatus = Literal["resolved", "partial", "ambiguous", "unresolved"]
_MONTHS = ("January February March April May June July August September October November December").split()
_MONTH_NUMBERS = {name.casefold(): number for number, full in enumerate(_MONTHS, 1)
                  for name in (full, full[:3])}
_MONTH_NUMBERS["sept"] = 9
_DAY_MONTH = re.compile(r"([0-9]{1,2})[ -]([A-Za-z]+)\.?(?:, ?|[ -])([0-9]{4})")
_MONTH_DAY = re.compile(r"([A-Za-z]+)\.? ([0-9]{1,2})(?:, ?| )([0-9]{4})")
_ISO = re.compile(r"[0-9]{4}-[0-9]{2}-[0-9]{2}")
_AS_OF = re.compile(r"^as (?:at|of|on) ", re.I)
_ENDED = re.compile(
    r"^(?:for (?:the )?)?(?:(?:fiscal |financial )?(?:year|period|quarter)|"
    r"(?:[0-9]+|three|six|nine|twelve) months?) end(?:ed|ing) ", re.I,
)
_STATEMENT_END = re.compile(
    r"\b(?:as (?:at|of|on)|for (?:the )?(?:(?:fiscal |financial )?(?:year|period|quarter)|"
    r"(?:[0-9]+|three|six|nine|twelve) months?) end(?:ed|ing)) (?P<date>.+)$", re.I,
)
_STATEMENT_RANGE = re.compile(r"\b(from (?=[0-9]|[A-Za-z]+\.? [0-9]).+)$", re.I)


@dataclass(frozen=True)
class FiscalPeriodEvidence:
    """A caller-verified interval and the evidence for both boundaries."""

    start: date
    end: date
    source: PeriodText


@dataclass(frozen=True)
class ColumnLocation:
    """Identity of a source column within a logical table and statement set."""

    statement_set_key: str
    statement_id: str
    table_key: str
    column_id: str
    page_number: int

    @property
    def column_key(self) -> tuple[str, str, str, str]:
        return self.statement_set_key, self.statement_id, self.table_key, self.column_id


@dataclass(frozen=True)
class ContinuationColumn:
    """Prior column evidence, usable only with an explicit continuation link."""

    location: ColumnLocation
    header: PeriodText


@dataclass(frozen=True)
class PeriodEvidence:
    statement_type: StatementType
    column_header: PeriodText | None = None
    statement_heading: PeriodText | None = None
    statement_set_end: date | str | None = None
    account: CanonicalAccount | None = None
    period_semantics: PeriodSemantics | None = None
    column_context: ColumnContext | None = None
    fiscal_periods: tuple[FiscalPeriodEvidence, ...] = ()
    location: ColumnLocation | None = None
    continued_from_page: int | None = None
    continuation_column: ContinuationColumn | None = None


@dataclass(frozen=True)
class PeriodResolution:
    period: ReportingPeriod
    evidence: PeriodEvidence
    status: ResolutionStatus
    method: tuple[str, ...] = ()
    review_reasons: tuple[str, ...] = ()


def _text(evidence: PeriodText | None) -> str:
    return " ".join((evidence.raw_text if isinstance(evidence, SourceText) else evidence or "").split())


def parse_reporting_date(text: str) -> date | None:
    """Parse a full English month-name or ISO date. Never guess numeric order."""
    text = " ".join(text.split())
    try:
        if _ISO.fullmatch(text):
            return date.fromisoformat(text)
        if match := _DAY_MONTH.fullmatch(text):
            day, month, year = match.groups()
        elif match := _MONTH_DAY.fullmatch(text):
            month, day, year = match.groups()
        else:
            return None
        return date(int(year), _MONTH_NUMBERS[month.casefold()], int(day))
    except (KeyError, ValueError):
        return None


def _column_dates(text: str) -> tuple[date | None, date | None, PeriodKind | None]:
    if _AS_OF.match(text):
        return None, parse_reporting_date(_AS_OF.sub("", text)), PeriodKind.INSTANT
    if _ENDED.match(text):
        return None, parse_reporting_date(_ENDED.sub("", text)), PeriodKind.INTERVAL
    parts = re.split(r"\s+(?:to|through|[-–—])\s+", re.sub(r"^from ", "", text, flags=re.I), flags=re.I)
    if len(parts) == 2:
        return parse_reporting_date(parts[0]), parse_reporting_date(parts[1]), PeriodKind.INTERVAL
    return None, parse_reporting_date(text), None


def _validated_continuation(evidence: PeriodEvidence) -> ContinuationColumn | None:
    previous, current = evidence.continuation_column, evidence.location
    if (previous and current and all(current.column_key)
            and previous.location.column_key == current.column_key
            and 0 < previous.location.page_number < current.page_number
            and evidence.continued_from_page == previous.location.page_number):
        return previous
    return None


def resolve_reporting_period(evidence: PeriodEvidence) -> PeriodResolution:
    """Resolve only source-supported dates, independently of financial approval."""
    account = evidence.account
    semantics = evidence.period_semantics or (account.period_semantics if account else None)
    default = {"balance_sheet": PeriodSemantics.AS_OF, "profit_and_loss": PeriodSemantics.INTERVAL}
    header = evidence.column_header
    methods: list[str] = []
    context = evidence.column_context

    def result(
        status: ResolutionStatus, reason: str | None = None,
        *, start: date | None = None, end: date | None = None,
    ) -> PeriodResolution:
        kind = semantics.kind if semantics else None
        period = ReportingPeriod(
            kind=kind, start=start, end=end,
            header=header if isinstance(header, SourceText) else None,
            column_context=context, instant_role=semantics if kind is PeriodKind.INSTANT else None,
        )
        return PeriodResolution(period, evidence, status, tuple(methods), (reason,) if reason else ())

    if (account and (account.statement_type != evidence.statement_type
                     or account.period_semantics is not semantics)
            or (evidence.statement_type in default and semantics is not None
                and semantics is not default[evidence.statement_type])):
        return result("ambiguous", "conflicting_account_period_semantics")
    semantics = semantics or default.get(evidence.statement_type)
    if evidence.statement_type == "notes" or semantics is None:
        return result("unresolved", "period_semantics_missing")

    own_text = _text(header)
    previous = _validated_continuation(evidence) if evidence.continuation_column else None
    if not own_text and evidence.continuation_column:
        if previous is None:
            return result("ambiguous", "unverified_continuation_column")
        header = previous.header
        methods.append("verified_continuation_column")
    elif own_text:
        methods.append("column_header")

    text = _text(header)
    start, end, header_kind = _column_dates(text)
    if text and (end is None or (header_kind is PeriodKind.INTERVAL and not _ENDED.match(text) and start is None)):
        return result("unresolved", "unreadable_column_period")
    if start and end and start > end:
        return result("ambiguous", "reversed_reporting_interval")
    if semantics is PeriodSemantics.AS_OF and header_kind is PeriodKind.INTERVAL:
        return result("ambiguous", "column_period_kind_conflicts_with_account")
    if semantics is PeriodSemantics.INTERVAL and header_kind is PeriodKind.INSTANT:
        return result("ambiguous", "column_period_kind_conflicts_with_account")
    if previous and own_text:
        prior_start, prior_end, prior_kind = _column_dates(_text(previous.header))
        if (prior_end is not None and end != prior_end
                or prior_start is not None and start is not None and start != prior_start
                or prior_kind is not None and header_kind is not None and prior_kind is not header_kind):
            return result("ambiguous", "conflicting_continuation_period")

    heading_text = _text(evidence.statement_heading)
    heading_match = _STATEMENT_END.search(heading_text)
    heading_start = None
    heading_end = parse_reporting_date(heading_match["date"]) if heading_match else None
    if heading_match and heading_end is None:
        return result("unresolved", "unreadable_statement_heading_period")
    if range_match := _STATEMENT_RANGE.search(heading_text):
        heading_start, heading_end, _ = _column_dates(range_match[1])
        if heading_start is None or heading_end is None:
            return result("unresolved", "unreadable_statement_heading_period")
        if heading_start > heading_end:
            return result("ambiguous", "reversed_statement_interval")
    set_end = evidence.statement_set_end
    if isinstance(set_end, str):
        set_end = parse_reporting_date(set_end)
        if set_end is None:
            return result("unresolved", "unreadable_statement_set_period")
    if heading_end is not None and set_end is not None and heading_end != set_end:
        return result("ambiguous", "conflicting_statement_period_anchors")
    anchor = heading_end or set_end
    if end is None and context == "current" and anchor is not None:
        end = anchor
        methods.append("statement_heading" if heading_end else "statement_set_anchor")
    if end is None:
        return result("unresolved", "reporting_end_not_established")
    if anchor:
        inferred: ColumnContext | None = "current" if end == anchor else "comparative" if end < anchor else None
        if inferred is None or (context is not None and inferred != context):
            return result("ambiguous", "column_context_conflicts_with_period_anchor")
        context = inferred

    if semantics in {PeriodSemantics.AS_OF, PeriodSemantics.CLOSING}:
        return result("resolved", end=end)
    matching = [explicit for explicit in evidence.fiscal_periods if explicit.end == end]
    if any(explicit.start > end or not _text(explicit.source) for explicit in matching):
        return result("ambiguous", "invalid_explicit_fiscal_period")
    starts = {explicit.start for explicit in matching}
    if start:
        starts.add(start)
    if heading_start is not None and end == heading_end:
        starts.add(heading_start)
        methods.append("statement_heading_interval")
    if len(starts) > 1:
        return result("ambiguous", "conflicting_interval_starts")
    if matching:
        methods.append("explicit_fiscal_period")
    confirmed_start = next(iter(starts), None)
    if semantics is PeriodSemantics.OPENING:
        if confirmed_start is None:
            return result("unresolved", "opening_date_not_established")
        return result("resolved", end=confirmed_start)
    if confirmed_start is None:
        return result("partial", "interval_start_not_established", end=end)
    return result("resolved", start=confirmed_start, end=end)
