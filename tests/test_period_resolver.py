from dataclasses import replace
from datetime import date

import pytest

from src.financial.period_resolver import (
    ColumnLocation, ContinuationColumn, FiscalPeriodEvidence, PeriodEvidence,
    parse_reporting_date, resolve_reporting_period,
)
from src.financial.taxonomy import ACCOUNTS_BY_CODE, PeriodKind, PeriodSemantics
from src.ingestion.table_extractor import SourceText

END = date(2025, 3, 31)
START = date(2024, 4, 1)
HEADER = SourceText("31 March, 2025", (1, 2, 3, 4))
WINDOW = FiscalPeriodEvidence(START, END, "1 April 2024 through 31 March 2025")


@pytest.mark.parametrize("text", [
    "31 March, 2025", "31 March,2025", "31 March 2025", "31 Mar. 2025",
    "March 31, 2025", "Mar 31 2025", "31-Mar-2025", "2025-03-31", " 31\nMARCH 2025 ",
])
def test_date_formats(text):
    assert parse_reporting_date(text) == END


@pytest.mark.parametrize("text", ["03/04/2025", "FY 2025", "31 February 2025", "2025-02-29", "31 Mars 2025"])
def test_ambiguous_or_invalid_dates_are_not_guessed(text):
    assert parse_reporting_date(text) is None


def test_balance_sheet_as_of_and_comparative_citations():
    evidence = PeriodEvidence(
        "balance_sheet", HEADER, "Balance Sheet as at 31 March 2025", "2025-03-31",
    )
    result = resolve_reporting_period(evidence)
    assert result.status == "resolved" and result.method == ("column_header",)
    assert result.evidence is evidence and result.period.header is HEADER
    assert result.period.kind is PeriodKind.INSTANT and result.period.start is None
    assert result.period.end == END and result.period.column_context == "current"
    comparative = resolve_reporting_period(replace(evidence, column_header="As of March 31, 2024"))
    assert comparative.period.end == date(2024, 3, 31)
    assert comparative.period.column_context == "comparative"


def test_ended_heading_requires_explicit_start_for_complete_interval():
    evidence = PeriodEvidence("profit_and_loss", "Year ended 31 March 2025", statement_set_end=END)
    partial = resolve_reporting_period(evidence)
    assert partial.status == "partial" and partial.period.end == END and partial.period.start is None
    assert partial.review_reasons == ("interval_start_not_established",)
    resolved = resolve_reporting_period(replace(evidence, fiscal_periods=(WINDOW,)))
    assert resolved.status == "resolved" and resolved.period.start == START
    assert "explicit_fiscal_period" in resolved.method
    quarter = resolve_reporting_period(replace(evidence, column_header="Three months ended 31 March 2025"))
    assert quarter.status == "partial"


def test_explicit_interval_and_statement_range_apply_only_to_the_matching_column():
    explicit = resolve_reporting_period(PeriodEvidence(
        "profit_and_loss", "April 1, 2024 – March 31, 2025", statement_set_end=END,
    ))
    assert explicit.status == "resolved" and explicit.period.start == START
    evidence = PeriodEvidence(
        "profit_and_loss", statement_heading="Profit and Loss from 1 April 2024 to 31 March 2025",
        column_context="current",
    )
    resolved = resolve_reporting_period(evidence)
    assert (resolved.period.start, resolved.period.end) == (START, END)
    prior = resolve_reporting_period(replace(evidence, column_context=None, column_header="2024-03-31"))
    assert prior.status == "partial" and prior.period.start is None
    assert prior.period.column_context == "comparative"


def test_opening_and_closing_cash_follow_account_semantics():
    evidence = PeriodEvidence("cash_flow", HEADER, statement_set_end=END,
                              account=ACCOUNTS_BY_CODE["cf_opening_cash"])
    unresolved = resolve_reporting_period(evidence)
    assert unresolved.status == "unresolved" and unresolved.period.end is None
    opening = resolve_reporting_period(replace(evidence, fiscal_periods=(WINDOW,)))
    assert opening.status == "resolved" and opening.period.instant_role is PeriodSemantics.OPENING
    assert opening.period.start is None and opening.period.end == START
    assert opening.period.column_context == "current"
    closing = resolve_reporting_period(replace(evidence, account=ACCOUNTS_BY_CODE["cf_closing_cash"]))
    assert closing.period.end == END and closing.period.instant_role is PeriodSemantics.CLOSING
    movement = resolve_reporting_period(replace(evidence, account=ACCOUNTS_BY_CODE["cf_net_cash_change"]))
    assert movement.status == "partial" and movement.period.kind is PeriodKind.INTERVAL
    assert resolve_reporting_period(replace(evidence, account=None)).status == "unresolved"


@pytest.mark.parametrize(("fields", "reason"), [
    ({"column_context": "comparative"}, "column_context_conflicts_with_period_anchor"),
    ({"column_header": "2026-03-31"}, "column_context_conflicts_with_period_anchor"),
    ({"statement_heading": "Income Statement for the year ended 31 March 2024"}, "conflicting_statement_period_anchors"),
    ({"column_header": "31 March 2025 to 1 April 2024"}, "reversed_reporting_interval"),
    ({"column_header": "As at March 31, 2025"}, "column_period_kind_conflicts_with_account"),
    ({"fiscal_periods": (WINDOW, FiscalPeriodEvidence(date(2024, 7, 1), END, "Different start"))},
     "conflicting_interval_starts"),
])
def test_conflicts_are_reported(fields, reason):
    inputs = {"statement_type": "profit_and_loss", "statement_set_end": END, "column_header": HEADER}
    result = resolve_reporting_period(PeriodEvidence(**(inputs | fields)))
    assert result.status == "ambiguous" and result.review_reasons == (reason,)
    assert result.period.start is None and result.period.end is None


def test_invalid_column_and_unidentified_column_do_not_inherit_statement_end():
    evidence = PeriodEvidence("balance_sheet", "FY 2025", statement_set_end=END, column_context="current")
    assert resolve_reporting_period(evidence).review_reasons == ("unreadable_column_period",)
    assert resolve_reporting_period(replace(evidence, column_header=None, column_context=None)).status == "unresolved"
    assert resolve_reporting_period(replace(evidence, column_header=None)).period.end == END


def test_continuation_requires_same_set_statement_table_and_column():
    first = ColumnLocation("set-0001", "cash", "primary", "value_2", 12)
    next_page = replace(first, page_number=13)
    evidence = PeriodEvidence(
        "cash_flow", account=ACCOUNTS_BY_CODE["cf_closing_cash"], statement_set_end=END,
        location=next_page, continued_from_page=12, continuation_column=ContinuationColumn(first, "31 March 2024"),
    )
    result = resolve_reporting_period(evidence)
    assert result.status == "resolved" and result.method == ("verified_continuation_column",)
    assert result.period.column_context == "comparative" and result.period.end == date(2024, 3, 31)
    for field, value in (("statement_set_key", "set-0002"), ("statement_id", "other"),
                         ("table_key", "cash_components"), ("column_id", "value_1")):
        unknown = resolve_reporting_period(replace(evidence, location=replace(next_page, **{field: value})))
        assert unknown.review_reasons == ("unverified_continuation_column",)
    conflict = resolve_reporting_period(replace(evidence, column_header=HEADER))
    assert conflict.review_reasons == ("conflicting_continuation_period",)
