"""Run document ingestion and draft financial record assembly together."""

import argparse
import json
import subprocess
import sys
from dataclasses import asdict, dataclass
from datetime import date
from decimal import Decimal
from enum import Enum
from pathlib import Path
from time import perf_counter
from typing import Literal

from src.financial.models import FinancialObservation
from src.financial.record_extractor import (
    ExtractionCounts, RecordExtractionResult, extract_financial_records,
)
from src.ingestion.pipeline import IngestionResult, ingest_document

FinancialPipelineStatus = Literal[
    "completed", "completed_with_warnings", "no_statements", "no_eligible_cells",
    "partial", "ingestion_failed", "financial_extraction_failed",
]
FinancialStageStatus = Literal["skipped", "completed", "partial", "failed"]
SCHEMA_VERSION = 1


@dataclass(frozen=True)
class FinancialPipelineError:
    """A stage-boundary error. Cell and ingestion errors stay on their results."""

    stage: Literal["ingestion", "financial_extraction"]
    code: str
    message: str
    exception_type: str | None = None


@dataclass(frozen=True)
class FinancialStage:
    status: FinancialStageStatus
    elapsed_seconds: float
    reason: str | None = None


@dataclass(frozen=True)
class FinancialPipelineMetrics:
    total_seconds: float
    ingestion_seconds: float
    ingestion_reused: bool
    financial_extraction_seconds: float
    pages_loaded: int
    statements_extracted: int
    table_blocks_extracted: int
    ingestion_warning_occurrences: int
    observation_review_occurrences: int
    observations_requiring_review: int
    warning_count: int
    ingestion_error_count: int
    assembly_error_count: int
    pipeline_error_count: int
    error_count: int


@dataclass(frozen=True)
class FinancialPipelineResult:
    source_path: Path
    ingestion: IngestionResult | None
    financial: RecordExtractionResult | None
    financial_stage: FinancialStage
    status: FinancialPipelineStatus
    metrics: FinancialPipelineMetrics
    pipeline_errors: tuple[FinancialPipelineError, ...] = ()

    @property
    def document_id(self) -> str | None:
        return self.ingestion.document_id if self.ingestion is not None else None

    @property
    def observations(self) -> tuple[FinancialObservation, ...]:
        return self.financial.observations if self.financial is not None else ()

    @property
    def financial_counts(self) -> ExtractionCounts | None:
        return self.financial.summary if self.financial is not None else None

    def to_dict(self) -> dict:
        """The ingestion payload is embedded once and retains its existing schema."""
        return _json_ready({
            "schema_version": SCHEMA_VERSION,
            "status": self.status,
            "source_path": self.source_path,
            "document_id": self.document_id,
            "ingestion": self.ingestion.to_dict() if self.ingestion is not None else None,
            "financial": asdict(self.financial) if self.financial is not None else None,
            "financial_stage": asdict(self.financial_stage),
            "metrics": asdict(self.metrics),
            "pipeline_errors": [asdict(error) for error in self.pipeline_errors],
        })


def _json_ready(value):
    if isinstance(value, Enum):
        return _json_ready(value.value)
    if isinstance(value, Decimal):
        return str(value)
    if isinstance(value, date):
        return value.isoformat()
    if isinstance(value, Path):
        return str(value)
    if isinstance(value, dict):
        return {key: _json_ready(item) for key, item in value.items()}
    if isinstance(value, (list, tuple)):
        return [_json_ready(item) for item in value]
    return value


def _validate_extraction(extraction: RecordExtractionResult, ingestion: IngestionResult) -> None:
    """Reject an inconsistent handoff without reinterpreting any source cell."""
    counts = extraction.summary
    actual = len(extraction.records), len(extraction.exclusions), len(extraction.failures)
    if (actual != (counts.assembled, counts.excluded, counts.assembly_failures)
            or counts.source_slots != sum(actual)
            or counts.eligible_slots != counts.assembled + counts.assembly_failures):
        raise ValueError("Record extraction returned inconsistent accounting of source slots.")
    if counts.eligible_slots != ingestion.metrics.eligible_values:
        raise ValueError(
            f"Record extraction accounted for {counts.eligible_slots} eligible source slots; "
            f"ingestion reported {ingestion.metrics.eligible_values}."
        )
    if counts.source_slots != sum(ingestion.metrics.value_cell_status_counts.values()):
        raise ValueError("Record extraction did not account for every ingestion value slot.")
    if counts.approved or any(
        record.observation.review_status == "approved"
        or record.observation.source.cell.eligibility is None
        or not record.observation.source.cell.eligibility.eligible
        for record in extraction.records
    ):
        raise ValueError("Record extraction returned an approved or ingestion-ineligible observation.")


def _finish(
    source: Path, ingestion: IngestionResult | None, started: float, ingestion_seconds: float,
    *, reused: bool = False, ingestion_error: FinancialPipelineError | None = None,
    ingestion_run_id: int | None = None,
) -> FinancialPipelineResult:
    errors = [ingestion_error] if ingestion_error else []
    extraction = None
    stage = FinancialStage("skipped", 0.0, "ingestion_failed")
    status: FinancialPipelineStatus = "ingestion_failed"
    upstream = ingestion.metrics if ingestion is not None else None
    if ingestion is not None and ingestion.status != "failed" and ingestion.document is not None:
        if ingestion.status == "no_statements":
            status, stage = "no_statements", FinancialStage("skipped", 0.0, "no_primary_statements")
        elif not any(block.method != "failed" for statement in ingestion.financial_statements
                     for block in statement.blocks):
            if ingestion.status == "partial":
                status = "partial"
                stage = FinancialStage("skipped", 0.0, "no_usable_table_evidence")
            else:
                status = "financial_extraction_failed"
                stage = FinancialStage("failed", 0.0, "missing_table_evidence")
                errors.append(FinancialPipelineError(
                    "financial_extraction", "missing_table_evidence",
                    "Ingestion reported completion without usable table evidence.",
                ))
        else:
            assembly_started = perf_counter()
            try:
                candidate = (extract_financial_records(ingestion) if ingestion_run_id is None
                             else extract_financial_records(ingestion, ingestion_run_id=ingestion_run_id))
                _validate_extraction(candidate, ingestion)
            except Exception as exc:
                # This is the integration boundary. Retain earlier evidence and
                # expose the triggering exception rather than claiming success.
                errors.append(FinancialPipelineError(
                    "financial_extraction", "financial_extraction_error", str(exc) or repr(exc),
                    type(exc).__name__,
                ))
                status = "financial_extraction_failed"
                stage = FinancialStage("failed", perf_counter() - assembly_started)
            else:
                extraction = candidate
                elapsed = perf_counter() - assembly_started
                counts = extraction.summary
                if counts.assembly_failures and not counts.assembled:
                    status = "financial_extraction_failed"
                    stage = FinancialStage("failed", elapsed, "all_eligible_cells_failed")
                elif ingestion.status == "partial" or counts.assembly_failures:
                    status = "partial"
                    stage = FinancialStage("partial" if counts.assembly_failures else "completed", elapsed)
                else:
                    stage = FinancialStage("completed", elapsed)
                    if not counts.eligible_slots:
                        status = "no_eligible_cells"
                    elif upstream.warning_count or counts.review_reasons or any(
                        name in counts.review_statuses for name in ("needs_review", "pending", "rejected")
                    ):
                        status = "completed_with_warnings"
                    else:
                        status = "completed"
    elif ingestion is not None and not ingestion.errors:
        errors.append(FinancialPipelineError(
            "ingestion", "missing_usable_document", "Ingestion did not return a usable document.",
        ))

    counts = extraction.summary if extraction is not None else None
    ingestion_warnings = upstream.warning_count if upstream else 0
    review_occurrences = sum(counts.review_reasons.values()) if counts else 0
    ingestion_errors = len(ingestion.errors) if ingestion is not None else 0
    assembly_errors = len(extraction.failures) if extraction is not None else 0
    metrics = FinancialPipelineMetrics(
        total_seconds=perf_counter() - started, ingestion_seconds=ingestion_seconds,
        ingestion_reused=reused, financial_extraction_seconds=stage.elapsed_seconds,
        pages_loaded=upstream.pages_loaded if upstream else 0,
        statements_extracted=upstream.financial_statements_extracted if upstream else 0,
        table_blocks_extracted=upstream.table_blocks_extracted if upstream else 0,
        ingestion_warning_occurrences=ingestion_warnings,
        observation_review_occurrences=review_occurrences,
        observations_requiring_review=sum(counts.review_statuses.get(status, 0)
                                          for status in ("needs_review", "pending", "rejected")) if counts else 0,
        warning_count=ingestion_warnings + review_occurrences,
        ingestion_error_count=ingestion_errors, assembly_error_count=assembly_errors,
        pipeline_error_count=len(errors), error_count=ingestion_errors + assembly_errors + len(errors),
    )
    return FinancialPipelineResult(source, ingestion, extraction, stage, status, metrics, tuple(errors))


def extract_financial_document(pdf_path: str | Path) -> FinancialPipelineResult:
    """Ingest a PDF once, then assemble its eligible source slots into drafts."""
    started = perf_counter()
    source = Path(pdf_path)
    try:
        ingestion = ingest_document(source)
    except Exception as exc:
        error = FinancialPipelineError("ingestion", "ingestion_execution_error",
                                       str(exc) or repr(exc), type(exc).__name__)
        return _finish(source, None, started, perf_counter() - started, ingestion_error=error)
    return _finish(source, ingestion, started, perf_counter() - started)


def extract_from_ingestion(ingestion: IngestionResult, *, ingestion_run_id: int | None = None) -> FinancialPipelineResult:
    """Run the same orchestration on an existing ingestion result without reopening the PDF."""
    started = perf_counter()
    return _finish(ingestion.source_path, ingestion, started, 0.0, reused=True, ingestion_run_id=ingestion_run_id)


def _save(result: FinancialPipelineResult, text: str) -> Path:
    root = Path(__file__).resolve().parents[2]
    directory = root / "data" / "processed" / "financial"
    suffix = result.document_id[:12] if result.document_id else "failed"
    target = directory / f"{result.source_path.stem}-{suffix}.json"
    if not target.resolve().is_relative_to(directory) or subprocess.run(
        ["git", "check-ignore", "-q", "--", str(target)], cwd=root, check=False,
    ).returncode != 0:
        raise OSError(f"Output must be inside the Git-ignored financial directory: {target}")
    directory.mkdir(parents=True, exist_ok=True)
    target.write_text(text + "\n", encoding="utf-8")
    return target


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("pdf", type=Path)
    parser.add_argument("--save", action="store_true", help="Save JSON under data/processed/financial")
    args = parser.parse_args()
    result = extract_financial_document(args.pdf)
    try:
        output = json.dumps(result.to_dict(), ensure_ascii=True, indent=2, allow_nan=False)
        if args.save:
            print(f"Saved {_save(result, output)}", file=sys.stderr)
        else:
            print(output)
    except (OSError, TypeError, ValueError) as exc:
        print(f"Could not write financial output: {exc}", file=sys.stderr)
        return 4

    metrics, counts = result.metrics, result.financial_counts
    periods = counts.period_statuses if counts else {}
    eligible = (counts.eligible_slots if counts else result.ingestion.metrics.eligible_values
                if result.ingestion else 0)
    print(
        f"{result.status} | {metrics.pages_loaded} pages loaded | {metrics.statements_extracted} statements | "
        f"{eligible} eligible | {counts.assembled if counts else 0} observations | "
        f"{metrics.assembly_error_count} assembly failures | periods: "
        f"{periods.get('resolved', 0)} resolved, {periods.get('partial', 0)} partial, "
        f"{periods.get('unresolved', 0)} unresolved, {periods.get('ambiguous', 0)} ambiguous | "
        f"{counts.approved if counts else 0} approved | {metrics.warning_count} warnings | "
        f"{metrics.error_count} errors | {metrics.total_seconds:.3f}s",
        file=sys.stderr,
    )
    return {"ingestion_failed": 1, "partial": 3, "financial_extraction_failed": 5}.get(result.status, 0)


if __name__ == "__main__":
    raise SystemExit(main())
