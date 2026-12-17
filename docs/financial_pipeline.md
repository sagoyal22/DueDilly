# Unified financial extraction pipeline

Phase 1 Task 5.8 connects the existing PDF ingestion workflow to draft financial record extraction. The orchestration layer owns routing, status precedence, timing, and serialization. The component modules still own reading PDFs, detecting statements and scope, extracting tables, mapping accounts, parsing values, interpreting periods, and assembling drafts. This keeps each component testable in isolation and allows the same orchestration to run from a PDF or a previously loaded result.

## Public API

```python
from src.financial.pipeline import extract_financial_document, extract_from_ingestion

result = extract_financial_document("data/raw/report.pdf")
payload = result.to_dict()
if result.ingestion is not None:
    replay = extract_from_ingestion(result.ingestion)
```

`extract_financial_document()` calls `ingest_document()` exactly once and hands its typed result to the existing `extract_financial_records()` only when usable table evidence is present. `extract_from_ingestion()` uses the same handoff without reopening the PDF. Both retain the original ingestion result and any valid financial result. The handoff checks accounting of all source value slots and rejects approved or ingestion-ineligible observations.

## Result and JSON schema

Schema version **1** adds a financial envelope around the existing ingestion format.

| Field | Contents |
|---|---|
| `schema_version`, `status`, `source_path`, `document_id` | Version, overall status and document reference. |
| `ingestion` | Existing ingestion serialization, including metadata, page text, raw table payload, scope evidence, ingestion stages and errors. It is embedded once. |
| `financial` | Records, exclusions, per-cell assembly failures, overall counts and counts by statement type. Each record retains its observation, mapping, parsing and period decisions, original source identity, scope evidence and block warnings. |
| `financial_stage` | Assembly disposition, elapsed time and optional reason. |
| `metrics` | Stage and overall runtime, document/statement/table counts, and warning and error totals. The value-slot, mapping, parsing, period and review counts are in `financial.summary`. |
| `pipeline_errors` | Stage-boundary errors with the stage, code, message and exception type when available. |

The Python result exposes `observations` and `financial_counts` as views of the financial result. JSON encodes `Decimal` as exact strings, so `12.3400` retains its trailing zeros. Dates use ISO strings, enums use their values, and coordinates retain their array order. A missing stage result or unresolved field is `null`. A stage that ran and found no eligible cells returns a financial object with its exclusions. A stage that was skipped returns `financial: null`.

## Status precedence and error handling

| Overall status | Meaning | Exit code |
|---|---|---:|
| `ingestion_failed` | Ingestion could not return a usable document. Financial assembly is skipped. | 1 |
| `no_statements` | Valid ingestion found no primary statement candidates. Notes, if found, remain in ingestion. | 0 |
| `financial_extraction_failed` | Required table evidence is missing after ingestion reported completion, assembly raised or returned an inconsistent result, or all eligible cells failed assembly. | 5 |
| `partial` | Ingestion was partial and no later fatal failure took precedence, or a mix of assembled drafts and cell failures was returned. | 3 |
| `no_eligible_cells` | Usable tables were inspected without execution failures. All value slots were withheld. | 0 |
| `completed_with_warnings` | Required stages completed and emitted ingestion warnings or draft review requirements. | 0 |
| `completed` | Required stages completed without warnings, review requirements, or execution failures. | 0 |

An invalid invocation exits with code 2. JSON serialization or output write failures exit with code 4. A partial ingestion with usable tables proceeds to assembly. Without usable tables it stays partial and assembly is skipped. A later fatal assembly failure takes precedence over partial ingestion, while an all-cell assembly failure keeps each returned cell failure. Stage exceptions preserve earlier returned evidence and report the exception. Work that had not yet been returned by a failed component cannot be recovered by the wrapper.

## Metrics and financial safeguards

The wrapper uses a monotonic clock. Total time covers the wrapper, ingestion performed during that call, and financial assembly. It excludes serialization and file writing. When ingestion is reused, the current ingestion duration is zero. Historical timings remain in `ingestion.metrics` and are not added to the current total.

Ingestion warnings retain their existing occurrence count. Observation review warnings count one occurrence per observation and reason. The combined count is the sum of these two separate levels, so the same reason can appear in several observations. Errors count each upstream error, each returned cell assembly failure, and each stage-boundary error once. Review reasons are not errors. The counts describe execution and coverage of the chosen input, not independently measured financial accuracy.

Successful execution does not approve drafts for calculations. Scope, currency, unit, and period uncertainties remain visible. Withheld equity stays excluded, and comparative values remain separate source observations. Financial validation and normalization are still required.

## CLI and reproduction

Run from the repository root. Without `--save`, JSON is emitted to stdout. The summary always goes to stderr. With `--save`, the result is written to the Git-ignored `data/processed/financial/<stem>-<hash-prefix>.json`.

```powershell
.\.venv\Scripts\python.exe -m pytest -q
.\.venv\Scripts\python.exe -m src.financial.pipeline "data/raw/moldtek/27th Annual Report 2023-24.pdf" --save
.\.venv\Scripts\python.exe -m src.financial.pipeline "data/raw/moldtek/Moldtek Packaging AR 2024-25_.pdf" --save
.\.venv\Scripts\python.exe -X utf8 -c "from runpy import run_path; run_path('data/processed/compare-financial-pipeline.py', run_name='__main__')"
```

The local comparison script checks the prior saved ingestion snapshots except measured durations, compares Task 5.7 summary counts, and compares the full financial results against a direct invocation of the record extractor.

Task 5.9 additionally evaluates independently annotated source cells and times repeated full runs. See [Financial extraction evaluation](financial_evaluation.md) for coverage, denominators, known mismatches, and reproduction commands.

Task 6.1 [preliminary validation](financial_validation.md) consumes these drafts through a separate API. Pipeline JSON and execution statuses retain their existing meaning.

## Unified validation handoff

Pass a typed FinancialPipelineResult to validate_financial_results in src.financial.validation.pipeline to validate without opening the PDF again. The validation result retains the original extraction object and provides separate interpretations and review dispositions. The validate_pdfs convenience entry point performs both operations for one report or a batch. See [Unified validation pipeline](financial_validation.md#unified-validation-pipeline) for CLI examples, output and execution semantics.
