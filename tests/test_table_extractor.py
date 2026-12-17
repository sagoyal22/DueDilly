from pathlib import Path

import pymupdf
import pytest

from src.ingestion.table_extractor import extract_financial_tables


def place(page, x, y, text, *, right=False):
    if text is None:
        return
    if right:
        x -= pymupdf.get_text_length(text, fontname="helv", fontsize=10)
    page.insert_text((x, y), text, fontsize=10)


def balance(page, *, ruled=False, extra=None):
    place(page, 55, 40, "Standalone Balance Sheet as at 31 March 2025")
    place(page, 55, 60, "All amounts in INR lakhs")
    place(page, 55, 87, "Particulars")
    place(page, 289, 87, "Note")
    place(page, 400, 87, "31 March 2025", right=True)
    place(page, 500, 87, "31 March 2024", right=True)
    for x, y, text, note, current, prior in [
        (55, 107, "Current assets", None, None, None),
        (65, 127, "Other assets", "4.1", "12.00", "(3.00)"),
        (65, 147, "Receivables from customers", "5", None, "14.00"),
        (65, 167, "Inventories in domestic", "6", "0.00", "-"),
        (65, 178, "warehouses", None, None, None),
        (55, 207, "Non-current assets", None, None, None),
        (65, 227, "Other assets", "7", "25.00", "22.00"),
        (55, 247, "Total assets", None, "37.00", "33.00"),
    ]:
        place(page, x, y, text)
        for edge, value in ((309, note), (400, current), (500, prior)):
            place(page, edge, y, value, right=True)
    if extra:
        extra(page)
    if ruled:
        for x in (50, 280, 335, 420, 515):
            page.draw_line((x, 74), (x, 255))
        for y in (74, 94, 114, 134, 154, 187, 214, 234, 255):
            page.draw_line((50, y), (515, y))


def save_balance(path: Path, *, ruled=False, rotate=False, extra=None):
    with pymupdf.open() as source:
        balance(source.new_page(width=560, height=350), ruled=ruled, extra=extra)
        if rotate:
            with pymupdf.open() as target:
                target.new_page(width=350, height=560).show_pdf_page(
                    pymupdf.Rect(0, 0, 350, 560), source, 0, rotate=90,
                )
                target.save(path)
        else:
            source.save(path)


@pytest.mark.parametrize(("ruled", "method"), [(False, "coordinates"), (True, "ruled")])
def test_table_cells_headers_notes_hierarchy_and_statuses(tmp_path, ruled, method):
    path = tmp_path / "balance.pdf"
    save_balance(path, ruled=ruled)
    (statement,) = extract_financial_tables(path)
    (block,) = statement.blocks
    assert statement.reporting_scope == "standalone"
    assert block.method == method
    assert [c.period_header.raw_text for c in block.columns if c.period_header] == [
        "31 March 2025", "31 March 2024",
    ]
    assert block.currency_unit_evidence[0].raw_text == "All amounts in INR lakhs"
    other = [r for r in block.rows if r.label_fragments[0].raw_text == "Other assets"]
    assert len(other) == 2 and other[0].row_id != other[1].row_id
    assert other[0].note_reference == "4.1"
    assert [c.raw_text for c in other[0].cells[-2:]] == ["12.00", "(3.00)"]
    assert all(c.eligibility.eligible for c in other[0].cells[-2:])
    assert all(c.eligibility.exclusion_reasons == () for c in other[0].cells[-2:])
    empty = next(r for r in block.rows if r.raw_text.startswith("Receivables"))
    assert [(c.raw_text, c.status) for c in empty.cells[-2:]] == [(None, "empty"), ("14.00", "reported")]
    inventory = next(r for r in block.rows if r.raw_text.startswith("Inventories"))
    assert len(inventory.label_fragments) == 2
    assert [(c.raw_text, c.status) for c in inventory.cells[-2:]] == [("0.00", "zero"), ("-", "dash")]
    assert inventory.cells[-2].eligibility.eligible
    assert inventory.cells[-1].eligibility.exclusion_reasons == ("status_dash",)
    category = next(r for r in block.rows if r.raw_text == "Current assets")
    assert category.kind == "category" and category.indentation < other[0].indentation
    assert [r.row_id for r in extract_financial_tables(path)[0].blocks[0].rows] == [
        r.row_id for r in block.rows
    ]


def test_rotated_bbox_intersects_original_value(tmp_path):
    path = tmp_path / "sideways.pdf"
    save_balance(path, rotate=True)
    (statement,) = extract_financial_tables(path)
    (block,) = statement.blocks
    assert block.rotation_applied != 0
    (cell,) = [c for row in block.rows for c in row.cells if c.raw_text == "(3.00)"]
    with pymupdf.open(path) as pdf:
        (glyph,) = pdf[0].search_for("(3.00)")
        box = pymupdf.Rect(cell.bbox)
        assert (box & glyph).get_area() / glyph.get_area() > 0.65


def cash(page, heading, prior="31 March 2024"):
    for x, y, text in [
        (55, 40, heading), (55, 60, "All amounts in INR lakhs"),
        (55, 87, "Particulars"), (325, 87, "31 March 2025"), (425, 87, prior),
        (55, 110, "Net cash from operating activities"), (55, 130, "Net cash from financing activities"),
    ]:
        place(page, x, y, text)
    for y in (110, 130):
        place(page, 395, y, "25.00", right=True)
        place(page, 495, y, "22.00", right=True)


def test_continuations_require_page_adjacency_and_flag_date_conflict(tmp_path):
    path = tmp_path / "cash.pdf"
    with pymupdf.open() as pdf:
        cash(pdf.new_page(), "Statement of Cash Flows for the year ended 31 March 2025")
        cash(pdf.new_page(), "Statement of Cash Flows (Contd.)")
        cash(pdf.new_page(), "Statement of Cash Flows (Contd.)", prior="31 March 2023")
        pdf.new_page()
        cash(pdf.new_page(), "Statement of Cash Flows (Contd.)")
        pdf.save(path)
    linked, conflict, orphan = extract_financial_tables(path)
    assert linked.source_pages == (1, 2) and linked.continuations == ((1, 2),)
    assert linked.reporting_scope == "unknown"
    assert "conflicting_continuation_headers" in conflict.blocks[0].warnings
    assert conflict.source_pages == (3,) and conflict.continuations == ()
    assert orphan.source_pages == (5,) and orphan.continuations == ()
    assert "invalid_continuation_linkage" in orphan.warnings


def test_unassigned_and_split_amounts_retain_raw_evidence(tmp_path):
    def extra(page):
        place(page, 55, 267, "Unclear account")
        place(page, 449, 267, "13.00", right=True)
        place(page, 55, 287, "Split account")
        place(page, 350, 287, "1,")
        place(page, 400, 287, "600.00", right=True)
        place(page, 500, 287, "23.00", right=True)
        place(page, 73, 297, "uncertain continuation")

    path = tmp_path / "misaligned.pdf"
    save_balance(path, extra=extra)
    block = extract_financial_tables(path)[0].blocks[0]
    unclear = next(r for r in block.rows if r.raw_text.startswith("Unclear account"))
    split = next(r for r in block.rows if r.raw_text.startswith("Split account"))
    assert "unassigned_numeric_tokens" in unclear.warnings
    assert any(w.raw_text == "13.00" for w in block.raw_words)
    assert "possible_split_numeric_value" in split.warnings
    assert any(c.status == "ambiguous" for c in split.cells)
    assert "ambiguous_multiline_row" in block.warnings


def test_missing_headers_produce_failed_block_with_source_evidence(tmp_path):
    path = tmp_path / "no-header.pdf"
    with pymupdf.open() as pdf:
        page = pdf.new_page()
        place(page, 55, 40, "Balance Sheet")
        place(page, 55, 70, "Total assets")
        place(page, 400, 70, "12.50")
        pdf.save(path)
    block = extract_financial_tables(path)[0].blocks[0]
    assert block.method == "failed"
    assert "missing_or_incomplete_headers" in block.warnings
    assert any(w.raw_text == "12.50" for w in block.raw_words)


def test_close_column_anchors_flag_tied_value_and_misaligned_headers(tmp_path):
    path = tmp_path / "close-columns.pdf"
    with pymupdf.open() as pdf:
        page = pdf.new_page()
        for x, y, text in [
            (55, 40, "Balance Sheet"),
            (55, 87, "Particulars"), (325, 87, "31 March 2025"), (425, 87, "31 March 2024"),
            (55, 110, "Total assets"), (55, 130, "Amount between columns"),
        ]:
            place(page, x, y, text)
        place(page, 400, 110, "1", right=True)
        place(page, 418, 110, "2", right=True)
        place(page, 409, 130, "3", right=True)
        pdf.save(path)
    (block,) = extract_financial_tables(path)[0].blocks
    assert "misaligned_reporting_dates" in block.warnings
    row = block.rows[-1]
    assert [cell.status for cell in row.cells[-2:]] == ["ambiguous", "ambiguous"]
    assert "ambiguous_column_assignment" in row.warnings
    first = block.rows[0].cells[-1]
    assert first.status == "reported"
    assert first.eligibility.exclusion_reasons == ("unresolved_column_identity",)
    assert "unknown_reporting_scope" in first.eligibility.review_indicators


def test_excludes_margin_furniture_and_reconciliation_note_heading(tmp_path):
    path = tmp_path / "furniture.pdf"
    with pymupdf.open() as pdf:
        page = pdf.new_page()
        cash(page, "Statement of Cash Flows")
        place(page, 55, 20, "Page 7")
        place(page, 55, 155, "Cash balances reported under Note No. 8.2")
        place(page, 55, 170, "Particulars")
        place(page, 325, 170, "31 March 2025")
        place(page, 425, 170, "31 March 2024")
        place(page, 55, 190, "Cash in bank")
        place(page, 395, 190, "26.00", right=True)
        place(page, 495, 190, "23.00", right=True)
        place(page, 55, page.rect.height - 20, "12 | Annual Report 2025")
        pdf.save(path)
    (statement,) = extract_financial_tables(path)
    first, second = statement.blocks
    assert [item.reason for item in first.excluded_lines] == [
        "page_furniture", "note_reference_heading", "page_furniture",
    ]
    assert all(item.source.bbox for item in first.excluded_lines)
    assert any(word.raw_text == "8.2" for word in first.raw_words)
    assert len(first.rows) == 2 and len(second.rows) == 1
    assert second.rows[0].cells[-1].raw_text == "23.00"
    assert second.rows[0].cells[-1].eligibility.eligible
    assert second.rows[0].cells[-1].eligibility.review_indicators == ("unknown_reporting_scope",)


def test_equity_retains_unlabeled_values_and_unresolved_columns(tmp_path):
    path = tmp_path / "equity.pdf"
    with pymupdf.open() as pdf:
        page = pdf.new_page()
        for x, y, text in [
            (55, 40, "Statement of Changes in Equity for the year ended 31 March 2025"),
            (55, 60, "Year ended 31 March 2025"),
            (55, 80, "Particulars"), (315, 80, "Retained earnings"), (450, 80, "Total"),
            (55, 100, "Opening balance"), (55, 145, "Capital movement"),
        ]:
            place(page, x, y, text)
        for y in (100, 125):
            place(page, 395, y, "25.00", right=True)
            place(page, 495, y, "22.00", right=True)
        pdf.save(path)
    (block,) = extract_financial_tables(path)[0].blocks
    labeled, unlabeled = block.rows[:2]
    assert labeled.cells[-1].eligibility.exclusion_reasons == ("unresolved_column_identity",)
    value = unlabeled.cells[-1]
    assert value.status == "reported" and value.raw_text == "22.00" and value.bbox
    assert value.eligibility.exclusion_reasons == ("unresolved_account_identity", "unresolved_column_identity")
    assert "ambiguous_multiline_row" in value.eligibility.review_indicators
    assert any("Retained earnings" in line.raw_text for line in block.header_fragments)
