"""Identify financial statement pages from extracted PDF text."""

import argparse
import json
import re
import unicodedata
from collections.abc import Iterator
from dataclasses import asdict, dataclass, replace
from datetime import date
from pathlib import Path
from typing import Literal, cast

from src.ingestion.pdf_loader import PDFDocument, PDFLoadError, PDFPage, load_pdf

StatementType = Literal[
    "balance_sheet", "profit_and_loss", "cash_flow", "changes_in_equity", "notes"
]
Scope = Literal["standalone", "consolidated", "unknown"]

_TITLES = {
    "balance_sheet": r"balance sheets?|statements? of financial position",
    "profit_and_loss": (
        r"statements? of (?:profit (?:and|or|&) loss"
        r"(?: (?:and|&) other comprehensive income)?|operations|income)"
        r"|income statements?|profit (?:and|&) loss (?:accounts?|statements?)"
    ),
    "cash_flow": r"statements? of cash flows?|cash flows? statements?",
    "changes_in_equity": r"statements? of changes in (?:shareholders[’']? )?equity",
    "notes": r"notes to (?:the )?(?:(?:standalone|consolidated|separate) )?financial statements",
}
_HEADING = re.compile(
    r"(?:(?P<scope>standalone|consolidated|separate) )?"
    + "(?:" + "|".join(f"(?P<{kind}>{title})" for kind, title in _TITLES.items()) + ")"
    + r"(?: \((?:including )?other comprehensive income\))?"
    + r"(?: (?:as (?:of|at)|for (?:the )?(?:(?:financial )?years?|period|months?) ended)"
    + r" [^.!?]{0,64}\d)?"
    + r"(?:[ :-]*\(?(?:continued|cont[’']?d)\.{0,3}\)?)?:?",
    re.IGNORECASE,
)
_SECTION = re.compile(
    r"(?:(?:report on the audit of (?:the )?)?"
    r"(?:(standalone|consolidated|separate) )?financial statements)[:.]?",
    re.IGNORECASE,
)
_CONTENTS = re.compile(r"(?:(?:table of )?contents|index)(?: page)?[:.]?", re.IGNORECASE)
_LEADER = re.compile(r"(?:\.{2,}|…|_{2,})\s*\d+\s*$")
_AMOUNT = re.compile(r"[(+−-]?\d[\d,.]*\)?%?")
_NOTE_PROSE = re.compile(r"(?:\S+\s+){7}\S+")
_BODY = {
    "balance_sheet": re.compile(r"^(?:(?:total|current|non[- ]current) (?:assets|liabilities)|equity and liabilities)\b", re.I),
    "profit_and_loss": re.compile(r"^(?:revenue(?: from operations)?|(?:total|operating) (?:income|revenue|expenses)|(?:net )?(?:profit|loss) (?:before tax|after tax|for the (?:year|period))|cost of sales)\b", re.I),
    "cash_flow": re.compile(r"^(?:[abc][.)] )?(?:cash flows? (?:from|used in)|net cash|cash and cash equivalents at|(?:operating|investing|financing) activities)\b", re.I),
    "changes_in_equity": re.compile(r"^(?:balance (?:as at|at|as of)|(?:opening|closing) balance|retained earnings|(?:equity |ordinary )?share capital|other equity)\b", re.I),
    "notes": re.compile(r"^(?:note \d+\b|\d+(?:\.\d+)*[.)]? [a-z]|particulars$)", re.I),
}

_ScopeEvidence = tuple[tuple[Scope, str], ...]
_PageMatch = tuple[StatementType, str, str, Scope | None]


@dataclass(frozen=True)
class StatementDetection:
    """A page classification with source excerpts and unresolved questions."""

    page_number: int
    statement_type: StatementType
    scope: Scope
    heading: str
    body_evidence: str
    scope_evidence: tuple[str, ...]
    ambiguity: tuple[str, ...]
    statement_set_key: str | None = None


def _scope(label: str) -> Scope:
    return "standalone" if label.casefold() in {"standalone", "separate"} else "consolidated"


def _headings(lines: list[str]) -> Iterator[tuple[re.Match[str], str, set[int]]]:
    """Yield heading matches with their source text and occupied line indices."""
    index = 0
    while index < len(lines):
        single = _HEADING.fullmatch(lines[index])
        joined = " ".join(lines[index:index + 2])
        wrapped = _HEADING.fullmatch(joined) if not single and index + 1 < len(lines) else None
        if wrapped:
            yield wrapped, joined, {index, index + 1}
            index += 2
        else:
            if single:
                yield single, lines[index], {index}
            index += 1


def _page_evidence(page: PDFPage) -> tuple[_ScopeEvidence, tuple[_PageMatch, ...]]:
    """Find full heading lines with corroborating content on the same page."""
    lines = [
        " ".join(unicodedata.normalize("NFKC", line).split())
        for line in page.text.splitlines() if line.strip()
    ]
    if any(_CONTENTS.fullmatch(line) for line in lines[:12]) or sum(
        bool(_LEADER.search(line)) for line in lines
    ) >= 2:
        return (), ()

    sections: _ScopeEvidence = tuple(
        (_scope(match[1]) if match[1] else "unknown", line)
        for line in lines[:12] if (match := _SECTION.fullmatch(line))
    )
    headings = list(_headings(lines))
    heading_indices = {index for _, _, indices in headings for index in indices}
    body_lines = [
        line for index, line in enumerate(lines)
        if index not in heading_indices and not _LEADER.search(line)
    ]
    has_amount = any(_AMOUNT.fullmatch(token) for line in body_lines for token in line.split())
    matches: list[_PageMatch] = []
    for match, heading, _ in headings:
        kind = cast(StatementType, next(kind for kind in _TITLES if match[kind]))
        if kind != "notes" and not has_amount:
            continue
        body = next((line for line in body_lines if _BODY[kind].search(line)), None)
        if kind == "notes" and not body:
            body = next((line for line in body_lines if _NOTE_PROSE.fullmatch(line)), None)
        if body:
            label = match["scope"]
            if kind == "notes" and not label:
                embedded = re.search(r"\b(standalone|consolidated|separate)\b", match[kind], re.I)
                label = embedded[1] if embedded else None
            matches.append((kind, heading, body, _scope(label) if label else None))
    return sections, tuple(matches)


def _detect_pages(document: PDFDocument) -> tuple[StatementDetection, ...]:
    """Detect corroborated headings and carry explicit scope through a section."""
    results = []
    context: _ScopeEvidence = ()
    for page in document.pages:
        sections, matches = _page_evidence(page)
        if sections:
            context = sections
        direct = tuple((scope, heading) for _, heading, _, scope in matches if scope)
        if direct and not sections:
            context = direct

        seen = set()
        for kind, heading, body, scope in matches:
            evidence = (((scope, heading),) + sections) if scope else context
            scopes = {value for value, _ in evidence if value != "unknown"}
            ambiguity = []
            resolved = next(iter(scopes)) if len(scopes) == 1 else "unknown"
            if not scopes:
                ambiguity.append("scope_not_stated")
            elif len(scopes) > 1:
                ambiguity.append("conflicting_scope")
            elif not scope:
                ambiguity.append("scope_inferred_from_section")
            result = StatementDetection(
                page.page_number, kind, resolved, heading, body,
                tuple(dict.fromkeys(line for _, line in evidence)), tuple(ambiguity),
            )
            key = (kind, resolved)
            if key not in seen:
                results.append(result)
                seen.add(key)
    return tuple(results)


_SCOPE_LABEL = r"(?P<scope>standalone|consolidated|separate)"
_FINANCIALS = _SCOPE_LABEL + r"\s+financial\s+statements"
_AUDIT_REPORT = r"(?:independent\s+)?auditor(?:[’']s|s[’']?|[’'])?\s+report"
_SECTION_HEADING = re.compile(
    r"(?:report\s+on\s+the\s+audit\s+of\s+(?:the\s+)?)?"
    r"(?:(?:standalone|consolidated|separate)\s+)?financial\s+statements[.:]?", re.I,
)
_AUDIT_HEADING = re.compile(
    "(?:" + _AUDIT_REPORT + r"\s+(?:on|on\s+the\s+audit\s+of)"
    r"|report\s+on\s+the\s+audit\s+of)\s+(?:the\s+)?"
    + _FINANCIALS + r"[.:]?", re.I,
)
_AUDIT_BOUNDARY = re.compile(_AUDIT_REPORT + r"[.:]?", re.I)
_PROSE_SCOPE = re.compile(
    r"\b" + _FINANCIALS
    + r"(?P<owner>\s+of\s+[^,.;]{1,100}?)?\s*[,]?\s*"
    + r"(?:forming\s+part\s+of|(?:are\s+)?(?:included|presented|published)\s+in)"
    + r"\s+(?:(?:this|the|our)\s+)?annual\s+report\b"
    + r"|\b(?:this|the|our)\s+annual\s+report\s+"
    + r"(?:includes|contains|presents)\s+(?:the\s+)?"
    + _FINANCIALS.replace("?P<scope>", "?P<reverse_scope>") + r"\b", re.I,
)
_POLICY_SCOPE = re.compile(
    r"\b(?:these|the)\s+" + _FINANCIALS
    + r"\s+(?:(?:have\s+been|are|were)\s+)?(?:prepared|presented)\b", re.I,
)
_NO_SUBSIDIARIES = re.compile(
    r"\b(?:has\s+no|(?:does|did)\s+not\s+have(?:\s+any)?)\s+"
    r"(?:(?:holding|any)[,\s]+)*subsidiar(?:y|ies)\b", re.I,
)
_SUBSIDIARY_LENDING = re.compile(
    r"\b(?:loans?|advances)\s+(?:(?:are\s+)?given\s+)?to\s+"
    r"(?:(?:its|a|the)\s+)?wholly[\s-]+owned\s+subsidiar(?:y|ies)\b", re.I,
)
_ENTITY = re.compile(
    r"[\w][\w &.,’'()/-]{1,90}\s+(?:limited|ltd\.?|inc\.?|plc|llc|corporation|corp\.?)",
    re.I,
)
_MONTHS = ("january february march april may june july august september october "
           "november december").split()
_MONTH = "|".join(f"{month[:3]}(?:{month[3:]})?" if len(month) > 3 else month
                  for month in _MONTHS)
_DATE = re.compile(
    rf"\b(?:(\d{{1,2}})\s+({_MONTH})[,]?\s+(\d{{4}})"
    rf"|({_MONTH})\s+(\d{{1,2}})[,]?\s+(\d{{4}}))\b", re.I,
)
_PERIOD = re.compile(r"\b(?:as (?:at|of|on)|ended|ending)\s+(.+)", re.I)
_CONTINUATION = re.compile(r"\b(?:continued|cont[’']?d)\b", re.I)


@dataclass(frozen=True)
class ReportingScopeEvidence:
    """Verbatim extracted evidence and its interpretation."""

    page_number: int
    text: str
    kind: str
    strength: Literal["direct", "corroborating"]
    scope: Scope = "unknown"
    reporting_entity: str | None = None
    period_end: str | None = None


@dataclass(frozen=True)
class FinancialStatementSet:
    """Related statements and the evidence used to resolve their scope."""

    reporting_entity: str | None
    period_end: str | None
    scope: Scope
    detections: tuple[StatementDetection, ...]
    evidence: tuple[ReportingScopeEvidence, ...]
    ambiguity: tuple[str, ...]
    statement_set_key: str | None = None


def _period(text: str) -> str | None:
    """Read a reporting end date from a heading or disclosure."""
    end = _PERIOD.search(" ".join(text.split()))
    match = _DATE.match(end[1]) if end else None
    if match:
        day, month, year = match.group(1, 2, 3) if match[1] else match.group(5, 4, 6)
        month_number = next(i for i, name in enumerate(_MONTHS, 1)
                            if name.startswith(month.casefold()))
        try:
            return date(int(year), month_number, int(day)).isoformat()
        except ValueError:
            return None
    return None


def _entity_key(entity: str) -> str:
    return re.sub(r"\W+", "", re.sub(r"\bltd\.?$", "limited", entity.casefold()))


def _same_entity(left: str, right: str) -> bool:
    return _entity_key(left) == _entity_key(right)


def _scope_inputs(page: PDFPage) -> tuple[str | None, bool, list[ReportingScopeEvidence]]:
    """Read heading, audit, policy and corporate disclosures with raw excerpts."""
    raw = page.text
    lines = raw.splitlines()
    nonempty = [(i, line) for i, line in enumerate(lines) if line.strip()]
    if any(_CONTENTS.fullmatch(" ".join(line.split())) for _, line in nonempty[:12]) or sum(
        bool(_LEADER.search(line)) for line in lines
    ) >= 2:
        return None, False, []

    entity = next((line.strip() for _, line in nonempty[:6]
                   if _ENTITY.fullmatch(line.strip())), None)
    evidence: list[ReportingScopeEvidence] = []
    boundary = False
    for offset, (index, _) in enumerate(nonempty[:16]):
        for width in (1, 2, 3):
            window = nonempty[offset:offset + width]
            if len(window) != width:
                break
            excerpt = "\n".join(lines[index:window[-1][0] + 1])
            heading = " ".join(excerpt.split())
            audit = _AUDIT_HEADING.fullmatch(heading)
            section = _SECTION_HEADING.fullmatch(heading)
            if _AUDIT_BOUNDARY.fullmatch(heading):
                boundary = True
            if audit or section:
                boundary = True
                section_label = re.match(_SCOPE_LABEL, heading, re.I) if section else None
                label = audit["scope"] if audit else section_label["scope"] if section_label else None
                if label:
                    kind = "auditor_heading" if audit else "section_heading"
                    evidence.append(ReportingScopeEvidence(
                        page.page_number, excerpt, kind, "direct", _scope(label), entity,
                    ))
                break

    for pattern, kind in (
        (_PROSE_SCOPE, "annual_report_disclosure"),
        (_POLICY_SCOPE, "accounting_policy"),
        (_NO_SUBSIDIARIES, "no_subsidiaries"),
        (_SUBSIDIARY_LENDING, "subsidiary_lending"),
    ):
        for match in pattern.finditer(raw):
            labels = match.groupdict()
            label = labels.get("scope") or labels.get("reverse_scope")
            # Retain the sentence fragment, including any same-sentence period.
            end = re.match(r"[^.!?\n]{0,140}", raw[match.end():])
            excerpt = raw[match.start():match.end() + (end.end() if end else 0)].rstrip()
            owner = " ".join((labels.get("owner") or "").split())[3:].strip()
            evidence.append(ReportingScopeEvidence(
                page.page_number, excerpt, kind,
                "direct" if label else "corroborating",
                _scope(label) if label else "unknown",
                owner if _ENTITY.fullmatch(owner) else entity, _period(excerpt),
            ))
    return entity, boundary, evidence


@dataclass
class _StatementGroup:
    section_start: int
    entity: str | None
    period: str | None
    pages: list[StatementDetection]


def _group_pages(
    pages: tuple[StatementDetection, ...],
    inputs: dict[int, tuple[str | None, bool, list[ReportingScopeEvidence]]],
) -> list[_StatementGroup]:
    """Group page hits by section boundaries, restarts, and known identity."""
    groups: list[_StatementGroup] = []
    boundaries = [number for number, (_, boundary, _) in inputs.items() if boundary]
    for hit in pages:
        number = hit.page_number
        entity = inputs[number][0]
        period = _period(hit.heading)
        previous = groups[-1] if groups else None
        last_page = previous.pages[-1].page_number if previous else 0
        boundary = max((n for n in boundaries if last_page < n <= number), default=0)
        restart = previous and number != last_page and (
            boundary
            or (entity and previous.entity and not _same_entity(entity, previous.entity))
            or (period and previous.period and period != previous.period)
            or (hit.statement_type == "balance_sheet" and not _CONTINUATION.search(hit.heading)
                and any(p.statement_type != "balance_sheet" for p in previous.pages))
            or (hit.statement_type == "balance_sheet" and hit.scope != "unknown"
                and previous.pages[-1].scope not in {"unknown", hit.scope}
                and not _CONTINUATION.search(hit.heading))
        )
        if previous is None or restart:
            previous = _StatementGroup(boundary or number, entity, period, [])
            groups.append(previous)
        previous.entity = previous.entity or entity
        previous.period = previous.period or period
        previous.pages.append(hit)
    return groups


def _resolve_groups(
    groups: list[_StatementGroup],
    inputs: dict[int, tuple[str | None, bool, list[ReportingScopeEvidence]]],
) -> tuple[FinancialStatementSet, ...]:
    """Associate each claim with one compatible group and resolve direct claims."""
    assigned: list[list[ReportingScopeEvidence]] = [[] for _ in groups]
    for _, _, evidence in inputs.values():
        for claim in evidence:
            compatible = [
                i for i, group in enumerate(groups)
                if not (claim.reporting_entity and group.entity
                        and not _same_entity(claim.reporting_entity, group.entity))
                and not (claim.period_end and group.period and claim.period_end != group.period)
            ]
            local = [
                i for i in compatible
                if groups[i].section_start <= claim.page_number <= groups[i].pages[-1].page_number
            ]
            if len(local) == 1:
                assigned[local[0]].append(claim)
            elif claim.kind not in {"section_heading", "auditor_heading", "statement_heading"}:
                keyed = [
                    i for i in compatible
                    if (claim.reporting_entity and groups[i].entity)
                    or (claim.period_end and groups[i].period)
                ]
                if len(compatible) == 1 and (keyed or len(groups) == 1):
                    assigned[compatible[0]].append(claim)

    results = []
    for group, evidence in zip(groups, assigned):
        scopes = {item.scope for item in evidence if item.strength == "direct"}
        scope = next(iter(scopes)) if len(scopes) == 1 else "unknown"
        ambiguity = []
        if len(scopes) > 1:
            ambiguity.append("conflicting_scope")
        elif not scopes:
            ambiguity.append("scope_not_stated")
        kinds = {item.kind for item in evidence}
        if {"no_subsidiaries", "subsidiary_lending"} <= kinds:
            ambiguity.append("conflicting_subsidiary_disclosures")
        scope_text = tuple(dict.fromkeys(item.text for item in evidence if item.scope != "unknown"))
        detections = []
        for hit in group.pages:
            if len(scopes) > 1:
                conflict = tuple(dict.fromkeys((*hit.scope_evidence, *scope_text)))
                hit = replace(hit, scope="unknown", scope_evidence=conflict,
                              ambiguity=("conflicting_scope",))
            elif hit.scope == "unknown" and scope != "unknown":
                hit = replace(hit, scope=scope, scope_evidence=scope_text,
                              ambiguity=("scope_inferred_from_statement_set",))
            elif hit.scope != scope:
                hit = replace(hit, scope=scope, scope_evidence=(),
                              ambiguity=("scope_not_stated",))
            elif scope != "unknown" and not set(hit.scope_evidence) <= set(scope_text):
                hit = replace(hit, scope_evidence=scope_text)
            detections.append(hit)
        results.append(FinancialStatementSet(
            group.entity, group.period, scope, tuple(detections), tuple(evidence), tuple(ambiguity),
        ))
    return tuple(results)


def detect_statement_sets(document: PDFDocument) -> tuple[FinancialStatementSet, ...]:
    """Find financial statement sets and resolve their scope from cited evidence."""
    hits = _detect_pages(document)
    inputs = {page.page_number: _scope_inputs(page) for page in document.pages}
    raw_pages = {page.page_number: page.text for page in document.pages}
    for hit in hits:
        match = _HEADING.fullmatch(hit.heading)
        label = re.search(_SCOPE_LABEL, hit.heading, re.I) if match else None
        if label:
            # Match the source while allowing extraction line breaks and spacing.
            original = re.search(r"\s+".join(map(re.escape, hit.heading.split())),
                                 raw_pages[hit.page_number], re.I)
            entity, _, evidence = inputs[hit.page_number]
            evidence.append(ReportingScopeEvidence(
                hit.page_number, original[0] if original else hit.heading,
                "statement_heading", "direct", _scope(label["scope"]), entity, _period(hit.heading),
            ))
    groups = _resolve_groups(_group_pages(hits, inputs), inputs)
    keyed_groups = []
    for ordinal, group in enumerate(groups, start=1):
        key = f"set-{ordinal:04d}"
        keyed_groups.append(replace(
            group, statement_set_key=key,
            detections=tuple(replace(hit, statement_set_key=key) for hit in group.detections),
        ))
    return tuple(keyed_groups)


def detect_statements(document: PDFDocument) -> tuple[StatementDetection, ...]:
    """Return page detections with statement-set reporting scope applied."""
    return tuple(hit for group in detect_statement_sets(document) for hit in group.detections)


def main() -> None:
    """Print statement detections for the supplied PDF as JSON."""
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("file_path", type=Path, help="Path to the PDF to inspect")
    args = parser.parse_args()
    try:
        document = load_pdf(args.file_path)
    except (OSError, PDFLoadError) as exc:
        parser.exit(1, f"Error: {exc}\n")
    sets = detect_statement_sets(document)
    print(json.dumps({
        "source_path": str(document.source_path),
        "file_id": document.file_id,
        "detections": [asdict(hit) for group in sets for hit in group.detections],
        "statement_sets": [asdict(group) for group in sets],
    }, indent=2))


if __name__ == "__main__":
    main()
