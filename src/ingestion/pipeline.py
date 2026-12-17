"""Orchestrate PDF loading, statement detection, and financial table extraction."""

import argparse
import json
import subprocess
import sys
from collections import Counter
from collections.abc import Callable
from dataclasses import asdict, dataclass, replace
from pathlib import Path
from time import perf_counter
from typing import Literal, TypeVar

import pymupdf
from pdfminer.psexceptions import PSException

from src.ingestion.pdf_loader import PDFDocument, PDFLoadError, load_pdf
from src.ingestion.statement_detector import FinancialStatementSet, StatementDetection, detect_statement_sets
from src.ingestion.table_extractor import (
    CellStatus, FinancialStatement, StatementSetAssociationError, extract_detected_tables,
)

Stage = Literal["pdf_loading", "statement_detection", "table_extraction"]
StageStatus = Literal["completed", "completed_with_warnings", "partial", "failed", "skipped"]
IngestionStatus = Literal["completed", "completed_with_warnings", "partial", "failed", "no_statements"]
_CELL_STATUSES: tuple[CellStatus, ...] = ("reported", "zero", "dash", "empty", "ambiguous", "failed")
_STAGES: tuple[Stage, ...] = ("pdf_loading", "statement_detection", "table_extraction")
T = TypeVar("T")


@dataclass(frozen=True)
class ProcessingError:
    stage: Stage
    code: str
    message: str
    exception_type: str | None = None
    page_number: int | None = None
    block_id: str | None = None


@dataclass(frozen=True)
class StageResult:
    stage: Stage
    status: StageStatus
    elapsed_seconds: float
    reason: str | None = None


@dataclass(frozen=True)
class ProcessingMetrics:
    total_seconds: float
    pages_loaded: int
    pages_needing_ocr: int
    statement_page_detections: int
    detected_statement_pages: int
    primary_statement_pages: int
    statement_sets_detected: int
    financial_statements_extracted: int
    primary_pages_with_extracted_blocks: int
    table_blocks_extracted: int
    failed_table_blocks: int
    value_cell_status_counts: dict[CellStatus, int]
    eligible_values: int
    ineligible_values: int
    warning_counts: dict[str, int]
    warning_count: int
    error_count: int


@dataclass(frozen=True)
class IngestionResult:
    """An ingestion outcome with the original component outputs and provenance."""

    source_path: Path
    document: PDFDocument | None
    statement_sets: tuple[FinancialStatementSet, ...]
    financial_statements: tuple[FinancialStatement, ...]
    stages: tuple[StageResult, ...]
    status: IngestionStatus
    errors: tuple[ProcessingError, ...]
    metrics: ProcessingMetrics

    @property
    def document_id(self) -> str | None:
        return self.document.file_id if self.document is not None else None

    @property
    def page_count(self) -> int:
        return self.metrics.pages_loaded

    @property
    def detections(self) -> tuple[StatementDetection, ...]:
        return tuple(hit for group in self.statement_sets for hit in group.detections)

    def to_dict(self) -> dict:
        """Return JSON-ready data, including original page text inside document."""
        data = asdict(self)
        data["source_path"] = str(self.source_path)
        data["document_id"] = self.document_id
        data["page_count"] = self.page_count
        if self.document is not None:
            data["document"]["source_path"] = str(self.document.source_path)
            for page, serialized in zip(self.document.pages, data["document"]["pages"]):
                serialized["needs_ocr"] = page.needs_ocr
        return data


def _run_stage(
    stage: Stage, operation: Callable[[], T], expected: tuple[type[Exception], ...],
    stages: list[StageResult], errors: list[ProcessingError],
) -> T | None:
    started = perf_counter()
    try:
        result = operation()
    except expected as exc:
        code = ("missing_source" if isinstance(exc, FileNotFoundError)
                else "invalid_pdf" if isinstance(exc, PDFLoadError)
                else "invalid_statement_set_association" if isinstance(exc, StatementSetAssociationError)
                else f"{stage}_error")
        errors.append(ProcessingError(stage, code, str(exc) or repr(exc), type(exc).__name__))
        stages.append(StageResult(stage, "failed", perf_counter() - started))
        return None
    stages.append(StageResult(stage, "completed", perf_counter() - started))
    return result


def _warning_counts(
    document: PDFDocument | None,
    sets: tuple[FinancialStatementSet, ...],
    statements: tuple[FinancialStatement, ...],
) -> dict[str, int]:
    """Count at the originating level, excluding inherited warning copies."""
    counts = dict.fromkeys(("page", "statement_set", "detection", "statement", "block", "row"), 0)
    if document is not None:
        counts["page"] = sum(page.needs_ocr for page in document.pages)
    scope_by_set = {}
    for group in sets:
        codes = set(group.ambiguity)
        scope_by_set[group.statement_set_key] = codes
        counts["statement_set"] += len(codes)
        for hit in group.detections:
            counts["detection"] += len(set(hit.ambiguity) - codes - {
                "scope_inferred_from_section", "scope_inferred_from_statement_set",
            })
    for statement in statements:
        counts["statement"] += len(set(statement.warnings) - scope_by_set.get(statement.statement_set_key, set()))
        for block in statement.blocks:
            row_codes = [set(row.warnings) for row in block.rows]
            counts["block"] += len(set(block.warnings) - set().union(*row_codes))
            counts["row"] += sum(map(len, row_codes))
    return counts


def _metrics(
    document: PDFDocument | None,
    sets: tuple[FinancialStatementSet, ...],
    statements: tuple[FinancialStatement, ...],
    errors: list[ProcessingError],
    started: float,
) -> ProcessingMetrics:
    hits = tuple(hit for group in sets for hit in group.detections)
    blocks = tuple(block for statement in statements for block in statement.blocks)
    extracted = tuple(block for block in blocks if block.method != "failed")
    values = [cell for block in blocks for row in block.rows for cell in row.cells
              if cell.column_id.startswith("value_")]
    statuses = Counter(cell.status for cell in values)
    eligible = sum(cell.eligibility is not None and cell.eligibility.eligible for cell in values)
    counts = _warning_counts(document, sets, statements)
    return ProcessingMetrics(
        total_seconds=perf_counter() - started,
        pages_loaded=len(document.pages) if document else 0,
        pages_needing_ocr=counts["page"],
        statement_page_detections=len(hits),
        detected_statement_pages=len({hit.page_number for hit in hits}),
        primary_statement_pages=len({hit.page_number for hit in hits if hit.statement_type != "notes"}),
        statement_sets_detected=len(sets),
        financial_statements_extracted=sum(any(b.method != "failed" for b in s.blocks) for s in statements),
        primary_pages_with_extracted_blocks=len({block.source_page for block in extracted}),
        table_blocks_extracted=len(extracted),
        failed_table_blocks=len(blocks) - len(extracted),
        value_cell_status_counts={status: statuses[status] for status in _CELL_STATUSES},
        eligible_values=eligible,
        ineligible_values=len(values) - eligible,
        warning_counts=counts,
        warning_count=sum(counts.values()),
        error_count=len(errors),
    )


def _table_errors(
    sets: tuple[FinancialStatementSet, ...], statements: tuple[FinancialStatement, ...],
) -> list[ProcessingError]:
    errors = []
    covered = set()
    for statement in statements:
        for block in statement.blocks:
            covered.add((statement.statement_set_key, block.source_page,
                         statement.statement_type, statement.reporting_scope))
            if block.method == "failed":
                errors.append(ProcessingError(
                    "table_extraction", "failed_table_block",
                    f"Could not recover table structure: {', '.join(block.warnings) or 'no details'}",
                    page_number=block.source_page, block_id=block.block_id,
                ))
    targets = dict.fromkeys((group.statement_set_key, hit.page_number, hit.statement_type, hit.scope)
                           for group in sets for hit in group.detections if hit.statement_type != "notes")
    for key, page, kind, scope in targets:
        if (key, page, kind, scope) not in covered:
            errors.append(ProcessingError(
                "table_extraction", "missing_table_output", f"No block returned for {kind} in {key}.",
                page_number=page,
            ))
    return errors


def ingest_document(pdf_path: str | Path) -> IngestionResult:
    """Process one PDF and return successful stages even if a later stage fails.

    Completed means all required stages ran without warnings. Completed with
    warnings means those stages ran and reported review items. Partial means a
    required stage failed after a usable PDF was loaded. Failed means loading
    failed. No statements means detection found no primary statement candidates
    and table extraction was skipped. Unexpected programming errors propagate.
    """
    return _ingest_document(pdf_path)


def _ingest_document(
    pdf_path: str | Path, *, validate_loaded: Callable[[PDFDocument], None] | None = None,
) -> IngestionResult:
    started = perf_counter()
    source = Path(pdf_path)
    stages: list[StageResult] = []
    errors: list[ProcessingError] = []
    document = _run_stage("pdf_loading", lambda: load_pdf(source), (OSError, PDFLoadError), stages, errors)
    sets: tuple[FinancialStatementSet, ...] = ()
    statements: tuple[FinancialStatement, ...] = ()
    no_primary = False
    if document is not None:
        if validate_loaded is not None:
            validate_loaded(document)
        detection = _run_stage(
            "statement_detection", lambda: detect_statement_sets(document),
            (OSError, RuntimeError, PDFLoadError), stages, errors,
        )
        if detection is not None:
            sets = detection
            no_primary = not any(hit.statement_type != "notes" for group in sets for hit in group.detections)
            if not no_primary:
                extracted = _run_stage(
                    "table_extraction", lambda: extract_detected_tables(document, sets),
                    (OSError, RuntimeError, PDFLoadError, pymupdf.FileDataError, PSException,
                     StatementSetAssociationError),
                    stages, errors,
                )
                if extracted is not None:
                    statements = extracted
                    errors.extend(_table_errors(sets, statements))
                    has_table = any(b.method != "failed" for s in statements for b in s.blocks)
                    if errors:
                        stages[-1] = replace(stages[-1], status="partial" if has_table else "failed")

    for stage in _STAGES[len(stages):]:
        reason = "no_primary_statement_detections" if no_primary else "upstream_stage_failed"
        stages.append(StageResult(stage, "skipped", 0.0, reason))
    metrics = _metrics(document, sets, statements, errors, started)
    warning_levels = (("page",), ("statement_set", "detection"), ("statement", "block", "row"))
    stages = [
        replace(stage, status="completed_with_warnings")
        if stage.status == "completed" and any(metrics.warning_counts[level] for level in levels)
        else stage
        for stage, levels in zip(stages, warning_levels)
    ]
    status: IngestionStatus = "completed"
    if errors:
        status = "partial" if document is not None else "failed"
    elif no_primary:
        status = "no_statements"
    elif metrics.warning_count:
        status = "completed_with_warnings"
    return IngestionResult(source, document, sets, statements, tuple(stages), status, tuple(errors), metrics)


def _save(result: IngestionResult, output: str) -> Path:
    root = Path(__file__).resolve().parents[2]
    directory = root / "data" / "processed" / "ingestion"
    suffix = result.document_id[:12] if result.document_id else "failed"
    target = directory / f"{result.source_path.stem}-{suffix}.json"
    if not target.resolve().is_relative_to(directory) or subprocess.run(
        ["git", "check-ignore", "-q", "--", str(target)], cwd=root, check=False,
    ).returncode != 0:
        raise OSError(f"Output must be inside the Git-ignored ingestion directory: {target}")
    directory.mkdir(parents=True, exist_ok=True)
    target.write_text(output + "\n", encoding="utf-8")
    return target


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("pdf", type=Path)
    parser.add_argument("--save", action="store_true", help="Save JSON in data/processed/ingestion")
    args = parser.parse_args()
    result = ingest_document(args.pdf)
    output = json.dumps(result.to_dict(), indent=2, ensure_ascii=True)
    try:
        if args.save:
            print(f"Saved {_save(result, output)}", file=sys.stderr)
        else:
            print(output)
    except OSError as exc:
        print(f"Could not write ingestion output: {exc}", file=sys.stderr)
        return 4
    metrics = result.metrics
    print(f"{result.status} | {metrics.pages_loaded} pages loaded | "
          f"{metrics.primary_statement_pages} primary pages detected | "
          f"{metrics.financial_statements_extracted} statements extracted | "
          f"{metrics.table_blocks_extracted} table blocks | {metrics.eligible_values} eligible values | "
          f"{metrics.warning_count} warnings | {metrics.error_count} errors", file=sys.stderr)
    return {"failed": 1, "partial": 3}.get(result.status, 0)


if __name__ == "__main__":
    raise SystemExit(main())
