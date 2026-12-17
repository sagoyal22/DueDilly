"""Assemble draft observations from an existing, immutable ingestion result."""

import re
from collections import Counter
from dataclasses import dataclass

from src.financial.account_mapper import AccountMappingDecision, AccountMappingInput, TableContext, map_account
from src.financial.models import FinancialObservation, FinancialSource, FinancialValue
from src.financial.period_resolver import PeriodEvidence, PeriodResolution, resolve_reporting_period
from src.financial.taxonomy import LineKind, MetricKind
from src.financial.value_parser import FinancialParsingResult, parse_financial_cell
from src.ingestion.pipeline import IngestionResult
from src.ingestion.statement_detector import FinancialStatementSet, ReportingScopeEvidence, StatementType
from src.ingestion.table_extractor import FinancialCell, FinancialRow, FinancialStatement, SourceText, TableBlock

_LIST_MARKER = re.compile(r"^(?:\((?:[a-z]+|\d+)\)|[ivxlcdm]+\.)\s+", re.I)
_EPS = re.compile(r"earnings per (?:equity )?share(?: \(face value [^()]+\))?", re.I)
_CASH_COMPONENTS = re.compile(
    r"cash and cash equivalents (?:breakdown|(?:reported|disclosed|presented) under note(?: no\.?)?\s*\d[\w.()]*)",
    re.I,
)
_CASH_ACTIVITY = re.compile(r"cash flows? from (operating|investing|financing) activities")
_SUBHEADINGS = {
    "financial assets", "financial liabilities", "trade payables", "adjustments for",
    "items that will not be reclassified to profit or loss",
}
_MAIN_SECTIONS = {
    "balance_sheet": {
        "assets": "assets", "non-current assets": "assets.noncurrent", "current assets": "assets.current",
        "equity and liabilities": "equity_and_liabilities", "equity": "equity", "liabilities": "liabilities",
        "non-current liabilities": "liabilities.noncurrent", "current liabilities": "liabilities.current",
    },
    "profit_and_loss": {
        "income": "income", "expenses": "expenses", "tax expense": "tax",
        "other comprehensive income": "oci",
    },
}


@dataclass(frozen=True)
class CellIdentity:
    """Source identity within the supplied ingestion run."""

    document_id: str
    statement_set_key: str | None
    statement_id: str
    statement_type: StatementType
    block_id: str
    row_id: str
    column_id: str
    page_number: int


@dataclass(frozen=True)
class ExcludedCell:
    identity: CellIdentity
    cell: FinancialCell
    reason: str


@dataclass(frozen=True)
class AssemblyFailure:
    identity: CellIdentity
    cell: FinancialCell
    reason: str


@dataclass(frozen=True)
class AssembledRecord:
    observation: FinancialObservation
    mapping: AccountMappingDecision
    parsing: FinancialParsingResult
    period: PeriodResolution
    scope_evidence: tuple[ReportingScopeEvidence, ...]
    block_warnings: tuple[str, ...]


@dataclass(frozen=True)
class ExtractionCounts:
    source_slots: int
    eligible_slots: int
    assembled: int
    assembly_failures: int
    excluded: int
    mapping_statuses: dict[str, int]
    parsing_statuses: dict[str, int]
    period_statuses: dict[str, int]
    review_statuses: dict[str, int]
    review_reasons: dict[str, int]
    approved: int


@dataclass(frozen=True)
class RecordExtractionResult:
    records: tuple[AssembledRecord, ...]
    exclusions: tuple[ExcludedCell, ...]
    failures: tuple[AssemblyFailure, ...]
    summary: ExtractionCounts
    by_statement_type: dict[str, ExtractionCounts]

    @property
    def observations(self) -> tuple[FinancialObservation, ...]:
        return tuple(record.observation for record in self.records)


def _label(row: FinancialRow) -> SourceText:
    cell = next((value for value in row.cells if value.column_id == "label"), None)
    return SourceText(cell.raw_text or "", cell.bbox or row.bbox) if cell else SourceText("", row.bbox)


def _heading(text: str) -> str:
    return _LIST_MARKER.sub("", " ".join(text.casefold().replace("‑", "-").split())).removesuffix(":")


def _has_values(row: FinancialRow) -> bool:
    return any(c.column_id.startswith("value_") and c.raw_text for c in row.cells)


def _supporting_caption(text: str) -> TableContext | None:
    if _CASH_COMPONENTS.fullmatch(text):
        return "cash_components"
    if text in {"net debt reconciliation", "borrowings reconciliation", "reconciliation of borrowings"}:
        return "borrowings_reconciliation"
    return None


def _cash_contexts(statement: FinancialStatement) -> dict[str, tuple[TableContext | None, SourceText | None]]:
    """Link captions to the next table header on the same unrotated page."""
    result = {}
    pages: dict[int, list[TableBlock]] = {}
    for block in statement.blocks:
        pages.setdefault(block.source_page, []).append(block)
    for blocks in pages.values():
        captions = [line.source for block in blocks for line in block.excluded_lines
                    if line.reason == "note_reference_heading"]
        captions.extend(_label(row) for block in blocks for row in block.rows if not _has_values(row))
        captions = [caption for caption in captions if _supporting_caption(_heading(caption.raw_text))]
        previous_bottom = 0.0
        for block in blocks:
            top = min((fragment.bbox[1] for fragment in block.header_fragments), default=None)
            applicable = [caption for caption in captions
                          if not block.rotation_applied and top is not None
                          and previous_bottom <= caption.bbox[1] and caption.bbox[3] <= top]
            caption = max(applicable, key=lambda source: source.bbox[3], default=None)
            if caption:
                result[block.block_id] = (_supporting_caption(_heading(caption.raw_text)), caption)
            else:
                activity = next((_label(row) for row in block.rows if not _has_values(row)
                                 and _CASH_ACTIVITY.fullmatch(_heading(_label(row).raw_text))), None)
                result[block.block_id] = ("primary", activity) if activity else (None, None)
            previous_bottom = max((row.bbox[3] for row in block.rows if _has_values(row)),
                                  default=top if top is not None else previous_bottom)
    return result


def _section(kind: StatementType, label: str) -> str | None:
    if kind == "cash_flow":
        activity = _CASH_ACTIVITY.fullmatch(label)
        if activity:
            return activity[1]
        if label == "change in operating assets and liabilities":
            return "operating.working_capital"
    if kind == "profit_and_loss" and _EPS.fullmatch(label):
        return "eps"
    return _MAIN_SECTIONS.get(kind, {}).get(label)


def _row_mappings(
    statement: FinancialStatement, block: TableBlock, table: TableContext | None,
    caption: SourceText | None,
):
    """Yield row decisions using active, source-backed headings within a block."""
    heading: SourceText | None = None
    category: str | None = None
    for row in block.rows:
        source = _label(row)
        if not _has_values(row):
            text = _heading(source.raw_text)
            section = _section(statement.statement_type, text)
            if section:
                category, heading = section, source
            elif _supporting_caption(text):
                category, heading = None, None
            elif (heading and text and text not in _SUBHEADINGS and row.kind in {"category", "fragment"}
                  and source.bbox[0] <= heading.bbox[0] + 1):
                # An unrecognized peer heading ends trusted ancestry.
                category, heading = None, None
        if not any(cell.eligibility and cell.eligibility.eligible for cell in row.cells):
            yield row, None, ()
            continue
        base = AccountMappingInput.from_row(row, statement.statement_type, table_context=table)
        active, active_heading = category, heading
        initial = map_account(base)
        account = initial.canonical_account
        # Explicit totals can close a section. An operating subtotal also closes
        # the narrower working-capital subsection without leaving operating cash.
        if account and active and account.line_kind is not LineKind.ACCOUNT:
            if account.category != active and not account.category.startswith(active + "."):
                if active.startswith(account.category + ".") and statement.statement_type == "cash_flow":
                    active = account.category
                    category = active
                    active_heading = heading = source
                else:
                    active, active_heading = None, None
                    category, heading = None, None
        # The financing section ends when its reported net subtotal is printed.
        if account and account.code == "cf_financing_cash":
            category, heading = None, None
        relevant = tuple(dict.fromkeys(item for item in (caption, active_heading) if item))
        decision = map_account(AccountMappingInput.from_row(
            row, statement.statement_type, table_context=table,
            category_path=tuple(active.split(".")) if active else (),
        )) if active else initial
        yield row, decision, relevant


def _review(
    statement: FinancialStatement, mapping: AccountMappingDecision, parsing: FinancialParsingResult,
    period: PeriodResolution,
) -> tuple[tuple[str, ...], tuple[str, ...]]:
    unresolved = ["reporting_company_id", "units"]
    reasons = ["reporting_company_unverified", "units_unverified"]
    account = mapping.canonical_account
    if not account or account.metric_kind in {MetricKind.MONETARY, MetricKind.PER_SHARE}:
        unresolved.append("currency")
        reasons.append("currency_unverified")
    if statement.reporting_scope == "unknown":
        unresolved.append("reporting_scope")
        reasons.append("unknown_reporting_scope")
    if mapping.status != "mapped":
        unresolved.append("canonical_account_code")
        reasons.append(mapping.reason)
    if parsing.status != "parsed":
        unresolved.append("reported_amount")
        reasons.extend(parsing.review_reasons or (f"value_{parsing.status}",))
    if period.status != "resolved":
        unresolved.append("reporting_period")
    reasons.extend(period.review_reasons)
    reasons.extend(parsing.source_eligibility.review_indicators if parsing.source_eligibility else ())
    reasons.extend(statement.warnings)
    return tuple(unresolved), tuple(dict.fromkeys(reasons))


def _assemble(
    statement: FinancialStatement, group: FinancialStatementSet, block: TableBlock,
    row: FinancialRow, cell: FinancialCell, mapping: AccountMappingDecision,
    context: tuple[SourceText, ...], ingestion_run_id: int | None,
) -> AssembledRecord:
    column = next((column for column in block.columns if column.column_id == cell.column_id), None)
    if column is None or column.role != "value":
        raise ValueError("Eligible cell has no corresponding value column.")
    hit = next((hit for hit in group.detections if hit.page_number == block.source_page
                and hit.statement_type == statement.statement_type and hit.scope == statement.reporting_scope), None)
    if hit is None or block.source_page not in statement.source_pages:
        raise ValueError("Source block is not backed by a detection in its owning statement set.")
    account = mapping.canonical_account
    parsing = parse_financial_cell(cell, metric_kind=account.metric_kind if account else None)
    period = resolve_reporting_period(PeriodEvidence(
        statement.statement_type, column.period_header, hit.heading,
        group.period_end, account=account,
    ))
    fields, reasons = _review(statement, mapping, parsing, period)
    source = FinancialSource(
        statement.document_id, statement.statement_set_key, statement.statement_id,
        block.block_id, row.row_id, block.source_page, cell, row.note_reference,
        row.label_fragments + context, block.currency_unit_evidence, ingestion_run_id,
    )
    observation = FinancialObservation(
        source, statement.statement_type, statement.reporting_scope,
        statement.reporting_entity, original_account_label=mapping.evidence.original_label,
        canonical_account_code=mapping.canonical_account_code,
        source_category_path=tuple(item.raw_text for item in context),
        period=period.period,
        value=FinancialValue(
            reported_amount=parsing.amount, reported_scale=parsing.reported_scale,
            metric_kind=account.metric_kind if account else None,
        ),
        mapping_status=mapping.status, review_status="needs_review",
        review_reasons=tuple(dict.fromkeys((*reasons, *row.warnings))),
        unresolved_fields=fields,
        ambiguity_indicators=tuple(dict.fromkeys((
            *row.warnings,
            *((mapping.reason,) if mapping.status == "ambiguous" else ()),
            *(period.review_reasons if period.status == "ambiguous" else ()),
        ))),
    )
    return AssembledRecord(observation, mapping, parsing, period, group.evidence, block.warnings)


def _counts(records, exclusions, failures) -> ExtractionCounts:
    return ExtractionCounts(
        len(records) + len(exclusions) + len(failures), len(records) + len(failures),
        len(records), len(failures), len(exclusions),
        dict(Counter(record.mapping.status for record in records)),
        dict(Counter(record.parsing.status for record in records)),
        dict(Counter(record.period.status for record in records)),
        dict(Counter(record.observation.review_status for record in records)),
        dict(Counter(reason for record in records for reason in record.observation.review_reasons)),
        sum(record.observation.review_status == "approved" for record in records),
    )


def extract_financial_records(
    ingestion: IngestionResult, *, ingestion_run_id: int | None = None,
) -> RecordExtractionResult:
    """Account for every source value slot without changing ingestion eligibility."""
    records: list[AssembledRecord] = []
    exclusions: list[ExcludedCell] = []
    failures: list[AssemblyFailure] = []
    groups = {group.statement_set_key: group for group in ingestion.statement_sets}
    key_counts = Counter(group.statement_set_key for group in ingestion.statement_sets)
    for statement in ingestion.financial_statements:
        key = statement.statement_set_key
        group = groups.get(key) if key and key_counts[key] == 1 else None
        contexts = _cash_contexts(statement) if statement.statement_type == "cash_flow" else {}
        for block in statement.blocks:
            table, caption = contexts.get(block.block_id, (None, None))
            for row, mapping, context in _row_mappings(statement, block, table, caption):
                for cell in row.cells:
                    if not cell.column_id.startswith("value_") and cell.eligibility is None:
                        continue
                    identity = CellIdentity(
                        statement.document_id, key, statement.statement_id, statement.statement_type,
                        block.block_id, row.row_id, cell.column_id, block.source_page,
                    )
                    if cell.eligibility is None or not cell.eligibility.eligible:
                        reason = "no_eligibility_decision" if cell.eligibility is None else "ingestion_ineligible"
                        exclusions.append(ExcludedCell(identity, cell, reason))
                    elif group is None or mapping is None:
                        failures.append(AssemblyFailure(identity, cell, "unverified_statement_set_association"))
                    else:
                        try:
                            records.append(_assemble(statement, group, block, row, cell, mapping, context,
                                                     ingestion_run_id))
                        except ValueError as exc:
                            failures.append(AssemblyFailure(identity, cell, str(exc)))
    statement_types = dict.fromkeys(s.statement_type for s in ingestion.financial_statements)
    by_statement = {
        kind: _counts(
            [r for r in records if r.observation.statement_type == kind],
            [e for e in exclusions if e.identity.statement_type == kind],
            [f for f in failures if f.identity.statement_type == kind],
        )
        for kind in statement_types
    }
    return RecordExtractionResult(
        tuple(records), tuple(exclusions), tuple(failures), _counts(records, exclusions, failures), by_statement,
    )
