"""Compare pdfplumber extraction strategies on detected financial statements.

Run from the repository root with python -m notebooks.table_extraction_experiment.
Full page-level results are written only under data/processed.
"""

import argparse
import json
import re
from collections import Counter
from contextlib import contextmanager
from io import BytesIO
from pathlib import Path
from statistics import median

import pdfplumber
import pymupdf

from src.ingestion.pdf_loader import load_pdf
from src.ingestion.statement_detector import detect_statements

OUTPUT = Path("data/processed/table_extraction_experiment")
ORDER = ("balance_sheet", "profit_and_loss", "cash_flow", "changes_in_equity")
AMOUNT = re.compile(r"(?:[–—-]|[-+−]?\(?\d[\d,]*\.\d+\)?)")
CELL_TOKEN = re.compile(r"(?:[–—-]|[-+−]?\(?\d[\d,]*(?:\.\d+)?\)?)")
DATE_LINE = re.compile(r"(?:\d{1,2} [A-Za-z]+,? \d{4})", re.I)
EQUITY_PERIOD = re.compile(r"Year ended \d{1,2} [A-Za-z]+,? \d{4}", re.I)
FOOTER = re.compile(r"^(?:as per our report|material accounting policies|"
                    r"the accompanying notes|\(?contd[.)])", re.I)


def word_lines(words):
    """Group words on physical lines by their vertical position, then sort on x."""
    rows = []
    for word in sorted(words, key=lambda word: word["top"]):
        if not rows or word["top"] - rows[-1][0]["top"] > 2.5:
            rows.append([])
        rows[-1].append(word)
    return [sorted(row, key=lambda word: word["x0"]) for row in rows]


def line_text(row):
    return " ".join(word["text"] for word in row)


def trailing_tokens(row, pattern):
    """Take the contiguous amount or note tokens from the right of a line."""
    tokens = []
    for word in reversed(row):
        if not pattern.fullmatch(word["text"]):
            break
        tokens.append(word)
    return tokens[::-1]


def coordinate_block(rows, width, *, label_column=True):
    """Infer column anchors from complete rows, then retain each physical line.

    Numeric tokens are associated by their right edges. A missing token leaves
    an empty cell instead of shifting the remaining values one column left.
    """
    if not rows:
        return {"anchors": [], "rows": [], "issue": "empty_block"}
    candidates = [trailing_tokens(row, CELL_TOKEN) for row in rows]
    complete = [
        tokens for tokens in candidates
        if len(tokens) >= width and AMOUNT.fullmatch(tokens[-1]["text"])
    ]
    if not complete:
        return {"anchors": [], "rows": [], "issue": "no_complete_numeric_row"}
    anchors = [median(word["x1"] for word in column)
               for column in zip(*(tokens[-width:] for tokens in complete))]
    extracted = []
    for row, tokens in zip(rows, candidates):
        cells = [[] for _ in anchors]
        used = set()
        for word in tokens:
            idx = min(range(width), key=lambda j: abs(anchors[j] - word["x1"]))
            if abs(anchors[idx] - word["x1"]) <= 11 and not cells[idx]:
                cells[idx].append(word)
                used.add(id(word))
        remainder = [word for word in row if id(word) not in used]
        columns = ([remainder] if label_column else []) + cells
        extracted.append({
            "top": round(min(word["top"] for word in row), 2),
            "label_x": round(remainder[0]["x0"], 2) if remainder else None,
            "raw_line": line_text(row),
            "cells": [line_text(column) or None for column in columns],
            "unassigned_text": line_text(remainder) if not label_column else None,
        })
    return {"anchors": [round(x, 2) for x in anchors], "rows": extracted}


def coordinate_tables(words, statement_type):
    """Compare recurring statement layouts without fixed PDF page numbers."""
    # After rotation, running page furniture can be vertical even though the
    # statement is horizontal. Keep those words in the raw output only.
    rows = word_lines(word for word in words if word["upright"])
    texts = [line_text(row) for row in rows]
    units = [text for text in texts if re.match(r"all amounts in\b", text, re.I)]
    if statement_type == "changes_in_equity":
        periods = [i for i, text in enumerate(texts) if EQUITY_PERIOD.fullmatch(text)]
        blocks = []
        for start, stop in zip(periods, periods[1:] + [len(rows)]):
            stop = next((i for i in range(start + 1, stop) if FOOTER.match(texts[i])), stop)
            body = rows[start + 1:stop]
            width = max((len(trailing_tokens(row, AMOUNT)) for row in body), default=0)
            if not width:
                continue
            has_labels = any("Particulars" in line_text(row) for row in body)
            blocks.append({
                "period_text": texts[start],
                "has_label_column": has_labels,
                **coordinate_block(body, width, label_column=has_labels),
            })
        return {"unit_lines": units, "blocks": blocks}

    headers = [i for i, text in enumerate(texts) if re.match(r"Particulars\b", text)]
    if not headers:
        return {"unit_lines": units, "blocks": [], "issue": "no_particulars_header"}
    stop = next((i for i in range(headers[0] + 1, len(rows)) if FOOTER.match(texts[i])), len(rows))
    headers = [i for i in headers if i < stop]
    width = 3 if statement_type in {"balance_sheet", "profit_and_loss"} else 2
    return {
        "unit_lines": units,
        "blocks": [{
            "header_text": texts[header],
            "date_labels": [
                match.group() for text in texts[header:header + 4]
                for match in DATE_LINE.finditer(text)
            ],
            **coordinate_block(rows[header + 1:end], width),
        } for header, end in zip(headers, headers[1:] + [stop])],
    }


@contextmanager
def readable_page(page, source, page_number, statement_type):
    """Try right-angle rotation in memory when the equity title is sideways."""
    if statement_type != "changes_in_equity" or upright_equity(page):
        yield page, 0
        return
    with pymupdf.open() as copy:
        copy.insert_pdf(source, from_page=page_number - 1, to_page=page_number - 1)
        original_rotation = copy[0].rotation
        for rotation in (90, 270, 180):
            copy[0].set_rotation((original_rotation + rotation) % 360)
            with pdfplumber.open(BytesIO(copy.tobytes())) as rotated:
                if upright_equity(rotated.pages[0]):
                    yield rotated.pages[0], rotation
                    return
    yield page, 0


def upright_equity(page):
    return bool(re.search(r"statement of changes in equity",
                          page.extract_text() or "", re.I))


def extract_page(page, source, hit):
    """Keep raw API results alongside explicit strategies and coordinate output."""
    default = page.extract_table()
    tables = page.extract_tables()
    with readable_page(page, source, hit.page_number, hit.statement_type) as (readable, rotation):
        words = readable.extract_words()
        return {
            "page_number": hit.page_number,
            "statement_type": hit.statement_type,
            "scope": hit.scope,
            "heading": hit.heading,
            "rotation_applied": rotation,
            "default_extract_table": default,
            "default_extract_tables": tables,
            "original_words": page.extract_words(),
            "upright_words": words if rotation else None,
            "line_tables": readable.extract_tables(table_settings={
                "vertical_strategy": "lines", "horizontal_strategy": "lines",
            }),
            "strict_line_tables": readable.extract_tables(table_settings={
                "vertical_strategy": "lines_strict", "horizontal_strategy": "lines_strict",
            }),
            "text_tables": readable.extract_tables(table_settings={
                "vertical_strategy": "text", "horizontal_strategy": "text",
            }),
            "coordinates": coordinate_tables(words, hit.statement_type),
        }


def experiment(path):
    """Extract only dynamically detected primary statement pages."""
    document = load_pdf(path)
    hits = sorted((hit for hit in detect_statements(document) if hit.statement_type in ORDER),
                  key=lambda hit: (ORDER.index(hit.statement_type), hit.page_number))
    with pdfplumber.open(path) as pdf, pymupdf.open(path) as source:
        pages = [extract_page(pdf.pages[hit.page_number - 1], source, hit) for hit in hits]
    return {"source": str(path), "file_id": document.file_id, "pages": pages}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("pdfs", type=Path, nargs="+", help="Reports to compare")
    args = parser.parse_args()
    OUTPUT.mkdir(parents=True, exist_ok=True)
    for path in args.pdfs:
        result = experiment(path)
        artifact = OUTPUT / f"{path.stem}-{result['file_id'][:12]}.json"
        artifact.write_text(json.dumps(result, ensure_ascii=False, indent=2), encoding="utf-8")
        counts = Counter(page["statement_type"] for page in result["pages"])
        print(f"{path.name}: {dict(counts)} -> {artifact}")
        for page in result["pages"]:
            methods = ("default_extract_tables", "line_tables", "strict_line_tables", "text_tables")
            shapes = {method: [(len(table), max(map(len, table), default=0))
                               for table in page[method]] for method in methods}
            blocks = [len(block["rows"]) for block in page["coordinates"]["blocks"]]
            print(f"  p. {page['page_number']} {page['statement_type']} "
                  f"({page['scope']}, rotation {page['rotation_applied']}): {shapes}, "
                  f"coordinate rows per block: {blocks}")


if __name__ == "__main__":
    main()
