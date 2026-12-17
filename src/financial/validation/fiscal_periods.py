"""Verify fiscal boundaries against the source without rewriting draft periods."""

import re
from dataclasses import dataclass, replace
from datetime import date, timedelta
from typing import Literal

from src.financial.models import FinancialObservation, ReportingPeriod
from src.financial.period_resolver import FiscalPeriodEvidence, PeriodEvidence, parse_reporting_date, resolve_reporting_period
from src.financial.taxonomy import ACCOUNTS_BY_CODE, PeriodKind, PeriodSemantics
from src.financial.validation.currency_units import observation_target
from src.financial.validation.models import ValidationEvidence, ValidationTarget
from src.ingestion.pipeline import IngestionResult
from src.ingestion.table_extractor import SourceText

Status = Literal["verified", "unverified", "partial", "unresolved", "conflicting"]
MonthDay = tuple[int, int]
_MONTH_DAY = r"(?:\d{1,2}(?:st|nd|rd|th)?\s+[A-Za-z]+|[A-Za-z]+\s+\d{1,2}(?:st|nd|rd|th)?)"
_DATE = rf"(?:\d{{4}}-\d{{2}}-\d{{2}}|{_MONTH_DAY},?\s+\d{{4}})"
_CALENDAR = re.compile(
    rf"\b(?:the\s+)?financial year of the (?:company|group) is\s+(?:from\s+)?"
    rf"(?P<start>{_MONTH_DAY})\s+to\s+(?P<end>{_MONTH_DAY})(?=[.\s]|$)", re.I,
)
_REPORT_INTERVAL = re.compile(
    rf"\bFinancial year for which reporting is being done\s*:?\s*(?:from\s+)?"
    rf"(?P<start>{_DATE})\s+to\s+(?P<end>{_DATE})", re.I,
)
_EXCEPTION = re.compile(
    r"\b(?:shortened|extended|transitional)\s+(?:financial|fiscal|reporting)\s+year\b|"
    r"\b(?:change|changed)\s+(?:in\s+)?(?:the\s+)?(?:financial|fiscal)\s+year[- ]end\b|"
    r"\b5[23][ -]week\s+(?:fiscal|financial|reporting)\s+year\b", re.I,
)
_BEGINNING = re.compile(r"\bat the (?:beginning|start) of the (?:financial |fiscal )?(?:year|period)\b", re.I)


@dataclass(frozen=True)
class FiscalDeclaration:
    """A scoped calendar, bounded interval, opening date or exception warning."""

    source: ValidationEvidence
    kind: Literal["calendar", "interval", "opening_date", "previous_close", "exception"]
    start: date | None = None
    end: date | None = None
    annual_start: MonthDay | None = None
    annual_end: MonthDay | None = None


@dataclass(frozen=True)
class FiscalColumn:
    """The physically associated value column and any nearby temporal header."""

    source: ValidationEvidence
    header: SourceText
    mode: Literal["annual", "instant", "unknown"] = "unknown"
    qualifier: ValidationEvidence | None = None
    reporting_end: date | None = None
    anchor: ValidationEvidence | None = None


@dataclass(frozen=True)
class FiscalPeriodDecision:
    target: ValidationTarget
    original: ReportingPeriod
    period: ReportingPeriod
    status: Status
    method: str
    evidence: tuple[ValidationEvidence, ...] = ()
    conflicts: tuple[ValidationEvidence, ...] = ()
    convention: FiscalDeclaration | None = None
    review_reasons: tuple[str, ...] = ()


def _parse(text: str) -> date | None:
    return parse_reporting_date(re.sub(r"(?<=\d)(?:st|nd|rd|th)\b", "", text, flags=re.I))


def _month_day(text: str) -> MonthDay | None:
    parsed = _parse(f"{text} 2000")
    return (parsed.month, parsed.day) if parsed else None


def collect_fiscal_declarations(ingestion: IngestionResult) -> tuple[FiscalDeclaration, ...]:
    """Collect issuer-wide evidence only when exactly one statement set owns it."""
    document = ingestion.document
    if not document or len(ingestion.statement_sets) != 1:
        return ()
    group = ingestion.statement_sets[0]
    if not group.statement_set_key or not group.reporting_entity:
        return ()
    target = ValidationTarget(document.file_id, group.statement_set_key)
    result = []
    for page in document.pages:
        for pattern, kind in ((_CALENDAR, "calendar"), (_REPORT_INTERVAL, "interval"), (_EXCEPTION, "exception")):
            for match in pattern.finditer(page.text):
                evidence = ValidationEvidence(target, "fiscal_period", "explicit_source", f"source_{kind}",
                                              match[0], page.page_number)
                if kind == "calendar":
                    # Do not mistake a full start date for a recurring convention.
                    if re.search(r"^,?\s*\d{4}\b", page.text[match.end():]):
                        continue
                    start, end = _month_day(match["start"]), _month_day(match["end"])
                    if start and end:
                        result.append(FiscalDeclaration(evidence, kind, annual_start=start, annual_end=end))
                elif kind == "interval":
                    start, end = _parse(match["start"]), _parse(match["end"])
                    if start and end and start <= end:
                        result.append(FiscalDeclaration(evidence, kind, start, end))
                else:
                    result.append(FiscalDeclaration(evidence, kind))
    return tuple(dict.fromkeys(result))


def collect_fiscal_columns(ingestion: IngestionResult) -> dict[ValidationTarget, FiscalColumn]:
    """Read each block's own value headers. Never copy a date from another block."""
    anchors = {}
    for group in ingestion.statement_sets:
        key = group.statement_set_key
        if not key or not ingestion.document_id:
            continue
        end = parse_reporting_date(group.period_end or "")
        heading = next((hit for hit in group.detections if hit.statement_type != "notes"
                        and any(_parse(match[0]) == end for match in re.finditer(_DATE, hit.heading))), None) if end else None
        anchor = (ValidationEvidence(ValidationTarget(ingestion.document_id, key), "fiscal_period",
                                     "explicit_source", "statement_set_heading",
                                     heading.heading, heading.page_number) if heading else None)
        anchors[key] = end, anchor
    result = {}
    for statement in ingestion.financial_statements:
        key = statement.statement_set_key
        if key not in anchors or statement.document_id != ingestion.document_id:
            continue
        for block in statement.blocks:
            headers = [header for header in block.header_fragments
                       if block.bbox and header.bbox[1] <= block.bbox[1] + 3]
            qualifiers = []
            for header in headers:
                raw = " ".join(header.raw_text.split())
                if re.fullmatch(r"(?:year ended\s*)+", raw, flags=re.I):
                    qualifiers.append(("annual", header))
                elif re.fullmatch(r"(?:as (?:at|of|on)\s*)+", raw, flags=re.I):
                    qualifiers.append(("instant", header))
            value_headers = [column.period_header for column in block.columns
                             if column.role == "value" and column.period_header]
            for column in block.columns:
                header = column.period_header
                if column.role != "value" or not header or header not in block.header_fragments and not any(
                    line.bbox[1] <= header.bbox[1] <= line.bbox[3]
                    and line.bbox[0] <= header.bbox[0] <= header.bbox[2] <= line.bbox[2] + 1
                    for line in block.header_fragments
                ):
                    continue
                target = ValidationTarget(statement.document_id, key, statement.statement_id,
                                          block.block_id, column_id=column.column_id)
                evidence = ValidationEvidence(target, "fiscal_period", "explicit_source", "local_column_header",
                                              header.raw_text, block.source_page, header.bbox)
                qualifier = None
                mode = "unknown"
                if len(qualifiers) == 1:
                    label, text = qualifiers[0]
                    phrase = r"year ended" if label == "annual" else r"as (?:at|of|on)"
                    if len(re.findall(phrase, text.raw_text, re.I)) == len(value_headers):
                        mode = label
                        qualifier = ValidationEvidence(target, "fiscal_period", "explicit_source",
                                                       "local_temporal_qualifier", text.raw_text,
                                                       block.source_page, text.bbox)
                if mode == "unknown":
                    inline = _inline_mode(header.raw_text)
                    if inline != "unknown":
                        mode, qualifier = inline, evidence
                end, anchor = anchors[key]
                result[target] = FiscalColumn(evidence, header, mode, qualifier, end, anchor)
    return result


def _applies(source: ValidationEvidence, target: ValidationTarget) -> bool:
    return source.basis != "unsupported_assumption" and all(
        getattr(source.target, field) in {None, getattr(target, field)}
        for field in ("document_id", "statement_set_key", "statement_id", "block_id",
                      "column_id", "row_id", "ingestion_run_id")
    )


def _inline_mode(text: str) -> Literal["annual", "instant", "unknown"]:
    raw = " ".join(text.split())
    if re.match(r"^(?:for (?:the )?)?(?:(?:fiscal|financial) )?year ended\b", raw, re.I):
        return "annual"
    if re.match(r"^as (?:at|of|on)\b", raw, re.I):
        return "instant"
    return "unknown"


def _applicable_declarations(
    declarations: tuple[FiscalDeclaration, ...], target: ValidationTarget, end: date, kind: str,
) -> tuple[FiscalDeclaration, ...]:
    candidates = tuple(
        item for item in declarations
        if item.kind == kind and item.source.target.statement_set_key and _applies(item.source, target)
        and (item.end == end or item.end is None and (
            kind not in {"interval", "opening_date"} or kind == "opening_date" and item.source.target.column_id
        ))
    )
    if not candidates:
        return ()
    def depth(item: FiscalDeclaration) -> int:
        source = item.source.target
        return sum(field is not None for field in (source.statement_id, source.block_id, source.column_id, source.row_id))
    rank = max(map(depth, candidates))
    return tuple(item for item in candidates if depth(item) == rank)


def _calendar_start(declaration: FiscalDeclaration, end: date) -> date | None:
    start_md, end_md = declaration.annual_start, declaration.annual_end
    if not start_md or end_md != (end.month, end.day):
        return None
    try:
        start = date(end.year - (start_md > end_md), *start_md)
        # Recurring annual calendars must be contiguous at the year boundary.
        following = end + timedelta(days=1)
        return start if (following.month, following.day) == start_md else None
    except (ValueError, OverflowError):
        return None


def verify_fiscal_period(
    observation: FinancialObservation,
    column: FiscalColumn | None,
    declarations: tuple[FiscalDeclaration, ...] = (),
) -> FiscalPeriodDecision:
    """Verify a local date and add only source-supported fiscal boundaries."""
    target = observation_target(observation)
    original = observation.period
    evidence: list[ValidationEvidence] = []
    convention = None

    def decision(status: Status, method: str, period: ReportingPeriod = original,
                 conflicts: tuple[ValidationEvidence, ...] = ()) -> FiscalPeriodDecision:
        return FiscalPeriodDecision(target, original, period, status, method, tuple(dict.fromkeys(evidence)),
                                    conflicts, convention, () if status == "verified" else (method,))

    fallback: Status = ("partial" if original.kind == PeriodKind.INTERVAL and not original.start and original.end
                        else "unverified" if original.end else "unresolved")
    account = ACCOUNTS_BY_CODE.get(observation.canonical_account_code or "")
    if observation.mapping_status != "mapped" or not account or account.statement_type != observation.statement_type:
        return decision(fallback, "canonical_period_semantics_missing")
    if (not column or not target.statement_set_key or column.source.target.statement_set_key != target.statement_set_key
            or not _applies(column.source, target)
            or not column.source.target.column_id or column.source.page_number != observation.source.page_number
            or column.qualifier is not None and (
                not _applies(column.qualifier, target) or column.qualifier.page_number != observation.source.page_number
            )):
        return decision(fallback, "local_column_evidence_missing")
    evidence.append(column.source)
    if column.qualifier:
        evidence.append(column.qualifier)
    if column.anchor:
        if not _applies(column.anchor, target):
            return decision(fallback, "statement_set_anchor_not_applicable")
        evidence.append(column.anchor)
    if column.mode != "unknown" and not column.qualifier and _inline_mode(column.header.raw_text) != column.mode:
        return decision(fallback, "temporal_qualifier_missing")
    semantic = account.period_semantics
    if (original.kind not in {None, semantic.kind}
            or original.instant_role is not None and original.instant_role != semantic):
        return decision("conflicting", "original_period_semantics_conflict", conflicts=tuple(evidence))
    if column.reporting_end is None:
        return decision(fallback, "statement_set_reporting_end_missing")

    # Reuse the extraction resolver for date parsing and the current/comparative
    # anchor. Opening rows need the underlying column endpoint before interpretation.
    parse_semantic = PeriodSemantics.CLOSING if semantic == PeriodSemantics.OPENING else semantic
    if semantic == PeriodSemantics.AS_OF and column.mode == "annual":
        return decision("conflicting", "annual_column_conflicts_with_snapshot", conflicts=tuple(evidence))
    base = resolve_reporting_period(PeriodEvidence(
        observation.statement_type, column.header, statement_set_end=column.reporting_end,
        period_semantics=parse_semantic, column_context=original.column_context,
    ))
    if base.status == "ambiguous":
        return decision("conflicting", base.review_reasons[0], conflicts=tuple(evidence))
    end = base.period.end
    if end is None:
        return decision(fallback, "source_column_date_unresolved")
    if semantic != PeriodSemantics.OPENING and original.end and original.end != end:
        return decision("conflicting", "original_end_disagrees_with_source", conflicts=tuple(evidence))
    if semantic in {PeriodSemantics.AS_OF, PeriodSemantics.CLOSING}:
        return decision("verified", "explicit_snapshot_or_closing_column",
                        replace(base.period, instant_role=semantic))

    explicit_intervals = _applicable_declarations(declarations, target, end, "interval")
    local_intervals = tuple(item for item in explicit_intervals if item.source.target.block_id == target.block_id)
    intervals = explicit_intervals if column.mode == "annual" or base.period.start else local_intervals
    if semantic == PeriodSemantics.INTERVAL and column.mode == "instant" and not intervals:
        return decision(fallback, "snapshot_column_does_not_establish_movement_interval")
    claims = {item.start for item in intervals if item.start}
    if base.period.start:
        claims.add(base.period.start)
    if len(claims) > 1:
        return decision("conflicting", "explicit_interval_starts_conflict",
                        conflicts=tuple(item.source for item in intervals) + (column.source,))
    start = next(iter(claims), None)
    method = "explicit_interval"
    if start is not None:
        if start > end:
            return decision("conflicting", "reversed_explicit_interval", conflicts=tuple(item.source for item in intervals))
        evidence.extend(item.source for item in intervals)
    elif column.mode == "annual":
        calendars = _applicable_declarations(declarations, target, end, "calendar")
        exceptions = _applicable_declarations(declarations, target, end, "exception")
        if not exceptions:
            signatures = {(item.annual_start, item.annual_end) for item in calendars}
            if len(signatures) > 1:
                return decision("conflicting", "fiscal_calendars_conflict",
                                conflicts=tuple(item.source for item in calendars))
            if calendars:
                convention = calendars[0]
                start = _calendar_start(convention, end)
                evidence.extend(item.source for item in calendars)
                method = "derived_annual_calendar"
        else:
            evidence.extend(item.source for item in exceptions)

    if semantic == PeriodSemantics.OPENING:
        explicit = _applicable_declarations(declarations, target, end, "opening_date")
        previous = _applicable_declarations(declarations, target, end, "previous_close")
        openings = {item.start for item in explicit if item.start}
        if previous and start and start > date.min:
            openings.add(start - timedelta(days=1))
        row = next((text for text in observation.source.evidence if _BEGINNING.search(text.raw_text)
                    and observation.original_account_label
                    and " ".join(text.raw_text.split()) == " ".join(observation.original_account_label.split())), None)
        if row and start and column.mode == "annual":
            openings.add(start)
            evidence.append(ValidationEvidence(target, "fiscal_period", "explicit_source", "beginning_of_year_row",
                                               row.raw_text, observation.source.page_number, row.bbox))
        evidence.extend(item.source for item in (*explicit, *previous))
        if len(openings) > 1 or openings and original.end and original.end not in openings:
            return decision("conflicting", "opening_conventions_conflict", conflicts=tuple(evidence))
        if not openings:
            return decision(fallback, "opening_date_convention_missing")
        opening = next(iter(openings))
        if opening > end:
            return decision("conflicting", "opening_after_closing", conflicts=tuple(evidence))
        opening_method = ("explicit_opening_date" if explicit else "derived_previous_closing_date"
                          if previous else f"{method}_beginning_of_year")
        return decision("verified", opening_method, replace(base.period, end=opening, instant_role=semantic))

    if not start:
        return decision(fallback, "fiscal_start_evidence_insufficient")
    if original.start and original.start != start:
        return decision("conflicting", "original_start_disagrees_with_source", conflicts=tuple(evidence))
    # Use the same period resolver to assemble the verified interval as extraction.
    enriched = resolve_reporting_period(PeriodEvidence(
        observation.statement_type, column.header, statement_set_end=column.reporting_end, account=account,
        column_context=original.column_context, fiscal_periods=(FiscalPeriodEvidence(start, end, column.header),),
    ))
    return (decision("verified", method, enriched.period) if enriched.status == "resolved" else
            decision("conflicting", "interval_evidence_conflict", conflicts=tuple(evidence)))
