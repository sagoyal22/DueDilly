"""Metric metadata and formula policies. Formula strings are descriptive and never evaluated."""

from types import MappingProxyType

from src.financial.analysis.contracts import (
    DenominatorRule as Denominator, MetricDefinition, MetricUnit as Unit, OperandRequirement,
    OperandWindow as Window, PeriodRequirement as Period, SignPolicy as Sign, TaxonomySupport as Support,
)
from src.financial.taxonomy import ACCOUNTS_BY_CODE, MetricKind, PeriodKind


def _account(code, name=None, *, window=Window.CURRENT, sign=Sign.SIGNED):
    account = ACCOUNTS_BY_CODE[code]
    return OperandRequirement(name or code, account.metric_kind, account.period_semantics.kind, window, sign,
                              account_code=code)


def _evidence(name, requirement, *, kind=PeriodKind.INTERVAL, window=Window.CURRENT, sign=Sign.SIGNED,
              metric_kind=MetricKind.MONETARY):
    return OperandRequirement(name, metric_kind, kind, window, sign, evidence=requirement)


def _dependency(metric_id, kind=None):
    return OperandRequirement(metric_id, kind, PeriodKind.INTERVAL, metric_id=metric_id)


def _balances(code, *, sign=Sign.NONNEGATIVE_BALANCE):
    return tuple(_account(code, f"{side.value}_{code}", window=side, sign=sign)
                 for side in (Window.OPENING, Window.CLOSING))


def _metric(id_, name, category, interpretation, formula, operands, period, unit, limitation,
            *, support=Support.DIRECT, denominator=Denominator.POSITIVE):
    return MetricDefinition(id_, name, category, interpretation, formula, operands, period, unit,
                            denominator, support, limitation)


_PROFIT = "profitability"
_GROWTH = "growth"
_LIQUIDITY = "liquidity_leverage"
_CASH = "cash_flow_quality"
_EFFICIENCY = "efficiency"

_REVENUE = _account("revenue")
_NET_INCOME = _account("net_income")
_CURRENT_ASSETS = _account("total_current_assets", sign=Sign.NONNEGATIVE_BALANCE)
_CURRENT_LIABILITIES = _account("total_current_liabilities", sign=Sign.NONNEGATIVE_BALANCE)
_CASH_EQUIVALENTS = _account("cash_and_cash_equivalents", sign=Sign.NONNEGATIVE_BALANCE)
_RECEIVABLES = _account("trade_receivables", sign=Sign.NONNEGATIVE_BALANCE)
_EQUITY = _account("total_equity")
_OCF = _account("cf_operating_cash")
_CAPEX = _account("cf_capital_expenditure", sign=Sign.CASH_OUTFLOW_MAGNITUDE)
_COGS = _evidence("cost_of_goods_sold", "Publisher-supported cost of sales with matching revenue scope.",
                  sign=Sign.EXPENSE_MAGNITUDE)
_OPERATING_PROFIT = _evidence("operating_profit", "Publisher-supported operating profit before interest and tax.")
_DEBT = _evidence("gross_debt", "Complete nonoverlapping interest-bearing debt, including current and non-current leases.",
                  kind=PeriodKind.INSTANT, sign=Sign.NONNEGATIVE_BALANCE)
_CAPEX_LIMIT = "Requires identifiable gross cash purchases. Combined asset movements and sale proceeds do not qualify."


def _growth(id_, name, code, limitation):
    return _metric(
        id_, name, _GROWTH, "Change relative to the preceding comparable period.",
        "100 × (current - prior) / prior", (_account(code, "current"), _account(code, "prior", window=Window.PRIOR)),
        Period.MATCHED_PRIOR_INTERVAL, Unit.PERCENT, limitation,
    )


_DEFINITIONS = (
    _metric("gross_profit_margin", "Gross profit margin", _PROFIT, "Share of operating revenue left after cost of sales.",
            "100 × (revenue - cost_of_goods_sold) / revenue", (_REVENUE, _COGS), Period.SAME_INTERVAL, Unit.PERCENT,
            "The taxonomy lacks gross profit and cost of sales. Materials consumed cannot stand in for cost of sales.",
            support=Support.UNSUPPORTED),
    _metric("operating_profit_margin", "Operating profit margin", _PROFIT, "Operating profit per unit of revenue.",
            "100 × operating_profit / revenue", (_OPERATING_PROFIT, _REVENUE), Period.SAME_INTERVAL, Unit.PERCENT,
            "Operating profit is absent from the taxonomy. Profit before tax and finance cost cannot isolate it.",
            support=Support.UNSUPPORTED),
    _metric("net_profit_margin", "Net profit margin", _PROFIT, "Reported profit after tax per unit of operating revenue.",
            "100 × net_income / revenue", (_NET_INCOME, _REVENUE), Period.SAME_INTERVAL, Unit.PERCENT,
            "Uses reported period profit before OCI. The measure does not isolate owners' attributable profit."),
    _metric("ebitda_margin", "EBITDA margin", _PROFIT, "Operating earnings before depreciation and amortization per revenue.",
            "100 × (operating_profit + depreciation_amortization) / revenue",
            (_OPERATING_PROFIT, _account("depreciation_amortization", sign=Sign.EXPENSE_MAGNITUDE), _REVENUE),
            Period.SAME_INTERVAL, Unit.PERCENT,
            "Requires independently evidenced operating profit and proof that D&A was included once in that profit.",
            support=Support.UNSUPPORTED),
    _metric("return_on_assets", "Return on assets", _PROFIT, "Period profit relative to average total assets.",
            "100 × net_income / ((opening_total_assets + closing_total_assets) / 2)",
            (_NET_INCOME, *_balances("total_assets")), Period.AVERAGE_BALANCES, Unit.PERCENT,
            "Uses profit after tax and both observed endpoint balances. Partial windows remain period returns."),
    _metric("return_on_equity", "Return on equity", _PROFIT, "Period profit relative to average total equity.",
            "100 × net_income / ((opening_total_equity + closing_total_equity) / 2)",
            (_NET_INCOME, *_balances("total_equity", sign=Sign.SIGNED)), Period.AVERAGE_BALANCES, Unit.PERCENT,
            "Total profit and equity must use the same owner perimeter. Reject nonpositive average equity."),
    _metric("return_on_invested_capital", "Return on invested capital", _PROFIT,
            "After-tax operating profit relative to average invested operating capital.",
            "100 × operating_profit × (1 - operating_tax_rate) / ((opening_invested_capital + closing_invested_capital) / 2)",
            (_OPERATING_PROFIT, _evidence("operating_tax_rate", "Evidenced operating tax fraction from 0 to 1.",
                                         metric_kind=MetricKind.RATIO),
             _evidence("opening_invested_capital", "Opening operating assets less non-interest-bearing operating liabilities.",
                       kind=PeriodKind.INSTANT, window=Window.OPENING),
             _evidence("closing_invested_capital", "Closing operating assets less non-interest-bearing operating liabilities.",
                       kind=PeriodKind.INSTANT, window=Window.CLOSING)),
            Period.AVERAGE_BALANCES, Unit.PERCENT,
            "Operating profit, operating tax and invested capital are not established by the existing taxonomy.",
            support=Support.UNSUPPORTED),
    _growth("revenue_growth", "Revenue growth", "revenue", "Use revenue from operations in matched reporting windows."),
    _metric("operating_profit_growth", "Operating profit growth", _GROWTH,
            "Change in operating profit over the preceding comparable interval.",
            "100 × (operating_profit - prior_operating_profit) / prior_operating_profit",
            (_OPERATING_PROFIT, _evidence("prior_operating_profit", "Publisher-supported prior operating profit.",
                                         window=Window.PRIOR)),
            Period.MATCHED_PRIOR_INTERVAL, Unit.PERCENT, "Operating profit is not a canonical account.",
            support=Support.UNSUPPORTED),
    _growth("net_income_growth", "Net income growth", "net_income",
            "Match profit perimeter and exclude a nonpositive prior base."),
    _growth("eps_growth", "EPS growth", "basic_eps", "Basic EPS only. Match currency, share basis and any split adjustments."),
    _metric("cagr", "Revenue compound annual growth rate", _GROWTH, "Annualized endpoint growth of operating revenue.",
            "100 × ((current / prior) raised to (1 / fiscal_year_steps) - 1)",
            (_account("revenue", "current"), _account("revenue", "prior", window=Window.PRIOR),
             _evidence("fiscal_year_steps", "Verified positive integer count of elapsed fiscal years between annual endpoints.",
                       metric_kind=MetricKind.RATIO)),
            Period.ANNUAL_ENDPOINTS, Unit.PERCENT,
            "Revenue only in v1. Both annual endpoint revenues must be positive. Do not infer fiscal years from day counts.",
            support=Support.ADDITIONAL_EVIDENCE),
    _metric("current_ratio", "Current ratio", _LIQUIDITY, "Current assets available per unit of current liabilities.",
            "total_current_assets / total_current_liabilities", (_CURRENT_ASSETS, _CURRENT_LIABILITIES),
            Period.SAME_INSTANT, Unit.TIMES, "Uses reported totals at the same balance-sheet date."),
    _metric("quick_ratio", "Quick ratio", _LIQUIDITY, "Qualifying liquid assets per unit of current liabilities.",
            "(cash_and_cash_equivalents + trade_receivables + liquid_short_term_investments) / total_current_liabilities",
            (_CASH_EQUIVALENTS, _RECEIVABLES,
             _evidence("liquid_short_term_investments", "Unrestricted readily marketable short-term investments outside cash.",
                       kind=PeriodKind.INSTANT, sign=Sign.NONNEGATIVE_BALANCE),
             _CURRENT_LIABILITIES),
            Period.SAME_INSTANT, Unit.TIMES,
            "Requires availability and classification evidence for cash and collectible current receivables. No current-assets-minus-inventory proxy.",
            support=Support.ADDITIONAL_EVIDENCE),
    _metric("cash_ratio", "Cash ratio", _LIQUIDITY, "Reported cash and cash equivalents per unit of current liabilities.",
            "cash_and_cash_equivalents / total_current_liabilities", (_CASH_EQUIVALENTS, _CURRENT_LIABILITIES),
            Period.SAME_INSTANT, Unit.TIMES,
            "Uses the reported cash definition and excludes separately reported marketable securities and other bank balances."),
    _metric("debt_to_equity", "Debt-to-equity", _LIQUIDITY, "Gross interest-bearing debt relative to total equity.",
            "gross_debt / total_equity", (_DEBT, _EQUITY), Period.SAME_INSTANT, Unit.TIMES,
            "Current/non-current borrowings alone do not establish complete lease and other debt coverage.",
            support=Support.ADDITIONAL_EVIDENCE),
    _metric("net_debt", "Net debt", _LIQUIDITY, "Gross interest-bearing debt less eligible unrestricted cash.",
            "gross_debt - unrestricted_cash",
            (_DEBT, _evidence("unrestricted_cash", "Unrestricted portion of reported cash and cash equivalents.",
                              kind=PeriodKind.INSTANT, sign=Sign.NONNEGATIVE_BALANCE)),
            Period.SAME_INSTANT, Unit.CURRENCY, "Preserve a negative net debt result. Do not infer unrestricted cash.",
            support=Support.ADDITIONAL_EVIDENCE, denominator=Denominator.NONE),
    _metric("debt_to_ebitda", "Debt-to-EBITDA", _LIQUIDITY, "Gross debt relative to annual operating EBITDA.",
            "gross_debt / (operating_profit + depreciation_amortization)",
            (_DEBT, _OPERATING_PROFIT, _account("depreciation_amortization", sign=Sign.EXPENSE_MAGNITUDE)),
            Period.ANNUAL_ENDING_AT_INSTANT, Unit.TIMES,
            "Cannot annualize interim EBITDA or assume complete debt and operating earnings from available subtotals.",
            support=Support.UNSUPPORTED),
    _metric("interest_coverage", "Interest coverage", _LIQUIDITY, "Operating profit relative to gross interest expense.",
            "operating_profit / interest_expense",
            (_OPERATING_PROFIT, _evidence("interest_expense", "Gross interest expense with evidenced scope.",
                                         sign=Sign.EXPENSE_MAGNITUDE)),
            Period.SAME_INTERVAL, Unit.TIMES, "Finance costs can include non-interest items. Operating profit is unavailable in the taxonomy.",
            support=Support.UNSUPPORTED),
    _metric("free_cash_flow", "Free cash flow", _CASH, "Net operating cash flow remaining after gross cash capital spending.",
            "cf_operating_cash - cf_capital_expenditure", (_OCF, _CAPEX), Period.SAME_INTERVAL, Unit.CURRENCY,
            _CAPEX_LIMIT, denominator=Denominator.NONE),
    _metric("operating_cash_flow_margin", "Operating cash flow margin", _CASH, "Operating cash generated per unit of revenue.",
            "100 × cf_operating_cash / revenue", (_OCF, _REVENUE), Period.SAME_INTERVAL, Unit.PERCENT,
            "Uses net operating cash, not cash generated before operating tax cash payments."),
    _metric("operating_cash_flow_to_net_income", "Operating cash flow to net income", _CASH,
            "Operating cash relative to positive reported profit after tax.", "cf_operating_cash / net_income",
            (_OCF, _NET_INCOME), Period.SAME_INTERVAL, Unit.TIMES, "A loss or zero earnings makes this ratio undefined."),
    _metric("capital_expenditure_intensity", "Capital expenditure intensity", _CASH,
            "Gross cash capital purchases relative to revenue.", "100 × cf_capital_expenditure / revenue",
            (_CAPEX, _REVENUE), Period.SAME_INTERVAL, Unit.PERCENT, _CAPEX_LIMIT),
    _metric("free_cash_flow_conversion", "Free cash flow conversion", _CASH, "Free cash flow per unit of positive net income.",
            "100 × free_cash_flow / net_income", (_dependency("free_cash_flow", MetricKind.MONETARY), _NET_INCOME),
            Period.SAME_INTERVAL, Unit.PERCENT, "Uses net income rather than EBITDA as the conversion base.",
            support=Support.DERIVED),
    _metric("net_working_capital", "Net working capital", _EFFICIENCY, "Current assets less current liabilities.",
            "total_current_assets - total_current_liabilities", (_CURRENT_ASSETS, _CURRENT_LIABILITIES),
            Period.SAME_INSTANT, Unit.CURRENCY, "Includes all reported current items and is not operating-only working capital.",
            denominator=Denominator.NONE),
    _metric("asset_turnover", "Asset turnover", _EFFICIENCY, "Operating revenue relative to average total assets.",
            "revenue / ((opening_total_assets + closing_total_assets) / 2)", (_REVENUE, *_balances("total_assets")),
            Period.AVERAGE_BALANCES, Unit.TIMES, "Uses both endpoint balances and the actual reporting interval."),
    _metric("inventory_turnover", "Inventory turnover", _EFFICIENCY, "Cost of sales relative to average inventory.",
            "cost_of_goods_sold / ((opening_inventory + closing_inventory) / 2)", (_COGS, *_balances("inventory")),
            Period.AVERAGE_BALANCES, Unit.TIMES, "Materials consumed is not cost of sales.", support=Support.UNSUPPORTED),
    _metric("days_inventory_outstanding", "Days inventory outstanding", _EFFICIENCY,
            "Days of cost of sales held in average inventory.", "period_days / inventory_turnover",
            (_dependency("inventory_turnover", MetricKind.RATIO),), Period.SAME_INTERVAL, Unit.DAYS,
            "Inherits the cost of sales requirement and uses actual inclusive days.", support=Support.DERIVED),
    _metric("days_sales_outstanding", "Days sales outstanding", _EFFICIENCY, "Days of credit sales in average trade receivables.",
            "period_days × ((opening_trade_receivables + closing_trade_receivables) / 2) / net_credit_sales",
            (*_balances("trade_receivables"), _evidence("net_credit_sales", "Evidenced net credit sales for the interval.")),
            Period.AVERAGE_BALANCES, Unit.DAYS, "Total revenue is not accepted as a credit-sales proxy.",
            support=Support.ADDITIONAL_EVIDENCE),
    _metric("days_payable_outstanding", "Days payable outstanding", _EFFICIENCY,
            "Days of credit purchases financed by average trade payables.",
            "period_days × ((opening_trade_payables + closing_trade_payables) / 2) / net_credit_purchases",
            (*_balances("trade_payables"), _evidence("net_credit_purchases", "Evidenced net credit purchases for the interval.")),
            Period.AVERAGE_BALANCES, Unit.DAYS, "Neither cost of sales nor materials consumed substitutes for credit purchases.",
            support=Support.ADDITIONAL_EVIDENCE),
    _metric("cash_conversion_cycle", "Cash conversion cycle", _EFFICIENCY,
            "Inventory and collection days less supplier financing days.",
            "days_inventory_outstanding + days_sales_outstanding - days_payable_outstanding",
            tuple(_dependency(metric_id) for metric_id in (
                "days_inventory_outstanding", "days_sales_outstanding", "days_payable_outstanding",
            )),
            Period.SAME_INTERVAL, Unit.DAYS, "All three component results must refer to the same interval and scope.",
            support=Support.DERIVED, denominator=Denominator.NONE),
)

METRIC_REGISTRY = MappingProxyType({definition.id: definition for definition in _DEFINITIONS})
