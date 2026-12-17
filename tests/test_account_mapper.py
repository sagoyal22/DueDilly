import pytest

from src.financial.account_mapper import AccountMappingInput, map_account
from src.financial.taxonomy import LineKind, MetricKind
from src.ingestion.table_extractor import FinancialCell, FinancialRow, SourceText


@pytest.mark.parametrize(("label", "heading", "code"), [
    ("(ii) Other financial assets", "Non-current assets", "noncurrent_other_financial_assets"),
    ("(v) Other financial assets", "Current assets", "current_other_financial_assets"),
    ("Borrowings", "Current liabilities", "current_borrowings"),
    ("Borrowings", "Non‑current liabilities", "noncurrent_borrowings"),
    ("(b) Provisions", "Non-current liabilities", "noncurrent_provisions"),
    ("(d) Provisions", "Current liabilities", "current_provisions"),
])
def test_balance_sheet_hierarchy(label, heading, code):
    decision = map_account(AccountMappingInput(label, "balance_sheet", neighboring_headings=(heading,)))
    assert (decision.status, decision.canonical_account_code) == ("mapped", code)


def test_missing_and_conflicting_hierarchy_preserve_candidates():
    ambiguous = map_account(AccountMappingInput("Other financial assets", "balance_sheet"))
    assert ambiguous.status == "ambiguous" and ambiguous.canonical_account is None
    assert set(ambiguous.candidate_codes) == {"current_other_financial_assets", "noncurrent_other_financial_assets"}
    conflicting = map_account(AccountMappingInput(
        "Borrowings", "balance_sheet", category_path=("liabilities", "current"),
        neighboring_headings=("Non-current liabilities",),
    ))
    assert conflicting.reason == "conflicting_category_context"
    inherited = map_account(AccountMappingInput(
        "Other financial assets", "balance_sheet", category_path=("assets", "current", "financial"),
        neighboring_headings=("Current assets", "Financial assets"),
    ))
    assert inherited.canonical_account_code == "current_other_financial_assets"


def test_exact_normalized_and_cross_statement_finance_costs():
    first = map_account(AccountMappingInput("Finance costs", "profit_and_loss"))
    second = map_account(AccountMappingInput("  FINANCE\n COSTS", "cash_flow"))
    assert (first.canonical_account_code, first.match_method) == ("finance_costs", "exact")
    assert (second.canonical_account_code, second.match_method) == ("cf_finance_cost_adjustment", "normalized")
    assert map_account(AccountMappingInput("Finance costs", "balance_sheet")).status == "unsupported"


@pytest.mark.parametrize(("label", "primary", "support"), [
    ("Proceeds from current borrowings", "cf_current_borrowing_proceeds", "cf_debt_reconciliation_current_proceeds"),
    ("Proceeds from current borrowings (net)", "cf_current_borrowings_net", "cf_debt_reconciliation_current_net"),
])
def test_net_qualifier_and_borrowing_block_context(label, primary, support):
    assert map_account(AccountMappingInput(label, "cash_flow")).status == "ambiguous"
    assert map_account(AccountMappingInput(label, "cash_flow", table_context="primary")).canonical_account_code == primary
    decision = map_account(AccountMappingInput(label, "cash_flow", table_context="borrowings_reconciliation"))
    assert decision.canonical_account_code == support


def test_closing_cash_roles_and_supporting_account_context():
    label = "Cash and cash equivalents at the end of the year"
    assert map_account(AccountMappingInput(label, "cash_flow", table_context="primary")).canonical_account_code == "cf_closing_cash"
    assert map_account(AccountMappingInput(label, "cash_flow", table_context="cash_components")).canonical_account_code == "cf_cash_breakdown_closing"
    assert map_account(AccountMappingInput("Cash on hand", "cash_flow")).reason == "required_context_missing"
    assert map_account(AccountMappingInput("Cash on hand", "cash_flow", table_context="primary")).status == "ambiguous"


@pytest.mark.parametrize(("label", "code"), [("(1) Basic (in ₹)", "basic_eps"), ("(2) Diluted (in ₹)", "diluted_eps")])
def test_eps_requires_heading_and_preserves_metric(label, code):
    assert map_account(AccountMappingInput(label, "profit_and_loss")).reason == "required_context_missing"
    decision = map_account(AccountMappingInput(
        label, "profit_and_loss", neighboring_headings=("IX. Earnings per equity share (Face Value ₹10 each)",),
    ))
    assert decision.canonical_account_code == code
    assert decision.canonical_account.metric_kind is MetricKind.PER_SHARE


@pytest.mark.parametrize("label", [
    "Gross revenue from operations", "Proceeds from current borrowings (gross)",
    "Borrowings and leases", "Opening cash and cash equivalents at the end of the year",
    "Current provisions",  # Tested against the wrong statement.
])
def test_full_label_matching_preserves_meaningful_qualifiers(label):
    assert map_account(AccountMappingInput(label, "cash_flow")).status == "unsupported"


def test_structural_unresolved_and_line_role_decisions():
    assert map_account(AccountMappingInput("Trade payables", "balance_sheet", row_kind="category")).reason == "structural_row"
    assert map_account(AccountMappingInput(None, "balance_sheet", row_kind="unresolved")).status == "ambiguous"
    assert map_account(AccountMappingInput(None, "balance_sheet")).reason == "missing_label"
    assert map_account(AccountMappingInput(
        "TOTAL ASSETS", "balance_sheet", line_kind=LineKind.ACCOUNT,
    )).reason == "context_conflicts_with_alias"
    assert map_account(AccountMappingInput(
        "TOTAL ASSETS", "balance_sheet", line_kind=LineKind.TOTAL,
    )).canonical_account_code == "total_assets"


def test_ingestion_adapter_keeps_original_label_and_bounds():
    box = (1.0, 2.0, 20.0, 5.0)
    fragment = SourceText("Revenue from operations", box)
    row = FinancialRow("row-1", "Revenue from operations  20.00", box, "account", (fragment,),
                       1.0, "21", (FinancialCell("label", "Revenue from operations", box, "reported"),))
    decision = map_account(AccountMappingInput.from_row(row, "profit_and_loss"))
    assert decision.canonical_account_code == "revenue"
    assert decision.evidence.original_label == "Revenue from operations"
    assert decision.evidence.source_evidence == (fragment,)
