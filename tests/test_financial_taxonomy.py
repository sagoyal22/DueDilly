import re

from src.financial.taxonomy import ACCOUNTS_BY_CODE, CANONICAL_ACCOUNTS, LineKind, MetricKind, PeriodSemantics


def test_canonical_catalog_is_unique_and_complete():
    assert len(ACCOUNTS_BY_CODE) == len(CANONICAL_ACCOUNTS)
    assert {a.statement_type for a in CANONICAL_ACCOUNTS} == {"balance_sheet", "profit_and_loss", "cash_flow"}
    for account in CANONICAL_ACCOUNTS:
        assert re.fullmatch("[a-z][a-z0-9_]*", account.code)
        assert account.name and account.category and account.definition and account.aliases
        assert isinstance(account.metric_kind, MetricKind)
        assert isinstance(account.line_kind, LineKind)
        assert isinstance(account.period_semantics, PeriodSemantics)
        assert all(alias.strip() for alias in account.aliases)


def test_repeated_aliases_have_separate_contexts():
    for label in ("Other financial assets", "Borrowings", "Provisions",
                  "Cash and cash equivalents at the end of the year"):
        matches = [a for a in CANONICAL_ACCOUNTS if label in a.aliases]
        assert len(matches) == 2
        assert len({a.category for a in matches}) == 2
    assert ACCOUNTS_BY_CODE["cf_finance_cost_adjustment"].statement_type == "cash_flow"
    assert ACCOUNTS_BY_CODE["finance_costs"].statement_type == "profit_and_loss"


def test_reporting_semantics_match_balances_movements_and_eps():
    assert all(a.period_semantics is PeriodSemantics.AS_OF
               for a in CANONICAL_ACCOUNTS if a.statement_type == "balance_sheet")
    assert all(a.period_semantics is PeriodSemantics.INTERVAL
               for a in CANONICAL_ACCOUNTS if a.statement_type == "profit_and_loss")
    assert ACCOUNTS_BY_CODE["cf_opening_cash"].period_semantics is PeriodSemantics.OPENING
    assert ACCOUNTS_BY_CODE["cf_closing_cash"].period_semantics is PeriodSemantics.CLOSING
    assert ACCOUNTS_BY_CODE["cf_net_cash_change"].period_semantics is PeriodSemantics.INTERVAL
    assert {a.code for a in CANONICAL_ACCOUNTS if a.metric_kind is MetricKind.PER_SHARE} == {
        "basic_eps", "diluted_eps",
    }


def test_catalog_describes_reported_lines_and_excludes_calculations():
    assert ACCOUNTS_BY_CODE["inventory"].line_kind is LineKind.ACCOUNT
    assert ACCOUNTS_BY_CODE["total_expenses"].line_kind is LineKind.SUBTOTAL
    assert ACCOUNTS_BY_CODE["total_assets"].line_kind is LineKind.TOTAL
    assert {"ebitda", "free_cash_flow", "total_debt", "current_ratio"}.isdisjoint(ACCOUNTS_BY_CODE)
    assert ACCOUNTS_BY_CODE["cf_long_lived_asset_movement"].code != ACCOUNTS_BY_CODE["cf_capital_expenditure"].code
