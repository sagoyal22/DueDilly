from dataclasses import replace
from datetime import date
from decimal import Decimal
from pathlib import Path

import pytest

from src.financial.record_extractor import extract_financial_records
from src.financial.taxonomy import MetricKind, PeriodKind, PeriodSemantics
from src.ingestion.pipeline import IngestionResult
from src.ingestion.statement_detector import FinancialStatementSet, StatementDetection
from src.ingestion.table_extractor import (
    FinancialCell, FinancialColumn, FinancialRow, FinancialStatement, NonfinancialLine,
    SourceText, TableBlock, ValueEligibility,
)

ELIGIBLE = ValueEligibility(True, (), ("unresolved_currency_or_units",))
WITHHELD = ValueEligibility(False, ("unresolved_column_identity",), ())


def row(identity, label, y, amounts=(), *, kind="account", eligibility=ELIGIBLE, note=None):
    box = (20, y, 150, y + 4)
    fragment = SourceText(label, box)
    cells = (FinancialCell("label", label, box, "reported"),) + tuple(
        FinancialCell(f"value_{i}", raw, (150 + i * 20, y, 160 + i * 20, y + 4),
                      "reported" if raw != "-" else "dash", eligibility)
        for i, raw in enumerate(amounts, start=1)
    )
    return FinancialRow(identity, label, box, kind, (fragment,), 20, note, cells)


def block(identity, page, top, rows, *, excluded=()):
    header = SourceText("Particulars", (20, top, 90, top + 4))
    columns = (FinancialColumn("label", "label"),) + tuple(
        FinancialColumn(f"value_{i}", "value", SourceText(f"31 March {year}", (100, top, 160, top + 4)))
        for i, year in enumerate((2025, 2024), start=1)
    )
    return TableBlock(identity, page, "coordinates", 0, header.bbox, columns, (header,),
                      (SourceText("All amounts in thousands", (20, 5, 150, 9)),),
                      rows, (), (), excluded)


def ingestion(kind, *blocks, scope="standalone"):
    pages = tuple(sorted({b.source_page for b in blocks}))
    hits = tuple(StatementDetection(
        page, kind, scope, "Statement heading", "Body", (), (), "set-0001",
    ) for page in pages)
    group = FinancialStatementSet("Example", "2025-03-31", scope, hits, (), (), "set-0001")
    stmt = FinancialStatement("hash", "statement", kind, scope, "Example", "2025-03-31",
                              pages, tuple(zip(pages, pages[1:])), blocks, (), "set-0001")
    return IngestionResult(Path("example.pdf"), None, (group,), (stmt,), (), "completed", (), None)


def test_balance_sheet_hierarchy_provenance_repeat_accounts_and_comparative_columns():
    rows = (
        row("h1", "Non-current assets", 20, kind="fragment"),
        row("a1", "(ii) Other financial assets", 30, ("(12.50)", "11.00"), note="5.2"),
        row("h2", "Current assets", 40, kind="category"),
        row("a2", "(v) Other financial assets", 50, ("20.00",)),
        row("t", "TOTAL ASSETS", 60, ("101.00",)),
        row("h3", "Non-current liabilities", 70, kind="category"),
        row("l1", "Borrowings", 80, ("14.00",)),
        row("l2", "Provisions", 90, ("12.00",)),
        row("h4", "Current liabilities", 100, kind="fragment"),
        row("l3", "Borrowings", 110, ("15.00",)),
        row("l4", "Provisions", 120, ("13.00",)),
    )
    result = extract_financial_records(ingestion("balance_sheet", block("assets", 3, 10, rows), scope="unknown"),
                                       ingestion_run_id=42)
    assert [o.canonical_account_code for o in result.observations] == [
        "noncurrent_other_financial_assets", "noncurrent_other_financial_assets",
        "current_other_financial_assets", "total_assets", "noncurrent_borrowings",
        "noncurrent_provisions", "current_borrowings", "current_provisions",
    ]
    first, second = result.observations[:2]
    assert first.source.cell is rows[1].cells[1]
    assert first.source.cell.bbox == rows[1].cells[1].bbox and first.source.page_number == 3
    assert (first.source.row_id, first.source.block_id, first.source.note_reference,
            first.source.statement_set_key, first.source.ingestion_run_id) == ("a1", "assets", "5.2", "set-0001", 42)
    assert first.original_account_label == "(ii) Other financial assets"
    assert first.source_category_path == ("Non-current assets",)
    assert first.value.reported_amount.as_tuple() == Decimal("-12.50").as_tuple()
    assert first.value.reported_scale == 2
    assert first.period.kind is PeriodKind.INSTANT and first.period.end == date(2025, 3, 31)
    assert second.period.column_context == "comparative" and second.period.end == date(2024, 3, 31)
    assert "unknown_reporting_scope" in first.review_reasons
    assert first.value.currency_code is first.value.normalized_amount is first.value.unit_multiplier is None
    assert result.summary.eligible_slots == result.summary.assembled == 8


def test_cash_flow_supporting_captions_attach_only_to_next_same_page_block():
    input_report = ingestion("cash_flow",
        block("primary", 6, 10, (
            row("heading", "Cash flow from financing activities", 20, kind="category"),
            row("p1", "Proceeds from current borrowings (net)", 30, ("4.00",)),
            row("p2", "Net cash inflow/(outflow) from financing activities", 40, ("4.00",)),
            row("p3", "Cash and cash equivalents at the beginning of the year", 50, ("5.00",)),
            row("p4", "Cash and cash equivalents at the end of the year", 60, ("9.00",)),
        ), excluded=(NonfinancialLine(SourceText(
            "Cash and cash equivalents reported under note no. 8.2", (20, 70, 150, 74),
        ), "note_reference_heading"),)),
        block("cash", 6, 80, (
            row("c1", "Cash on hand", 90, ("2.00",)),
            row("c2", "Cash and cash equivalents at the end of the year", 100, ("9.00",)),
            row("caption", "Net debt reconciliation", 110, kind="category"),
        )),
        block("borrowing", 6, 120, (row("d1", "Proceeds from current borrowings (net)", 130, ("4.00",)),)),
        block("unknown", 7, 10, (row("other", "Proceeds from current borrowings (net)", 20, ("4.00",)),)),
    )
    result = extract_financial_records(input_report)
    assert [o.canonical_account_code for o in result.observations] == [
        "cf_current_borrowings_net", "cf_financing_cash", "cf_opening_cash", "cf_closing_cash",
        "cf_cash_on_hand_component", "cf_cash_breakdown_closing", "cf_debt_reconciliation_current_net", None,
    ]
    opening, closing = result.records[2:4]
    assert opening.period.review_reasons == ("opening_date_not_established",)
    assert closing.observation.period.instant_role is PeriodSemantics.CLOSING
    assert closing.observation.period.end == date(2025, 3, 31)
    assert result.records[-1].mapping.status == "ambiguous"
    assert result.records[-1].observation.source.page_number == 7


def test_eps_and_unmapped_drafts_remain_unapproved_and_partial():
    data = ingestion("profit_and_loss", block("profit", 4, 10, (
        row("r", "Revenue from operations", 20, ("999.00",)),
        row("h", "IX. Earnings per equity share (Face Value ₹10 each)", 30, kind="fragment"),
        row("a", "(1) Basic (in ₹)", 40, ("12.40",)),
        row("b", "(2) Diluted (in ₹)", 50, ("11.00",)),
        row("unmapped", "Unlisted financial line", 60, ("7.00",)),
    )))
    result = extract_financial_records(data)
    assert [o.canonical_account_code for o in result.observations] == ["revenue", "basic_eps", "diluted_eps", None]
    assert result.observations[1].value.metric_kind is MetricKind.PER_SHARE
    assert result.observations[1].value.currency_code is None
    assert result.records[-1].mapping.status == "unsupported"
    assert result.summary.assembled == 4 and result.summary.approved == 0
    assert result.summary.period_statuses == {"partial": 4}
    assert all(o.review_status == "needs_review" and o.period.start is None for o in result.observations)
    with pytest.raises(ValueError, match="Cannot approve"):
        replace(result.observations[0], review_status="approved")


def test_ineligible_equity_and_malformed_eligible_identity_are_accounted_for():
    data = ingestion("changes_in_equity", block("equity", 5, 10, (
        row("withheld", "Other equity", 20, ("3.00",), eligibility=WITHHELD),
    )))
    excluded = extract_financial_records(data)
    assert not excluded.observations and excluded.summary.excluded == 1
    assert excluded.exclusions[0].cell.eligibility is WITHHELD
    assert excluded.exclusions[0].identity.statement_set_key == "set-0001"
    source = ingestion("balance_sheet", block("assets", 3, 10, (row("a", "Total assets", 20, ("25",)),)))
    invalid = replace(source, statement_sets=())
    failure = extract_financial_records(invalid)
    assert failure.summary.assembly_failures == failure.summary.eligible_slots == 1
    assert failure.failures[0].reason == "unverified_statement_set_association"
    assert failure.failures[0].cell.raw_text == "25"


def test_eligible_parser_failure_retains_draft_and_reason():
    data = ingestion("balance_sheet", block("assets", 3, 10, (row("a", "Total assets", 20, ("12,34",)),)))
    result = extract_financial_records(data)
    (record,) = result.records
    assert record.parsing.status == "invalid" and record.observation.value.reported_amount is None
    assert "invalid_digit_grouping_or_decimal_separator" in record.observation.review_reasons
    assert result.summary.assembled == 1 and result.summary.assembly_failures == 0


def test_unknown_peer_heading_ends_ancestry_and_block_warnings_stay_separate():
    data = ingestion("balance_sheet", replace(block("assets", 3, 10, (
        row("section", "Current assets", 20, kind="category"),
        row("a", "Other financial assets", 30, ("12.00",)),
        row("peer", "Unrecognized disclosure", 40, kind="category"),
        row("b", "Other financial assets", 50, ("13.00",)),
    )), warnings=("ambiguous_multiline_row",)))
    first, second = extract_financial_records(data).records
    assert first.mapping.canonical_account_code == "current_other_financial_assets"
    assert second.mapping.status == "ambiguous"
    assert first.block_warnings == ("ambiguous_multiline_row",)
    assert "ambiguous_multiline_row" not in first.observation.review_reasons


def test_same_label_in_two_sets_keeps_scope_evidence_and_source_identity():
    first = ingestion("balance_sheet", block("a", 3, 10, (row("r", "Total assets", 20, ("25.00",)),)))
    second = ingestion("balance_sheet", block("a", 4, 10, (row("r", "Total assets", 20, ("25.00",)),)),
                       scope="unknown")
    group = second.statement_sets[0]
    key = "set-0002"
    group = replace(group, statement_set_key=key,
                    detections=tuple(replace(hit, statement_set_key=key) for hit in group.detections))
    combined = replace(first, statement_sets=(*first.statement_sets, group),
                       financial_statements=(*first.financial_statements,
                                             replace(second.financial_statements[0], statement_set_key=key)))
    current, other = extract_financial_records(combined).observations
    assert current.value.reported_amount == other.value.reported_amount
    assert current.source.statement_set_key != other.source.statement_set_key
    assert current.source.page_number != other.source.page_number
    assert current.reporting_scope == "standalone" and other.reporting_scope == "unknown"
    duplicated = replace(combined, statement_sets=(*combined.statement_sets, group))
    blocked = extract_financial_records(duplicated)
    assert blocked.summary.assembled == blocked.summary.assembly_failures == 1
    assert blocked.failures[0].identity.statement_set_key == key


def test_continuation_with_missing_column_header_does_not_reuse_prior_page_date():
    first = block("first", 3, 10, (row("a", "Total assets", 20, ("25.00",)),))
    continuation = block("continuation", 4, 10, (row("b", "Total assets", 20, ("26.00",)),))
    continuation = replace(continuation, columns=(continuation.columns[0],
                           replace(continuation.columns[1], period_header=None), continuation.columns[2]))
    result = extract_financial_records(ingestion("balance_sheet", first, continuation))
    assert result.records[0].period.status == "resolved"
    assert result.records[1].period.status == "unresolved"
    assert result.records[1].observation.period.end is None
    assert "reporting_end_not_established" in result.records[1].observation.review_reasons
