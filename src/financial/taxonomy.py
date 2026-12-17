"""Canonical identities for reported observations, with candidate aliases."""

from dataclasses import dataclass
from enum import StrEnum
from types import MappingProxyType

from src.ingestion.statement_detector import StatementType


class MetricKind(StrEnum):
    MONETARY = "monetary"
    PER_SHARE = "per_share"
    SHARE_COUNT = "share_count"
    PERCENTAGE = "percentage"
    RATIO = "ratio"


class PeriodKind(StrEnum):
    INSTANT = "instant"
    INTERVAL = "interval"


class PeriodSemantics(StrEnum):
    AS_OF = "as_of"
    INTERVAL = "interval"
    OPENING = "opening_instant"
    CLOSING = "closing_instant"

    @property
    def kind(self) -> PeriodKind:
        return PeriodKind.INTERVAL if self is PeriodSemantics.INTERVAL else PeriodKind.INSTANT


class LineKind(StrEnum):
    ACCOUNT = "account"
    SUBTOTAL = "subtotal"
    TOTAL = "total"


@dataclass(frozen=True)
class CanonicalAccount:
    """A source-reported line identity. Aliases are evidence candidates."""

    code: str
    name: str
    statement_type: StatementType
    category: str
    definition: str
    metric_kind: MetricKind
    period_semantics: PeriodSemantics
    line_kind: LineKind
    aliases: tuple[str, ...]


def _bs(code, name, category, definition, *aliases, line=LineKind.ACCOUNT):
    return CanonicalAccount(code, name, "balance_sheet", category, definition,
                            MetricKind.MONETARY, PeriodSemantics.AS_OF, line, aliases or (name,))


def _pl(code, name, category, definition, *aliases, line=LineKind.ACCOUNT,
        metric=MetricKind.MONETARY):
    return CanonicalAccount(code, name, "profit_and_loss", category, definition,
                            metric, PeriodSemantics.INTERVAL, line, aliases or (name,))


def _cf(code, name, category, definition, *aliases, line=LineKind.ACCOUNT,
        period=PeriodSemantics.INTERVAL):
    return CanonicalAccount(code, name, "cash_flow", category, definition,
                            MetricKind.MONETARY, period, line, aliases or (name,))


_BALANCE = (
    _bs("property_plant_equipment", "Property, plant and equipment", "assets.noncurrent",
        "Carrying amount of tangible assets held for use."),
    _bs("capital_work_in_progress", "Capital work-in-progress", "assets.noncurrent",
        "Carrying amount of incomplete tangible capital projects."),
    _bs("investment_property", "Investment property", "assets.noncurrent",
        "Property held for rentals or capital appreciation."),
    _bs("intangible_assets", "Intangible assets", "assets.noncurrent",
        "Carrying amount of recognized intangible assets."),
    _bs("right_of_use_assets", "Right-of-use assets", "assets.noncurrent",
        "Carrying amount of recognized rights to use leased assets."),
    _bs("noncurrent_investments", "Non-current investments", "assets.noncurrent.financial",
        "Investments classified as non-current.", "Investments", "Non-current investments"),
    _bs("noncurrent_other_financial_assets", "Other non-current financial assets", "assets.noncurrent.financial",
        "Residual financial assets classified as non-current.", "Other financial assets"),
    _bs("other_noncurrent_assets", "Other non-current assets", "assets.noncurrent",
        "Other assets presented in the non-current section."),
    _bs("total_noncurrent_assets", "Total non-current assets", "assets.noncurrent",
        "Publisher-reported aggregate of non-current assets.", line=LineKind.SUBTOTAL),
    _bs("inventory", "Inventories", "assets.current",
        "Carrying amount of inventories.", "Inventories", "Inventory"),
    _bs("trade_receivables", "Trade receivables", "assets.current.financial",
        "Operating-customer receivables classified as current."),
    _bs("cash_and_cash_equivalents", "Cash and cash equivalents", "assets.current.financial",
        "Cash and qualifying cash equivalents at the balance sheet date."),
    _bs("other_bank_balances", "Other bank balances", "assets.current.financial",
        "Bank balances presented separately from cash and cash equivalents.",
        "Other bank balances", "Bank balances other than (ii) above"),
    _bs("current_loans_receivable", "Current loans receivable", "assets.current.financial",
        "Loans presented as assets in the current section.", "Loans", "Current loans receivable"),
    _bs("current_other_financial_assets", "Other current financial assets", "assets.current.financial",
        "Residual financial assets classified as current.", "Other financial assets"),
    _bs("current_tax_assets", "Current tax assets (net)", "assets.current",
        "Net current tax assets separately presented."),
    _bs("other_current_assets", "Other current assets", "assets.current",
        "Other assets presented in the current section."),
    _bs("total_current_assets", "Total current assets", "assets.current",
        "Publisher-reported aggregate of current assets.", line=LineKind.SUBTOTAL),
    _bs("total_assets", "Total assets", "assets", "Publisher-reported assets total.", line=LineKind.TOTAL),
    _bs("equity_share_capital", "Equity share capital", "equity",
        "Reported monetary share capital, separate from number of shares."),
    _bs("other_equity", "Other equity", "equity", "Equity presented separately from share capital."),
    _bs("total_equity", "Total equity", "equity", "Publisher-reported equity subtotal.",
        "Total equity", "Total shareholders' equity", line=LineKind.SUBTOTAL),
    _bs("noncurrent_borrowings", "Non-current borrowings", "liabilities.noncurrent.financial",
        "Borrowings classified in non-current liabilities.", "Borrowings", "Non-current borrowings"),
    _bs("noncurrent_provisions", "Non-current provisions", "liabilities.noncurrent",
        "Provisions classified in non-current liabilities.", "Provisions", "Non-current provisions"),
    _bs("deferred_tax_liabilities", "Deferred tax liabilities (net)", "liabilities.noncurrent",
        "Net deferred tax liability disclosed on the balance sheet."),
    _bs("other_noncurrent_liabilities", "Other non-current liabilities", "liabilities.noncurrent",
        "Other obligations presented in the non-current section."),
    _bs("total_noncurrent_liabilities", "Total non-current liabilities", "liabilities.noncurrent",
        "Publisher-reported non-current liability subtotal.", line=LineKind.SUBTOTAL),
    _bs("current_borrowings", "Current borrowings", "liabilities.current.financial",
        "Borrowings classified in current liabilities.", "Borrowings", "Current borrowings"),
    _bs("trade_payables", "Trade payables", "liabilities.current.financial",
        "Reported supplier payable subtotal when a value is printed.", line=LineKind.SUBTOTAL),
    _bs("trade_payables_small_enterprises", "Trade payables to micro and small enterprises",
        "liabilities.current.financial.trade_payables",
        "Supplier balance classified as due to micro or small enterprises.",
        "Dues to micro enterprises and small enterprises"),
    _bs("trade_payables_other_creditors", "Trade payables to other creditors",
        "liabilities.current.financial.trade_payables",
        "Supplier balance outside the stated micro and small enterprise class.",
        "Dues to creditors other than micro enterprises and small enterprises"),
    _bs("current_other_financial_liabilities", "Other current financial liabilities", "liabilities.current.financial",
        "Residual financial liabilities classified as current.", "Other financial liabilities"),
    _bs("current_lease_liabilities", "Current lease liabilities", "liabilities.current.financial",
        "Lease liabilities classified as current.", "Lease liabilities", "Current lease liabilities"),
    _bs("other_current_liabilities", "Other current liabilities", "liabilities.current",
        "Other obligations presented in the current section."),
    _bs("current_provisions", "Current provisions", "liabilities.current",
        "Provisions classified in current liabilities.", "Provisions", "Current provisions"),
    _bs("total_current_liabilities", "Total current liabilities", "liabilities.current",
        "Publisher-reported current liability subtotal.", line=LineKind.SUBTOTAL),
    _bs("total_liabilities", "Total liabilities", "liabilities",
        "Publisher-reported aggregate liabilities, excluding equity.", line=LineKind.SUBTOTAL),
    _bs("total_equity_and_liabilities", "Total equity and liabilities", "equity_and_liabilities",
        "Publisher-reported equity and liability total.", line=LineKind.TOTAL),
)

_PROFIT = (
    _pl("revenue", "Revenue from operations", "income", "Revenue from the entity's operating activities."),
    _pl("other_income", "Other income", "income", "Income presented separately from operating revenue."),
    _pl("total_income", "Total income", "income", "Publisher-reported income subtotal.", line=LineKind.SUBTOTAL),
    _pl("material_costs", "Cost of materials consumed", "expenses", "Materials consumption expense."),
    _pl("inventory_changes", "Changes in inventories", "expenses",
        "Expense or credit for the inventory classes named in the income statement.",
        "Changes in inventories of finished goods and work-in-progress"),
    _pl("employee_benefits", "Employee benefits expense", "expenses", "Reported employee compensation and benefit costs."),
    _pl("finance_costs", "Finance costs", "expenses", "Finance cost expense recognized in profit or loss."),
    _pl("depreciation_amortization", "Depreciation and amortization expenses", "expenses",
        "Depreciation and amortization expense recognized in profit or loss.",
        "Depreciation and amortization expenses", "Depreciation and amortisation expenses"),
    _pl("other_expenses", "Other expenses", "expenses",
        "Residual expense line as presented. Its composition depends on the report."),
    _pl("total_expenses", "Total expenses", "expenses", "Publisher-reported expense subtotal.", line=LineKind.SUBTOTAL),
    _pl("profit_before_tax", "Profit before tax", "profit", "Reported profit before income taxes.",
        "Profit before tax", "Profit before tax (II - III)", line=LineKind.SUBTOTAL),
    _pl("current_tax", "Current tax", "tax", "Current-period current income tax expense or credit."),
    _pl("prior_year_tax", "Earlier year's taxes", "tax", "Current tax adjustments relating to earlier years.",
        "Earlier year's taxes", "Earlier year’s taxes"),
    _pl("deferred_tax_expense", "Deferred tax", "tax", "Deferred income tax expense or credit in profit or loss."),
    _pl("net_income", "Profit for the year", "profit", "Reported profit after tax, before other comprehensive income.",
        "Profit for the year", "Profit for the year (IV-V)", line=LineKind.TOTAL),
    _pl("oci_benefit_remeasurement", "Remeasurement of defined benefit plans", "oci",
        "Defined-benefit remeasurement presented in other comprehensive income."),
    _pl("oci_equity_fair_value", "Fair value changes in equity instruments", "oci",
        "Fair value movements on equity instruments presented in other comprehensive income."),
    _pl("oci_tax", "Income tax on other comprehensive income", "oci",
        "Income tax presented on the specified other comprehensive income components.",
        "Income tax relating to items (a) & (b) above"),
    _pl("other_comprehensive_income", "Other comprehensive income (net of tax)", "oci",
        "Publisher-reported other comprehensive income after tax.", line=LineKind.SUBTOTAL),
    _pl("total_comprehensive_income", "Total comprehensive income", "oci",
        "Publisher-reported total of profit or loss and other comprehensive income.",
        "Total comprehensive income", "Total comprehensive income for the year (VI+VII)", line=LineKind.TOTAL),
    _pl("basic_eps", "Basic earnings per share", "eps", "Reported earnings per ordinary share on a basic basis.",
        "Basic earnings per share", "Basic (in ₹)", metric=MetricKind.PER_SHARE),
    _pl("diluted_eps", "Diluted earnings per share", "eps", "Reported earnings per ordinary share reflecting dilution.",
        "Diluted earnings per share", "Diluted (in ₹)", metric=MetricKind.PER_SHARE),
)

_CASH = (
    _cf("cf_profit_before_tax", "Profit before tax", "operating.start",
        "Reported profit used as the indirect-method starting point.", line=LineKind.SUBTOTAL),
    _cf("cf_depreciation_amortization", "Depreciation and amortization adjustment", "operating.adjustments",
        "Indirect-method adjustment for depreciation and amortization.",
        "Depreciation and amortisation expenses", "Depreciation and amortization expenses"),
    _cf("cf_asset_disposal_gain_loss", "Asset disposal gain or loss adjustment", "operating.adjustments",
        "Indirect-method adjustment for net gain or loss on disposal of plant and equipment.",
        "(Profit)/Loss on disposal of property, plant and equipment (net)"),
    _cf("cf_share_based_payments", "Share based payments to employees", "operating.adjustments",
        "Indirect-method adjustment for employee share-based payments."),
    _cf("cf_doubtful_debts_provision", "Provision for bad and doubtful debts", "operating.adjustments",
        "Adjustment for the provision for bad and doubtful debts."),
    _cf("cf_bad_debts_written_off", "Bad debts written off", "operating.adjustments",
        "Adjustment for bad debt write-offs."),
    _cf("cf_foreign_exchange_adjustment", "Foreign exchange fluctuation adjustment", "operating.adjustments",
        "Foreign exchange adjustment shown in the operating reconciliation.",
        "Foreign exchange fluctuation gain", "Foreign exchange fluctuation gain (net)"),
    _cf("cf_government_grant_amortisation", "Amortisation of government grants", "operating.adjustments",
        "Indirect-method adjustment for grant amortisation."),
    _cf("cf_finance_cost_adjustment", "Finance cost adjustment", "operating.adjustments",
        "Finance costs adjusted in the operating reconciliation.", "Finance costs"),
    _cf("cf_dividend_income_adjustment", "Dividend income adjustment", "operating.adjustments",
        "Removal or adjustment of recognized dividend income under the indirect method.", "Dividend income"),
    _cf("cf_trade_receivables_movement", "Trade receivables movement", "operating.working_capital",
        "Operating cash reconciliation movement in trade receivables.", "(Increase)/Decrease in trade receivables"),
    _cf("cf_other_financial_assets_movement", "Other financial assets movement", "operating.working_capital",
        "Operating movement in financial assets other than trade receivables.",
        "(Increase)/Decrease in financial assets other than trade receivables"),
    _cf("cf_other_assets_movement", "Other assets movement", "operating.working_capital",
        "Operating reconciliation movement in other assets.", "(Increase)/Decrease in other assets"),
    _cf("cf_inventory_movement", "Inventory movement", "operating.working_capital",
        "Inventory movement in the operating cash reconciliation.", "(Increase)/Decrease in inventories"),
    _cf("cf_trade_payables_movement", "Trade payables movement", "operating.working_capital",
        "Trade payables movement in the operating cash reconciliation.", "Increase/(Decrease) in trade payables"),
    _cf("cf_other_financial_liabilities_movement", "Other financial liabilities movement", "operating.working_capital",
        "Operating movement in financial liabilities other than separately presented lines.",
        "Increase/(Decrease) in other financial liabilities"),
    _cf("cf_provisions_movement", "Provisions movement", "operating.working_capital",
        "Provisions movement in the operating cash reconciliation.", "Increase/(Decrease) in provisions"),
    _cf("cf_other_liabilities_movement", "Other liabilities movement", "operating.working_capital",
        "Other liabilities movement in the operating cash reconciliation.", "Increase/(Decrease) in other liabilities"),
    _cf("cf_cash_generated_from_operations", "Cash generated from operations", "operating",
        "Publisher subtotal before separately shown operating tax payments.", line=LineKind.SUBTOTAL),
    _cf("cf_income_taxes_paid", "Income taxes paid", "operating", "Income tax cash payment as classified by the publisher."),
    _cf("cf_operating_cash", "Net operating cash flow", "operating",
        "Publisher-reported net cash flow from operating activities.",
        "Net cash inflow/(outflow) from operating activities", "Net cash from operating activities", line=LineKind.SUBTOTAL),
    _cf("cf_capital_expenditure", "Capital expenditure", "investing",
        "Publisher-reported cash expenditure on capital asset purchases, with stated asset scope.",
        "Capital expenditure", "Purchase of property, plant and equipment"),
    _cf("cf_long_lived_asset_movement", "Combined long-lived asset movement", "investing",
        "Investing line combining plant, intangible and right-of-use assets as presented.",
        "(Increase)/decrease in property, plant & equipment, intangible assets & right of use assets"),
    _cf("cf_assets_under_development_movement", "Assets under development movement", "investing",
        "Investing line combining capital work-in-progress and intangibles under development.",
        "(Increase)/Decrease in capital work-in-progress and intangible assets under development"),
    _cf("cf_capital_advances_movement", "Capital advances movement", "investing",
        "Reported change in advances for capital spending.", "(Increase)/Decrease in capital advances"),
    _cf("cf_capital_creditors_movement", "Capital creditors movement", "investing",
        "Change in creditor amounts for capital expenditure.", "Increase/(Decrease) in capital creditors"),
    _cf("cf_dividends_received", "Dividend income received", "investing",
        "Dividend cash receipts classified as investing."),
    _cf("cf_capital_advances_received", "Capital advance received", "investing",
        "Cash advance receipt separately presented as investing."),
    _cf("cf_asset_sale_proceeds", "Proceeds from sale of property, plant & equipment", "investing",
        "Cash received on disposal of plant and equipment."),
    _cf("cf_investing_cash", "Net investing cash flow", "investing",
        "Publisher-reported net cash flow from investing activities.",
        "Net cash inflow/(outflow) from investing activities", "Net cash from investing activities", line=LineKind.SUBTOTAL),
    _cf("cf_noncurrent_borrowing_proceeds", "Proceeds from non-current borrowings", "financing",
        "Cash receipts from non-current borrowings."),
    _cf("cf_noncurrent_borrowing_repayments", "Repayment of non-current borrowings", "financing",
        "Principal cash repayments of non-current borrowings.",
        "Repayment of non-current borrowings", "Repayment of non current borrowings"),
    _cf("cf_current_borrowing_proceeds", "Proceeds from current borrowings", "financing",
        "Cash receipts from current borrowings as presented without an explicit net qualifier."),
    _cf("cf_current_borrowings_net", "Proceeds from current borrowings (net)", "financing",
        "Current borrowing cash movement explicitly reported net of offsetting movements."),
    _cf("cf_dividends_paid", "Dividend paid", "financing", "Dividend cash payments classified as financing.",
        "Dividend paid", "Dividends paid"),
    _cf("cf_securities_premium_movement", "Increase in securities premium", "financing",
        "Financing line for increase in securities premium as presented."),
    _cf("cf_share_warrant_receipts_movement", "Decrease in money received against share warrants", "financing",
        "Reported financing movement in amounts received against share warrants."),
    _cf("cf_share_issue_proceeds", "Proceeds from issue of shares", "financing",
        "Reported financing cash proceeds from share issues."),
    _cf("cf_lease_principal_paid", "Payment for principal component of lease liabilities", "financing",
        "Cash paid on the principal component of leases."),
    _cf("cf_lease_interest_paid", "Interest on lease liabilities", "financing",
        "Lease interest cash flow presented separately."),
    _cf("cf_interest_paid", "Interest paid", "financing",
        "Interest cash payments presented under financing."),
    _cf("cf_financing_cash", "Net financing cash flow", "financing",
        "Publisher-reported net cash flow from financing activities.",
        "Net cash inflow/(outflow) from financing activities", "Net cash from financing activities", line=LineKind.SUBTOTAL),
    _cf("cf_net_cash_change", "Net increase/(decrease) in cash and cash equivalents", "cash_rollforward",
        "Publisher-reported net movement in cash during the interval.", line=LineKind.TOTAL),
    _cf("cf_opening_cash", "Cash and cash equivalents at the beginning of the year", "cash_rollforward",
        "Cash and equivalents at the opening instant.", period=PeriodSemantics.OPENING),
    _cf("cf_closing_cash", "Cash and cash equivalents at the end of the year", "cash_rollforward",
        "Closing instant balance in the primary cash flow roll-forward.",
        period=PeriodSemantics.CLOSING, line=LineKind.TOTAL),
    _cf("cf_cash_breakdown_closing", "Cash and cash equivalents at the end of the year", "cash_components",
        "Closing cash total repeated in the supporting cash component block.",
        period=PeriodSemantics.CLOSING, line=LineKind.TOTAL),
    _cf("cf_bank_balance_component", "Balances with banks", "cash_components",
        "Bank balances counted within the disclosed cash breakdown.", period=PeriodSemantics.CLOSING),
    _cf("cf_current_account_component", "Balances in current accounts", "cash_components",
        "Current account balances counted within the disclosed cash breakdown.", period=PeriodSemantics.CLOSING),
    _cf("cf_cash_credit_component", "Debit balance in cash credit accounts", "cash_components",
        "Debit balances on cash credit accounts in the cash components disclosure.", period=PeriodSemantics.CLOSING),
    _cf("cf_cash_on_hand_component", "Cash on hand", "cash_components",
        "Physical cash in the supporting cash components table.", period=PeriodSemantics.CLOSING),
    _cf("cf_debt_reconciliation_opening", "Opening balance of borrowings", "borrowings_reconciliation",
        "Opening balance in the borrowing reconciliation as reported.", period=PeriodSemantics.OPENING),
    _cf("cf_debt_reconciliation_closing", "Closing balance of borrowings", "borrowings_reconciliation",
        "Closing balance in the borrowing reconciliation as reported.",
        period=PeriodSemantics.CLOSING, line=LineKind.TOTAL),
    _cf("cf_debt_reconciliation_proceeds", "Borrowing reconciliation proceeds", "borrowings_reconciliation",
        "Non-current borrowing proceeds repeated in the reconciliation.", "Add:- Proceeds from non-current borrowings"),
    _cf("cf_debt_reconciliation_repayments", "Borrowing reconciliation repayments", "borrowings_reconciliation",
        "Non-current repayments repeated in the reconciliation; displayed sign is preserved.",
        "Less:- Repayment of non-current borrowings"),
    _cf("cf_debt_reconciliation_current_proceeds", "Current borrowing reconciliation proceeds", "borrowings_reconciliation",
        "Current borrowing proceeds repeated in the reconciliation.", "Proceeds from current borrowings"),
    _cf("cf_debt_reconciliation_current_net", "Net current borrowing reconciliation proceeds", "borrowings_reconciliation",
        "Explicit net current borrowing movement repeated in the reconciliation.", "Proceeds from current borrowings (net)"),
    _cf("cf_debt_fair_value_adjustment", "Borrowing fair value adjustment", "borrowings_reconciliation",
        "Fair value movement in the borrowing roll-forward; may be noncash.",
        "Fair value adjustment", "Fair value adjustments"),
)

CANONICAL_ACCOUNTS = _BALANCE + _PROFIT + _CASH
ACCOUNTS_BY_CODE = MappingProxyType({account.code: account for account in CANONICAL_ACCOUNTS})
