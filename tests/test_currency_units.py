"""Scope, evidence, and exact units for draft financial observations."""

from dataclasses import replace
from decimal import Decimal
from pathlib import Path

import pytest

from src.financial.models import FinancialObservation, FinancialSource, FinancialValue
from src.financial.taxonomy import MetricKind
from src.financial.validation import assess_observation
from src.financial.validation.currency_units import (
    UnitDeclaration, collect_unit_declarations, find_currency_codes, interpret_reporting_scales,
    resolve_currency_units,
)
from src.financial.validation.models import ValidationEvidence, ValidationTarget
from src.ingestion.pdf_loader import PDFDocument, PDFPage
from src.ingestion.pipeline import IngestionResult
from src.ingestion.statement_detector import FinancialStatementSet, StatementDetection
from src.ingestion.table_extractor import (
    FinancialCell, FinancialColumn, FinancialStatement, SourceText, TableBlock, ValueEligibility,
)


@pytest.fixture
def draft():
    cell = FinancialCell("v1", "1,234.50", (1, 2, 3, 4), "reported", ValueEligibility(True, (), ()))
    source = FinancialSource("sha", "s1", "pnl", "t1", "r1", 4, cell)
    return FinancialObservation(
        source, "profit_and_loss", canonical_account_code="revenue", original_account_label="Revenue",
        mapping_status="mapped", review_status="needs_review",
        value=FinancialValue(Decimal("1234.50"), 2, MetricKind.MONETARY),
        review_reasons=("unresolved_currency_or_units", "other_issue"),
    )


def declaration(text, scope="document", *, metric=MetricKind.MONETARY, set_key="s1",
                basis="explicit_source", page=4, **options):
    target = ValidationTarget(
        "sha", None if scope == "document" else set_key,
        "pnl" if scope in {"statement", "table", "column", "row", "cell"} else None,
        "t1" if scope in {"table", "column", "row", "cell"} else None,
        "r1" if scope in {"row", "cell"} else None, "v1" if scope in {"column", "cell"} else None,
    )
    evidence = ValidationEvidence(target, "currency_units", basis, "curated_source",
                                  text, page, (1, 2, 3, 4))
    return UnitDeclaration(evidence, scope, metric, **options)


@pytest.mark.parametrize(("text", "code"), [
    ("inr", "INR"), ("Indian   Rupees", "INR"), ("₹", "INR"), ("US Dollars", "USD"),
    ("US$", "USD"), ("€", "EUR"), ("Pound Sterling", "GBP"), ("CAD", "CAD"),
])
def test_explicit_currencies(text, code):
    assert find_currency_codes(text) == (code,)


@pytest.mark.parametrize("text", ["$", "£", "`", "rupees", "USDX", "Underlying operations in India"])
def test_ambiguous_or_missing_currency(draft, text):
    result = resolve_currency_units(draft, (declaration(f"Amounts in {text} lakhs"),))
    assert result.currency.status == "unresolved"
    assert result.units.value == "lakh"


@pytest.mark.parametrize(("text", "name", "factor"), [
    ("BASE CURRENCY UNIT", "base", "1"), ("whole units", "base", "1"),
    ("THOUSANDS", "thousand", "1000"), ("LaKhs", "lakh", "100000"), ("lac", "lakh", "100000"),
    ("million", "million", "1000000"), ("Crores", "crore", "10000000"), ("billions", "billion", "1000000000"),
])
def test_reporting_scales(text, name, factor):
    assert interpret_reporting_scales(f"All amounts in INR {text}.") == ((name, Decimal(factor)),)


def test_specificity_scope_and_immutability(draft):
    original = draft
    document = declaration("INR base units")
    statement = declaration("USD thousands", "statement")
    table = declaration("EUR millions", "table")
    column = declaration("GBP billions", "column")
    other_set = declaration("INR lacs", "column", set_key="s2")
    unsupported = declaration("INR crores", "cell", basis="unsupported_assumption")
    all_evidence = (document, statement, table, column, other_set, unsupported)
    result = resolve_currency_units(draft, all_evidence)
    assert result == resolve_currency_units(draft, all_evidence)
    assert result.candidates == (document, statement, table, column)
    assert result.currency.value == "GBP" and result.multiplier == Decimal("1000000000")
    for count, expected in enumerate(("INR", "USD", "EUR"), 1):
        assert resolve_currency_units(draft, all_evidence[:count]).currency.value == expected
    assert result.currency.supporting == (column,)
    assert result.currency.evidence[0].bbox == (1, 2, 3, 4)
    assert result.addressed_review_reasons == ("unresolved_currency_or_units",)
    before = assess_observation(draft)
    after = assess_observation(draft, currency_units=result)
    assert [c.outcome for c in after.checks if c.policy.dimension == "currency_units"] == ["passed"] * 3
    assert [c for c in before.checks if c.policy.dimension != "currency_units"] == [
        c for c in after.checks if c.policy.dimension != "currency_units"
    ]
    assert after.blockers_for("calculation_approval")
    assert draft == original and draft.value.normalized_amount is None
    assert str(draft.value.reported_amount) == "1234.50"
    assert draft.review_reasons == ("unresolved_currency_or_units", "other_issue")
    with pytest.raises(ValueError, match="Cannot approve"):
        replace(draft, review_status="approved")
    with pytest.raises(ValueError, match="identity"):
        assess_observation(replace(draft, source=replace(draft.source, row_id="r2")), currency_units=result)


def test_conflicts_and_unspecified_base_unit(draft):
    missing = resolve_currency_units(draft, (declaration("USD"),))
    assert missing.currency.value == "USD"
    assert missing.units.status == "unresolved" and missing.multiplier is None
    items = (declaration("INR lacs", "table"), declaration("USD thousands", "table"))
    conflict = resolve_currency_units(draft, items)
    assert conflict.currency.conflicting == conflict.units.conflicting == items
    assert conflict.currency.status == conflict.units.status == conflict.convention.status == "conflicting"
    assert not conflict.addressed_review_reasons and conflict.multiplier is None
    checks = assess_observation(draft, currency_units=conflict).checks
    assert all(check.outcome == "unresolved" for check in checks if check.policy.dimension == "currency_units")


@pytest.mark.parametrize(("kind", "label", "unit", "multiplier"), [
    (MetricKind.SHARE_COUNT, "Weighted average shares (in millions)", "million_shares", Decimal("1000000")),
    (MetricKind.SHARE_COUNT, "Shares outstanding (shares)", "base_shares", Decimal("1")),
    (MetricKind.PERCENTAGE, "Operating margin (%)", "percent", None),
    (MetricKind.RATIO, "Interest coverage (times)", "times", None),
])
def test_nonmonetary_conventions(draft, kind, label, unit, multiplier):
    draft = replace(draft, canonical_account_code=None, mapping_status="unmapped",
                    original_account_label=label, value=replace(draft.value, metric_kind=kind))
    result = resolve_currency_units(draft, (declaration("INR billions"),))
    assert result.currency.status == "not_applicable"
    assert result.units.value == unit and result.multiplier == multiplier
    assert result.convention.status == "verified"
    unresolved = resolve_currency_units(replace(draft, original_account_label="Unlabelled metric"))
    assert unresolved.convention.status == "unresolved"


def test_per_share_exception_and_currency_only_inheritance(draft):
    eps = replace(draft, canonical_account_code="basic_eps", original_account_label="Basic (in ₹)",
                  value=replace(draft.value, metric_kind=MetricKind.PER_SHARE))
    general = declaration("INR billions")
    result = resolve_currency_units(eps, (general,))
    assert result.currency.value == "INR" and result.currency.method == "row"
    assert result.convention.value == "currency_per_share" and result.multiplier == Decimal(1)
    missing = resolve_currency_units(replace(eps, original_account_label="Basic earnings per share"), (general,))
    assert missing.currency.value == "INR" and missing.units.status == "unresolved"
    assert missing.multiplier is None


def block(key, page, caption="", col_header="31 March 2025"):
    evidence = (SourceText(caption, (100, 15, 190, 22)),) if caption else ()
    header = SourceText("Particulars", (50, 30, 230, 40))
    col = FinancialColumn("v1", "value", SourceText(col_header, (150, 30, 210, 40)) if col_header else None)
    return TableBlock(key, page, "coordinates", 0, (50, 30, 230, 200), (col,), (header,), evidence, (), (), ())


def ingestion(blocks, *, continuations=(), shared_note=False):
    note = StatementDetection(3, "notes", "unknown", "Notes to financial statements", "", (), ())
    groups = (FinancialStatementSet(None, None, "unknown", (note,), (), (), "s1"),)
    if shared_note:
        groups += (replace(groups[0], statement_set_key="s2"),)
    document = PDFDocument(Path("source.pdf"), "sha", {}, (PDFPage(
        3, "Sales denominated in US Dollars.\n\nThe financial statements of the Company are\n"
           "presented in Indian rupees, which is its functional currency.",
    ),))
    statement = FinancialStatement("sha", "pnl", "profit_and_loss", "unknown", None, None,
                                   (4, 5), continuations, blocks, (), "s1")
    return IngestionResult(document.source_path, document, groups, (statement,), (),
                           "completed", (), None)


def test_collection_and_continuation_only_with_established_link(draft):
    blocks = (block("t1", 4, "All amounts in ` lakhs, unless otherwise stated"), block("t2", 5))
    ingestion_result = ingestion(blocks, continuations=((4, 5),))
    next_page = replace(draft, source=replace(draft.source, block_id="t2", page_number=5))
    items = collect_unit_declarations(ingestion_result)
    result = resolve_currency_units(next_page, items)
    assert result.currency.value == "INR" and result.currency.method == "statement_set"
    assert "are\npresented" in result.currency.evidence[0].excerpt
    assert result.currency.evidence[0].page_number == 3
    assert result.units.evidence[0].method == "linked_continuation"
    assert result.units.evidence[0].page_number == 4 and "`" in result.units.evidence[0].excerpt
    assert result.multiplier == Decimal(100000)
    assert resolve_currency_units(next_page, collect_unit_declarations(
        replace(ingestion_result, financial_statements=(replace(ingestion_result.financial_statements[0],
                                                               continuations=()),)),
    )).units.status == "unresolved"
    assert resolve_currency_units(next_page, collect_unit_declarations(
        ingestion(blocks, continuations=((4, 5),), shared_note=True),
    )).currency.status == "unresolved"


def test_continuation_does_not_override_local_or_supporting_table(draft):
    first = block("t1", 4, "All amounts in INR lakhs")
    current = block("t2", 5, "(USD thousands)")
    next_page = replace(draft, source=replace(draft.source, block_id="t2", page_number=5))
    result = resolve_currency_units(next_page, collect_unit_declarations(ingestion(
        (first, current), continuations=((4, 5),),
    )))
    assert result.currency.value == "USD" and result.multiplier == Decimal(1000)
    result = resolve_currency_units(next_page, collect_unit_declarations(ingestion(
        (first, block("t2", 5), block("t3", 5)), continuations=((4, 5),),
    )))
    assert result.units.status == "unresolved"
    mismatched = block("t2", 5, col_header="31 March 2024")
    result = resolve_currency_units(next_page, collect_unit_declarations(ingestion(
        (first, mismatched), continuations=((4, 5),),
    )))
    assert result.units.status == "unresolved"


def test_column_overrides_statement_and_malformed_candidates_are_ignored(draft):
    blocks = (block("t1", 4, "All amounts in INR lakhs", "31 March 2025 (USD millions)"),)
    result = resolve_currency_units(draft, collect_unit_declarations(ingestion(blocks)))
    assert result.currency.value == "USD" and result.units.method == "column"
    assert result.multiplier == Decimal(1000000)
    result = resolve_currency_units(draft, collect_unit_declarations(ingestion(
        (block("t1", 4, "Totals discussed in USD Millions"),),
    )))
    assert result.currency.value == "INR" and result.units.status == "unresolved"


def test_policy_preserves_conflicting_currency_claims(draft):
    source = ingestion((block("t1", 4),))
    page = PDFPage(3, "The financial statements are presented in Indian rupees and US dollars.")
    source = replace(source, document=replace(source.document, pages=(page,)))
    result = resolve_currency_units(draft, collect_unit_declarations(source))
    assert result.currency.status == "conflicting"
    assert "Indian rupees and US dollars" in result.currency.evidence[0].excerpt


def test_printed_percentage_retains_its_own_convention(draft):
    cell = replace(draft.source.cell, raw_text="12.50%")
    draft = replace(draft, source=replace(draft.source, cell=cell), canonical_account_code=None,
                    mapping_status="unmapped", value=replace(draft.value, metric_kind=MetricKind.PERCENTAGE))
    result = resolve_currency_units(draft)
    assert result.units.value == "percent" and result.multiplier is None
    assert result.units.evidence[0].excerpt == "12.50%"


def test_multiple_column_declarations_conflict(draft):
    blocks = (block("t1", 4, col_header="31 March 2025 (USD millions) (EUR thousands)"),)
    result = resolve_currency_units(draft, collect_unit_declarations(ingestion(blocks)))
    assert result.units.status == result.currency.status == "conflicting"
    assert len(result.currency.conflicting) == 2
