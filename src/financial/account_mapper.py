"""Conservative account identity decisions for one source financial row."""

import re
import unicodedata
from collections import defaultdict
from dataclasses import dataclass
from typing import Literal

from src.financial.models import MappingStatus
from src.financial.taxonomy import CANONICAL_ACCOUNTS, CanonicalAccount, LineKind
from src.ingestion.statement_detector import StatementType
from src.ingestion.table_extractor import FinancialRow, SourceText

TableContext = Literal["primary", "cash_components", "borrowings_reconciliation"]
_MARKER = re.compile(r"^(?:\((?:[a-z]|[ivxlcdm]+|\d+)\)|[ivxlcdm]+\.|[a-z][.)])\s+")
_EPS_HEADING = re.compile(r"earnings per (?:equity )?share \(face value [^()]+\)")
_PUNCTUATION = str.maketrans({"’": "'", "‘": "'", "‐": "-", "‑": "-", "–": "-", "−": "-"})
_SUPPORTING = {"cash_components", "borrowings_reconciliation"}
_HEADINGS = {
    "balance_sheet": {
        "current assets": "assets.current", "non-current assets": "assets.noncurrent",
        "non current assets": "assets.noncurrent", "equity": "equity",
        "current liabilities": "liabilities.current", "non-current liabilities": "liabilities.noncurrent",
        "non current liabilities": "liabilities.noncurrent",
    },
    "profit_and_loss": {
        "income": "income", "expenses": "expenses", "tax expense": "tax",
        "other comprehensive income": "oci", "earnings per equity share": "eps",
        "earnings per share": "eps",
    },
    "cash_flow": {
        "cash flow from operating activities": "operating", "cash flows from operating activities": "operating",
        "cash flow from investing activities": "investing", "cash flows from investing activities": "investing",
        "cash flow from financing activities": "financing", "cash flows from financing activities": "financing",
        "change in operating assets and liabilities": "operating.working_capital",
        "net debt reconciliation": "borrowings_reconciliation",
        "cash and cash equivalents breakdown": "cash_components",
    },
}
# These short or referential aliases do not establish their own financial context.
_REQUIRED_CONTEXT = {
    ("balance_sheet", "investments"): "assets.noncurrent",
    ("balance_sheet", "loans"): "assets.current",
    ("balance_sheet", "other financial liabilities"): "liabilities.current",
    ("balance_sheet", "lease liabilities"): "liabilities.current",
    ("balance_sheet", "bank balances other than (ii) above"): "assets.current",
    ("profit_and_loss", "basic (in ₹)"): "eps",
    ("profit_and_loss", "diluted (in ₹)"): "eps",
    ("profit_and_loss", "income tax relating to items (a) & (b) above"): "oci",
}


@dataclass(frozen=True)
class AccountMappingInput:
    original_label: str | None
    statement_type: StatementType
    row_kind: Literal["account", "category", "fragment", "unresolved"] = "account"
    category_path: tuple[str, ...] = ()
    neighboring_headings: tuple[str, ...] = ()
    table_context: TableContext | None = None
    line_kind: LineKind | None = None
    source_evidence: tuple[SourceText, ...] = ()

    @classmethod
    def from_row(cls, row: FinancialRow, statement_type: StatementType, **context) -> "AccountMappingInput":
        """Adapt a raw extraction row without deriving its financial hierarchy."""
        label = next((cell.raw_text for cell in row.cells if cell.column_id == "label"), None)
        return cls(label, statement_type, row_kind=row.kind, source_evidence=row.label_fragments, **context)


@dataclass(frozen=True)
class AccountMappingDecision:
    evidence: AccountMappingInput
    status: MappingStatus
    canonical_account: CanonicalAccount | None
    candidate_codes: tuple[str, ...]
    reason: str
    match_method: Literal["exact", "normalized"] | None = None
    category_context: str | None = None

    @property
    def canonical_account_code(self) -> str | None:
        return self.canonical_account.code if self.canonical_account else None


def _normalize(label: str) -> str:
    # Preserve financial punctuation such as the parentheses around "(net)".
    text = " ".join(unicodedata.normalize("NFKC", label).translate(_PUNCTUATION).casefold().split())
    return _MARKER.sub("", text, count=1).removesuffix(":")


_EXACT: dict[tuple[str, str], set[str]] = defaultdict(set)
_NORMALIZED: dict[tuple[str, str], list[CanonicalAccount]] = defaultdict(list)
_CATEGORIES: dict[str, set[str]] = defaultdict(set)
for _account in CANONICAL_ACCOUNTS:
    _parts = _account.category.split(".")
    _CATEGORIES[_account.statement_type].update(".".join(_parts[:i]) for i in range(1, len(_parts) + 1))
    for _alias in _account.aliases:
        _EXACT[_account.statement_type, _alias].add(_account.code)
    for _spelling in dict.fromkeys(_normalize(alias) for alias in _account.aliases):
        _NORMALIZED[_account.statement_type, _spelling].append(_account)


def _within(path: str, ancestor: str) -> bool:
    return path == ancestor or path.startswith(ancestor + ".")


def map_account(evidence: AccountMappingInput) -> AccountMappingDecision:
    """Resolve a catalog account only when full-label and context evidence agree."""
    if evidence.row_kind == "category":
        return AccountMappingDecision(evidence, "unmapped", None, (), "structural_row")
    if evidence.row_kind != "account":
        return AccountMappingDecision(evidence, "ambiguous", None, (), "unresolved_source_row")
    if not evidence.original_label or not evidence.original_label.strip():
        return AccountMappingDecision(evidence, "unmapped", None, (), "missing_label")

    statement = evidence.statement_type
    label = _normalize(evidence.original_label)
    candidates = _NORMALIZED.get((statement, label), ())
    if not candidates:
        return AccountMappingDecision(evidence, "unsupported", None, (), "no_catalog_alias")
    codes = tuple(account.code for account in candidates)
    categories = []
    if evidence.category_path:
        path = ".".join(evidence.category_path)
        if path not in _CATEGORIES[statement]:
            return AccountMappingDecision(evidence, "ambiguous", None, codes, "unrecognized_category_path")
        categories.append(path)
    headings = _HEADINGS.get(statement, {})
    for heading in evidence.neighboring_headings:
        text = _normalize(heading)
        if text in headings:
            categories.append(headings[text])
        elif statement == "profit_and_loss" and _EPS_HEADING.fullmatch(text):
            categories.append("eps")
    table = evidence.table_context
    if table is not None and table != "primary" and table not in _SUPPORTING:
        return AccountMappingDecision(evidence, "ambiguous", None, codes, "unrecognized_table_context")
    if table in _SUPPORTING:
        categories.append(table)
    category = max(categories, key=len, default=None)
    if category and any(not _within(category, parent) for parent in categories):
        return AccountMappingDecision(evidence, "ambiguous", None, codes, "conflicting_category_context")
    surviving = [account for account in candidates
                 if (category is None or _within(account.category, category))
                 and (table != "primary" or account.category not in _SUPPORTING)
                 and (evidence.line_kind is None or account.line_kind == evidence.line_kind)]
    if len(surviving) != 1:
        reason = "context_conflicts_with_alias" if not surviving else "multiple_candidates"
        return AccountMappingDecision(evidence, "ambiguous", None, codes, reason, category_context=category)

    account = surviving[0]
    required = _REQUIRED_CONTEXT.get((statement, label))
    if account.category in _SUPPORTING:
        required = account.category
    if required and (category is None or not _within(category, required)):
        return AccountMappingDecision(evidence, "ambiguous", None, codes, "required_context_missing",
                                      category_context=category)
    method = "exact" if account.code in _EXACT.get((statement, evidence.original_label), ()) else "normalized"
    return AccountMappingDecision(evidence, "mapped", account, codes, "unique_supported_candidate",
                                  method, category)
