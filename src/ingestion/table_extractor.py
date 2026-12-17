"""Extract primary financial tables with source-coordinate provenance."""

import argparse
import json
import re
import subprocess
import sys
from collections import Counter
from contextlib import contextmanager
from dataclasses import asdict, dataclass, replace
from io import BytesIO
from pathlib import Path
from statistics import median
from typing import Iterator, Literal

import pdfplumber
import pymupdf
from pdfplumber.page import Page

from src.ingestion.pdf_loader import PDFDocument, PDFLoadError, load_pdf
from src.ingestion.statement_detector import (
    FinancialStatementSet, Scope, StatementDetection, StatementType, detect_statement_sets,
)

Box = tuple[float, float, float, float]
CellStatus = Literal["reported", "zero", "dash", "empty", "ambiguous", "failed"]
_TOKEN = re.compile(r"(?:[-–—]|[+−-]?\(?\d[\d,]*(?:\.\d+)?\)?%?)$")
_NOTE_TOKEN = re.compile(r"\d+(?:\.\d+)*(?:[A-Za-z]|\([A-Za-z0-9]+\))$")
_DASH = {"-", "–", "—"}
_DATE = re.compile(r"\b\d{1,2}\s+[A-Za-z]+,?\s+\d{4}\b|\b[A-Za-z]+\s+\d{1,2},?\s+\d{4}\b|\b\d{4}-\d{2}-\d{2}\b")
_PERIOD = re.compile(r"^(?:year|period) ended\b", re.I)
_HEADER = re.compile(r"^(?:particulars|description|line items?)\b", re.I)
_FOOTER = re.compile(r"^(?:as per our report|material accounting policies|the accompanying notes)", re.I)
_UNIT = re.compile(r"\b(?:amounts?\s+in|in\s+lakhs|in\s+millions|in\s+thousands)\b|[₹$€£]", re.I)
_CURRENCY = re.compile(r"[₹$€£]|\b(?:INR|USD|EUR|GBP|Rs\.?)\b", re.I)
_UNIT_DECLARATION = re.compile(r"\bamounts?\s+(?:are\s+)?in\b|\b(?:lakhs|crores|thousands|millions|billions)\b", re.I)
_CONT = re.compile(r"\b(?:continued|cont['’]?d)\b", re.I)
_REPORT_FOOTER = re.compile(
    r"(?:(?:page\s+)?\d+\s*[|·•–—-]?\s*(?:annual|financial) report\s*\d{0,4}"
    r"|(?:annual|financial) report(?:\s+\d{4})?\s*[|·•–—-]?\s*\d+)", re.I,
)
_PAGE_NUMBER = re.compile(r"(?:page\s+)?\d+(?:\s+of\s+\d+)?", re.I)
_NOTE_HEADING = re.compile(
    r"\b(?:reconcil\w*|reported|disclosed|presented|set out)\b.*"
    r"\bnotes?\s*(?:no\.?\s*)?\d+(?:\.\d+)*(?:\([a-z0-9]+\))?\s*[:.]?$", re.I,
)


@dataclass(frozen=True)
class SourceText:
    """Extracted text and its unrotated MediaBox rectangle, in PDF points."""

    raw_text: str
    bbox: Box


@dataclass(frozen=True)
class FinancialColumn:
    column_id: str
    role: Literal["label", "note", "value"]
    period_header: SourceText | None = None


@dataclass(frozen=True)
class ValueEligibility:
    """Extraction eligibility and separate checks that still require review."""

    eligible: bool
    exclusion_reasons: tuple[str, ...]
    review_indicators: tuple[str, ...]


@dataclass(frozen=True)
class FinancialCell:
    column_id: str
    raw_text: str | None
    bbox: Box | None
    status: CellStatus
    eligibility: ValueEligibility | None = None


@dataclass(frozen=True)
class FinancialRow:
    row_id: str
    raw_text: str
    bbox: Box
    kind: Literal["account", "category", "fragment", "unresolved"]
    label_fragments: tuple[SourceText, ...]
    indentation: float | None
    note_reference: str | None
    cells: tuple[FinancialCell, ...]
    warnings: tuple[str, ...] = ()


@dataclass(frozen=True)
class NonfinancialLine:
    """A page line excluded from table inference but retained for audit."""

    source: SourceText
    reason: Literal["page_furniture", "note_reference_heading"]


@dataclass(frozen=True)
class TableBlock:
    block_id: str
    source_page: int
    method: Literal["coordinates", "ruled", "failed"]
    rotation_applied: int
    bbox: Box | None
    columns: tuple[FinancialColumn, ...]
    header_fragments: tuple[SourceText, ...]
    currency_unit_evidence: tuple[SourceText, ...]
    rows: tuple[FinancialRow, ...]
    warnings: tuple[str, ...]
    raw_words: tuple[SourceText, ...]
    excluded_lines: tuple[NonfinancialLine, ...] = ()

@dataclass(frozen=True)
class FinancialStatement:
    document_id: str
    statement_id: str
    statement_type: StatementType
    reporting_scope: Scope
    reporting_entity: str | None
    period_end: str | None
    source_pages: tuple[int, ...]
    continuations: tuple[tuple[int, int], ...]
    blocks: tuple[TableBlock, ...]
    warnings: tuple[str, ...]
    statement_set_key: str | None = None


class StatementSetAssociationError(ValueError):
    """Extraction input lacks a unique, explicit owning statement set."""


@dataclass(frozen=True)
class _Word:
    text: str
    box: Box
    source: SourceText


def _union(boxes: Iterator[Box]) -> Box:
    left, top, right, bottom = zip(*boxes)
    return min(left), min(top), max(right), max(bottom)


def _text(words: list[_Word]) -> str:
    return " ".join(word.text for word in words)


def _source(words: list[_Word]) -> SourceText:
    return SourceText(_text(words), _union(word.source.bbox for word in words))


def _original_box(box: Box, page: Page) -> Box:
    """Undo PDF /Rotate after translating pdfplumber's MediaBox origin."""
    ox, oy, _, _ = page.bbox
    x0, y0, x1, y1 = (box[0] - ox, box[1] - oy, box[2] - ox, box[3] - oy)
    if page.rotation == 90:
        return y0, page.width - x1, y1, page.width - x0
    if page.rotation == 180:
        return page.width - x1, page.height - y1, page.width - x0, page.height - y0
    if page.rotation == 270:
        return page.height - y1, x0, page.height - y0, x1
    return x0, y0, x1, y1


def _lines(words: list[_Word]) -> list[list[_Word]]:
    if not words:
        return []
    tolerance = max(1.5, min(3.0, median(w.box[3] - w.box[1] for w in words) / 3))
    lines: list[list[_Word]] = []
    for word in sorted(words, key=lambda w: w.box[1]):
        if not lines or word.box[1] - lines[-1][0].box[1] > tolerance:
            lines.append([])
        lines[-1].append(word)
    return [sorted(line, key=lambda w: w.box[0]) for line in lines]


def _financial_lines(lines: list[list[_Word]], page: Page):
    """Separate margin furniture and note headings before inferring columns."""
    kept, excluded = [], []
    for index, line in enumerate(lines):
        text = _text(line)
        near_margin = (line[0].box[1] - page.bbox[1] < page.height * 0.07
                       or page.bbox[3] - line[0].box[3] < page.height * 0.08)
        following = lines[index + 1:index + 4]
        if near_margin and (_PAGE_NUMBER.fullmatch(text) or _REPORT_FOOTER.fullmatch(text)):
            excluded.append(NonfinancialLine(_source(line), "page_furniture"))
        elif _NOTE_HEADING.search(text) and any(_HEADER.match(_text(row)) for row in following):
            excluded.append(NonfinancialLine(_source(line), "note_reference_heading"))
        else:
            kept.append(line)
    return kept, tuple(excluded)


def _orientation_score(page: Page, heading: str) -> tuple[int, int]:
    words = page.extract_words()
    target = " ".join(re.findall(r"\w+", heading.casefold())[:5])
    text = " ".join(re.findall(r"\w+", (page.extract_text() or "").casefold()))
    return int(bool(target and target in text)), sum(word["upright"] for word in words)


@contextmanager
def _oriented(page: Page, original: pymupdf.Document, hit: StatementDetection):
    score = _orientation_score(page, hit.heading)
    if score[0]:
        yield page, 0
        return
    with pymupdf.open() as clone:
        index = hit.page_number - 1
        clone.insert_pdf(original, from_page=index, to_page=index)
        initial = clone[0].rotation
        best = (score, 0, b"")
        for angle in (90, 270, 180):
            clone[0].set_rotation((initial + angle) % 360)
            content = clone.tobytes()
            with pdfplumber.open(BytesIO(content)) as candidate:
                score = _orientation_score(candidate.pages[0], hit.heading)
                if score > best[0]:
                    best = score, angle, content
        if best[1]:
            with pdfplumber.open(BytesIO(best[2])) as candidate:
                yield candidate.pages[0], best[1]
        else:
            yield page, 0


def _numeric_tail(line: list[_Word]) -> list[_Word]:
    index = len(line)
    while index and _TOKEN.fullmatch(line[index - 1].text):
        index -= 1
    if 0 < index < len(line) and _NOTE_TOKEN.fullmatch(line[index - 1].text):
        index -= 1
    if index < len(line) and re.fullmatch(r"\d{4}", line[index].text):
        if _DATE.search(_text(line[:index + 1])):
            index += 1
    return line[index:]


def _sections(lines: list[list[_Word]], kind: StatementType):
    """Yield visible table headers and bodies in reading order."""
    texts = [_text(line) for line in lines]
    equity = kind == "changes_in_equity"
    starts = [i for i, text in enumerate(texts)
              if (_PERIOD.match(text) and _DATE.search(text) if equity else _HEADER.match(text))]
    if not starts:
        return
    for start, stop in zip(starts, starts[1:] + [len(lines)]):
        stop = next((i for i in range(start + 1, stop) if _FOOTER.match(texts[i])), stop)
        first = next((i for i in range(start + 1, stop)
                      if _numeric_tail(lines[i]) and not _DATE.search(texts[i])
                      or (equity and len(_numeric_tail(lines[i])) >= 2)), stop)
        header_end = first
        if not equity:
            # Category headings before the first amounts belong to the body.
            header_end = start + 1
            while header_end < first and _DATE.search(texts[header_end]):
                header_end += 1
        header_start = start
        if not equity and start and re.match(r"^(?:as (?:at|of)|year ended|period ended)\b",
                                             texts[start - 1], re.I):
            header_start -= 1
        yield lines[header_start:header_end], lines[header_end:stop]


def _date_words(headers: list[list[_Word]]) -> list[list[_Word]]:
    dates = []
    for line in headers:
        text = _text(line)
        for match in _DATE.finditer(text):
            first = len(text[:match.start()].split())
            dates.append(line[first:first + len(match[0].split())])
    return dates


def _anchors(body: list[list[_Word]], width: int) -> list[float]:
    runs = [_numeric_tail(line) for line in body]
    complete = [run[-width:] for run in runs if len(run) >= width and run[-1].text not in _DASH]
    return [median(word.box[2] for word in column) for column in zip(*complete)]


def _grid(page: Page, body: list[list[_Word]], width: int, label: bool):
    if not body:
        return None
    settings = {"vertical_strategy": "lines_strict", "horizontal_strategy": "lines_strict"}
    # Include explicit rectangle edges as a second candidate for drawn grids.
    for settings in (settings, {"vertical_strategy": "lines", "horizontal_strategy": "lines"}):
        for table in page.find_tables(settings):
            if len(table.columns) != width + label or len(table.rows) < 2:
                continue
            x0, top, x1, bottom = table.bbox
            meaningful = [line for line in body if _numeric_tail(line)]
            if meaningful and all(top <= line[0].box[1] <= bottom
                                  and x0 <= line[0].box[0] and line[-1].box[2] <= x1
                                  for line in meaningful):
                columns = [column.bbox for column in table.columns]
                if all(cell is not None for row in table.rows for cell in row.cells):
                    return columns[-width:]
    return None


def _status(text: str) -> CellStatus:
    if text in _DASH:
        return "dash"
    if re.fullmatch(r"[+−-]?\(?0+(?:\.0+)?\)?%?", text):
        return "zero"
    return "reported"


def _assign(line: list[_Word], anchors: list[float], grid: list[Box] | None):
    slots: list[list[_Word]] = [[] for _ in anchors]
    used = set()
    ambiguous = set()
    for word in _numeric_tail(line):
        edge = word.box[2]
        distances = sorted((abs(anchor - edge), i) for i, anchor in enumerate(anchors))
        if not distances:
            continue
        distance, index = distances[0]
        if grid:
            center = (word.box[0] + edge) / 2
            indices = [i for i, box in enumerate(grid) if box[0] <= center < box[2]]
            if not indices:
                continue
            index = indices[0]
        elif distance > 11:
            continue
        elif len(distances) > 1 and distances[1][0] - distance < 3:
            ambiguous.update((index, distances[1][1]))
        slots[index].append(word)
        used.add(word)
    return slots, [word for word in line if word not in used], ambiguous


def _row(line: list[_Word], columns: tuple[FinancialColumn, ...], anchors: list[float],
         grid: list[Box] | None, block_id: str, index: int) -> FinancialRow:
    label = bool(columns and columns[0].role == "label")
    slots, remainder, ambiguous = _assign(line, anchors, grid)
    trailing = _numeric_tail(line)
    unassigned = [word for word in trailing if word in remainder]
    if unassigned:
        ambiguous.update(i for i, slot in enumerate(slots) if not slot)
    warnings = []
    if ambiguous:
        warnings.append("ambiguous_column_assignment")
    if unassigned:
        warnings.append("unassigned_numeric_tokens")
    split = re.search(r"\d,\s+\d|\d\.\s+\d|\(\s+\d|\d\s+\)", _text(line))
    if any(len(slot) > 1 for slot in slots) or split:
        warnings.append("possible_split_numeric_value")
    if split:
        ambiguous.update(i for i, slot in enumerate(slots) if slot)
    source = _source(line)
    cells = []
    for i, column in enumerate(columns[label:]):
        parts = slots[i] if anchors else []
        raw = _text(parts) if parts else None
        status = ("failed" if not anchors else "ambiguous"
                  if i in ambiguous or len(parts) > 1 else _status(raw) if raw else "empty")
        cells.append(FinancialCell(column.column_id, raw,
                                  _source(parts).bbox if parts else None, status))
    fragments = (_source(remainder),) if remainder else ()
    if label:
        cells.insert(0, FinancialCell(columns[0].column_id, fragments[0].raw_text if fragments else None,
                                     fragments[0].bbox if fragments else None,
                                     "reported" if fragments else "empty"))
    note = next((cell.raw_text for column, cell in zip(columns, cells)
                 if column.role == "note" and cell.status in {"reported", "zero"}), None)
    kind = "unresolved" if warnings else "account" if any(slots) else "category"
    return FinancialRow(f"{block_id}:r{index}", source.raw_text, source.bbox, kind, fragments,
                        remainder[0].box[0] if remainder else None, note, tuple(cells), tuple(warnings))


def _merge_fragments(rows: list[FinancialRow], body: list[list[_Word]], label: bool):
    """Join only a tightly spaced, aligned wrap after a valued line."""
    if not label:
        return tuple(rows)
    output: list[FinancialRow] = []
    previous_bottom = None
    for row, line in zip(rows, body):
        last = output[-1] if output else None
        top = min(word.box[1] for word in line)
        height = median(word.box[3] - word.box[1] for word in line)
        text = row.raw_text
        if (last and last.kind == "account" and row.kind == "category"
                and last.indentation is not None and row.indentation is not None
                and abs(last.indentation - row.indentation) <= 2
                and previous_bottom is not None and -1 <= top - previous_bottom <= height * 0.55
                and re.match(r"^[a-z]", text)):
            label_cell = last.cells[0]
            merged = replace(label_cell, raw_text=f"{label_cell.raw_text}\n{text}",
                             bbox=_union(iter((last.label_fragments[0].bbox, row.bbox))))
            output[-1] = replace(last, raw_text=f"{last.raw_text}\n{text}",
                                 bbox=_union(iter((last.bbox, row.bbox))),
                                 cells=(merged, *last.cells[1:]),
                                 label_fragments=last.label_fragments + row.label_fragments)
        else:
            near_previous = previous_bottom is not None and -2 <= top - previous_bottom <= height * 0.55
            if (row.kind == "category" and (re.match(r"^[a-z]", text)
                    or near_previous and last and last.kind in {"account", "unresolved"})):
                row = replace(row, kind="fragment", warnings=("ambiguous_multiline_row",))
            elif row.kind == "account" and not row.label_fragments:
                row = replace(row, warnings=(*row.warnings, "ambiguous_multiline_row"))
            output.append(row)
        previous_bottom = max(word.box[3] for word in line)
    return tuple(output)


def assess_value_eligibility(
    cell: FinancialCell,
    row: FinancialRow,
    column: FinancialColumn,
    *,
    reporting_scope: Scope,
    block_warnings: tuple[str, ...] = (),
) -> ValueEligibility:
    """Decide whether a value can enter normalization without resolving metadata.

    A printed dash is retained as evidence. Its financial meaning is unresolved.
    Currency, units and reporting scope require separate validation before use.
    """
    reasons = []
    review = []
    if cell.status not in {"reported", "zero"}:
        reasons.append(f"status_{cell.status}")
    if row.kind in {"category", "fragment"} or column.role != "value":
        reasons.append("nonfinancial_cell")
    elif cell.status != "empty":
        if row.kind != "account" or not row.label_fragments:
            reasons.append("unresolved_account_identity")
        if (column.period_header is None
                or "incorrect_or_ambiguous_column_count" in block_warnings
                or "unresolved_multi_tier_headers" in block_warnings):
            reasons.append("unresolved_column_identity")
        review.extend(row.warnings)
        review.extend(reason for reason in reasons if reason.startswith("unresolved_"))
        if cell.status in {"ambiguous", "failed", "dash"}:
            review.append(f"status_{cell.status}")
        if reporting_scope == "unknown":
            review.append("unknown_reporting_scope")
        if "unresolved_currency_or_units" in block_warnings:
            review.append("unresolved_currency_or_units")
    return ValueEligibility(not reasons, tuple(reasons), tuple(dict.fromkeys(review)))


def _block(page: Page, hit: StatementDetection, rotation: int, block_id: str,
           header: list[list[_Word]], body: list[list[_Word]], units: tuple[SourceText, ...],
           all_words: tuple[SourceText, ...]) -> TableBlock:
    equity = hit.statement_type == "changes_in_equity"
    label = not equity or any(_HEADER.search(_text(line)) for line in header)
    note = not equity and any(re.search(r"\bnotes?\b", _text(line), re.I) for line in header)
    dates = _date_words(header)
    counts = Counter(len(_numeric_tail(line)) for line in body)
    inferred = max((count for count in counts if count > 0), default=0)
    width = inferred if equity else (len(dates) or max(1, inferred - note)) + note
    warnings = []
    if not any(_UNIT_DECLARATION.search(unit.raw_text) and _CURRENCY.search(unit.raw_text)
               for unit in units):
        warnings.append("unresolved_currency_or_units")
    if not header or not dates:
        warnings.append("missing_or_incomplete_headers")
    if equity:
        warnings.append("unresolved_multi_tier_headers")
    anchors = _anchors(body, width) if width else []
    if not anchors or any(b - a < 5 for a, b in zip(anchors, anchors[1:])) or inferred != width:
        warnings.append("incorrect_or_ambiguous_column_count")
    grid = _grid(page, body, width, label) if anchors else None
    if dates and not equity:
        date_edges = [run[-1].box[2] for run in dates]
        if len(dates) != width - note or not anchors or any(
            abs(edge - anchor) > 35 for edge, anchor in zip(date_edges, anchors[note:])
        ):
            warnings.append("misaligned_reporting_dates")
            dates = []
    columns = tuple(
        ([FinancialColumn("label", "label")] if label else [])
        + ([FinancialColumn("note", "note")] if note else [])
        + [FinancialColumn(f"value_{i + 1}", "value",
                           _source(dates[i]) if not equity and i < len(dates) else None)
           for i in range(width - note)]
    )
    rows = [_row(line, columns, anchors, grid, block_id, i) for i, line in enumerate(body, 1)]
    rows = _merge_fragments(rows, body, label)
    warnings.extend(warning for row in rows for warning in row.warnings)
    warnings = tuple(dict.fromkeys(warnings))
    rows = tuple(replace(row, cells=tuple(
        replace(cell, eligibility=assess_value_eligibility(
            cell, row, column, reporting_scope=hit.scope, block_warnings=warnings,
        )) if column.role == "value" else cell
        for column, cell in zip(columns, row.cells)
    )) for row in rows)
    content = header + body
    return TableBlock(block_id, hit.page_number, "ruled" if grid else "coordinates" if anchors else "failed",
                      rotation, _union(word.source.bbox for line in content for word in line) if content else None,
                      columns, tuple(_source(line) for line in header), units, rows,
                      warnings, all_words)


def _page_blocks(page: Page, original: pymupdf.Document, hit: StatementDetection, prefix: str):
    with _oriented(page, original, hit) as (oriented, rotation):
        words = []
        raw = []
        for item in oriented.extract_words():
            box = (item["x0"], item["top"], item["x1"], item["bottom"])
            source = SourceText(item["text"], _original_box(box, oriented))
            raw.append(source)
            if item["upright"]:
                words.append(_Word(item["text"], box, source))
        lines, excluded = _financial_lines(_lines(words), oriented)
        units = tuple(_source(line) for line in lines if _UNIT.search(_text(line)))
        sections = list(_sections(lines, hit.statement_type))
        if not sections:
            return (TableBlock(f"{prefix}:b1", hit.page_number, "failed", rotation, None, (), (),
                               units, (), ("missing_or_incomplete_headers",), tuple(raw), excluded),)
        blocks = tuple(_block(oriented, hit, rotation, f"{prefix}:b{i}", header, body, units, tuple(raw))
                       for i, (header, body) in enumerate(sections, 1))
        return (replace(blocks[0], excluded_lines=excluded), *blocks[1:])


def _can_continue(hit: StatementDetection, previous: StatementDetection) -> bool:
    return (hit.page_number == previous.page_number + 1
            and hit.statement_type == previous.statement_type and hit.scope == previous.scope
            and (_CONT.search(hit.heading) is not None
                 or hit.heading.casefold() == previous.heading.casefold()))


def _periods(block: TableBlock) -> tuple[str, ...]:
    return tuple(c.period_header.raw_text for c in block.columns if c.period_header)


def extract_financial_tables(pdf_path: str | Path) -> tuple[FinancialStatement, ...]:
    """Extract detected primary statements, retaining their resolved or unknown scope."""
    document = load_pdf(pdf_path)
    return extract_detected_tables(document, detect_statement_sets(document))


def extract_detected_tables(
    document: PDFDocument, statement_sets: tuple[FinancialStatementSet, ...],
) -> tuple[FinancialStatement, ...]:
    """Read table geometry using an already loaded document and its detections."""
    keys = set()
    for statement_set in statement_sets:
        key = statement_set.statement_set_key
        if not key or not key.strip():
            raise StatementSetAssociationError(
                "Missing statement_set_key on a detected set. Re-run statement detection on the original PDF."
            )
        if key in keys:
            raise StatementSetAssociationError(f"Duplicate statement_set_key {key!r} in this run.")
        keys.add(key)
        for hit in statement_set.detections:
            if hit.statement_set_key != key:
                raise StatementSetAssociationError(
                    f"PDF page {hit.page_number} has statement_set_key {hit.statement_set_key!r} "
                    f"but is nested in {key!r}. Re-run statement detection on the original PDF."
                )
    results = []
    with pdfplumber.open(document.source_path) as pdf, pymupdf.open(document.source_path) as original:
        for statement_set in statement_sets:
            runs: list[list[tuple[StatementDetection, tuple[TableBlock, ...]]]] = []
            for hit in statement_set.detections:
                if hit.statement_type == "notes":
                    continue
                prefix = f"{document.file_id}:{hit.statement_type}:p{hit.page_number}"
                blocks = _page_blocks(pdf.pages[hit.page_number - 1], original, hit, prefix)
                prior = runs[-1][-1] if runs else None
                link = prior is not None and _can_continue(hit, prior[0])
                if link and prior and hit.statement_type != "changes_in_equity":
                    previous_dates, current_dates = _periods(prior[1][0]), _periods(blocks[0])
                    if previous_dates and current_dates and previous_dates != current_dates:
                        link = False
                        blocks = (replace(blocks[0], warnings=(
                            *blocks[0].warnings, "conflicting_continuation_headers",
                        )), *blocks[1:])
                if link:
                    runs[-1].append((hit, blocks))
                else:
                    runs.append([(hit, blocks)])
            for run in runs:
                first = run[0][0]
                statement_id = f"{document.file_id}:{first.statement_type}:p{first.page_number}"
                blocks = tuple(block for _, page_blocks in run for block in page_blocks)
                warnings = list(statement_set.ambiguity)
                if _CONT.search(first.heading):
                    warnings.append("invalid_continuation_linkage")
                pages = tuple(hit.page_number for hit, _ in run)
                if first.statement_type != "changes_in_equity" and len(run) > 1 and any(
                    not _periods(page_blocks[0]) for _, page_blocks in run
                ):
                    warnings.append("unverified_continuation_headers")
                results.append(FinancialStatement(
                    document.file_id, statement_id, first.statement_type, first.scope,
                    statement_set.reporting_entity, statement_set.period_end,
                    pages, tuple(zip(pages, pages[1:])),
                    blocks, tuple(dict.fromkeys(warnings)),
                    statement_set_key=statement_set.statement_set_key,
                ))
    return tuple(results)


def main() -> None:
    """Emit JSON on stdout or optionally save it beneath ignored data/processed."""
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("pdf", type=Path)
    parser.add_argument("--save", action="store_true", help="Save JSON locally instead of printing it")
    args = parser.parse_args()
    try:
        statements = extract_financial_tables(args.pdf)
    except (OSError, PDFLoadError, StatementSetAssociationError) as exc:
        parser.exit(1, f"{exc}\n")
    blocks = [block for statement in statements for block in statement.blocks]
    values = [cell for block in blocks for row in block.rows for cell in row.cells if cell.eligibility]
    summary = {
        "statements": len(statements),
        "pages": len({block.source_page for block in blocks}),
        "blocks": len(blocks),
        "flagged_blocks": sum(bool(block.warnings) for block in blocks),
        "eligible_values": sum(cell.eligibility.eligible for cell in values),
        "ineligible_values": sum(not cell.eligibility.eligible for cell in values),
    }
    output = json.dumps({"source": str(args.pdf), "summary": summary,
                         "statements": [asdict(statement) for statement in statements]},
                        ensure_ascii=True, indent=2)
    if args.save:
        root = Path(__file__).resolve().parents[2]
        target = root / "data" / "processed" / "financial_tables" / f"{args.pdf.stem}.json"
        if not target.resolve().is_relative_to(root / "data" / "processed"):
            parser.exit(1, "Output directory resolves outside data/processed.\n")
        try:
            ignored = subprocess.run(["git", "check-ignore", "-q", "--", str(target)], cwd=root,
                                     check=False).returncode == 0
        except OSError:
            ignored = False
        if not ignored:
            parser.exit(1, "Output path must be Git-ignored.\n")
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_text(output + "\n", encoding="utf-8")
        print(f"Saved {target}", file=sys.stderr)
    else:
        print(output)
    print(f"{summary['statements']} statements, {summary['pages']} pages, "
          f"{summary['blocks']} blocks, {summary['flagged_blocks']} flagged blocks.", file=sys.stderr)
    print(f"{summary['eligible_values']} eligible values, "
          f"{summary['ineligible_values']} ineligible value slots.", file=sys.stderr)


if __name__ == "__main__":
    main()
