"""Conservative recognition of supported accounting layouts from existing page text."""

import re
from collections import defaultdict
from collections.abc import Mapping

from src.financial.validation.comparative_analysis import ComparativeInput
from src.financial.validation.models import ValidationEvidence, ValidationTarget
from src.financial.validation.reconciliation import ReviewedLayout, statement_context


NUMBER_LINE = re.compile(r"\s*(?:[-–—]|\(?[+−-]?[0-9][0-9,.]*\)?)\s*")


def collect_source_layouts(
    items: tuple[ComparativeInput, ...], pages: Mapping[int, str], *,
    evidence_method: str = "recognized_source_layout",
) -> tuple[ReviewedLayout, ...]:
    """Recognize supported consecutive source rows without opening a PDF."""
    contexts = defaultdict(list)
    for item in items:
        contexts[statement_context(item)].append(item.observation)
    profiles = (
        ("pl.expenses", "total_expenses", (
            "cost of materials consumed", "changes in inventories", "employee benefits expense", "finance costs",
            "depreciation and amorti[sz]ation expenses", "other expenses", "total expenses"), ()),
        ("pl.before_tax", "profit_before_tax", ("total expenses", r"profit before tax.*ii\s*-\s*iii"), ()),
        ("pl.after_tax", "net_income", ("tax expense:", "current tax", "earlier year.s taxes", "deferred tax",
                                      r"profit for the year.*iv\s*-\s*v"), (("prior_year_tax", -1),)),
        ("cf.operating", "cf_operating_cash", ("cash generated from operations", "income taxes paid",
                                             "net cash .* from operating activities"), ()),
        ("cf.net", "cf_net_cash_change", ("net cash .* from financing activities",
                                         r"net increase/\(decrease\) in cash and cash equivalents"), ()),
        ("cf.rollforward", "cf_net_cash_change", (
            r"net increase/\(decrease\) in cash and cash equivalents", "cash and cash equivalents at the beginning of the year",
            "cash and cash equivalents at the end of the year"), ()),
        ("cf.supporting_components", "cf_cash_breakdown_closing", (
            "balances with banks", "cash on hand", "cash and cash equivalents at the end of the year"),
         (("cf_bank_balance_component", 1),)),
        ("cf.supporting_components", "cf_cash_breakdown_closing", (
            "balances in current accounts", "debit balance in cash credit accounts", "cash on hand",
            "cash and cash equivalents at the end of the year"),
         (("cf_current_account_component", 1), ("cf_cash_credit_component", 1))),
        ("cf.borrowings", "cf_debt_reconciliation_closing", (
            "opening balance of borrowings", "add:.*proceeds from non-current borrowings",
            "less:.*repayment of non-current borrowings", r"proceeds from current borrowings \(net\)",
            "fair value adjustments?", "closing balance of borrowings"),
         (("cf_debt_reconciliation_current_net", 1),)),
        ("cf.borrowings", "cf_debt_reconciliation_closing", (
            "opening balance of borrowings", "add:.*proceeds from non-current borrowings",
            "less:.*repayment of non-current borrowings", "proceeds from current borrowings$",
            "fair value adjustments?", "closing balance of borrowings"),
         (("cf_debt_reconciliation_current_proceeds", 1),)),
    )
    layouts = []
    rounding_pattern = re.compile(
        r"All amounts disclosed in the financial statements and notes have been rounded off to the "
        r"nearest lakhs? with two decimals[^.]*\.", re.I,
    )
    rounding_sources = [(number, match[0]) for number, text in pages.items()
                        for match in rounding_pattern.finditer(" ".join(text.split()))]
    for context, observations in contexts.items():
        by_account = {o.canonical_account_code: o for o in observations}
        for rule, account, labels, optional in profiles:
            witness = by_account.get(account)
            if witness is None:
                continue
            number = witness.source.page_number
            lines = pages.get(number, "").splitlines()
            textual = [(i, " ".join(line.lower().split())) for i, line in enumerate(lines)
                       if line.strip() and not NUMBER_LINE.fullmatch(line)]
            for pos in range(len(textual) - len(labels) + 1):
                region = textual[pos:pos + len(labels)]
                if all(re.search(pattern, actual) for pattern, (_, actual) in zip(labels, region, strict=True)):
                    excerpt = "\n".join(lines[region[0][0]:region[-1][0] + 1])
                    target = ValidationTarget(context.document_id, context.statement_set_key, context.statement_id)
                    evidence = ValidationEvidence(target, "accounting_consistency", "explicit_source",
                                                  evidence_method, excerpt, number)
                    rounding = None
                    if len(rounding_sources) == 1 and len({key.statement_set_key for key in contexts}) == 1:
                        page, excerpt = rounding_sources[0]
                        rounding = ValidationEvidence(target, "accounting_consistency", "explicit_source",
                                                      "published_nearest_lakh_two_decimals", excerpt, page)
                    layouts.append(ReviewedLayout(context, rule, (evidence,), optional, rounding,
                                                  2 if rounding else None))
                    break
    return tuple(layouts)


