import json
from dataclasses import replace
from decimal import Decimal

import pymupdf
import pytest

from src.financial import pipeline
from src.financial.evaluation import SourceAnnotation, evaluate_financial_result
from src.financial.record_extractor import extract_financial_records
from src.ingestion.pipeline import ProcessingError, ingest_document
from src.ingestion.table_extractor import ValueEligibility


@pytest.fixture
def pdf(tmp_path):
    path = tmp_path / "report.pdf"
    with pymupdf.open() as document:
        document.set_metadata({"title": "Synthetic financial report"})
        page = document.new_page()
        for text, x, y in (
            ("Balance Sheet as at 31 March 2025", 55, 40),
            ("Particulars", 55, 85),
            ("31 March 2025", 344, 85), ("31 March 2024", 444, 85),
            ("Current assets", 55, 110),
            ("Cash and cash equivalents", 55, 130), ("12.3400", 385, 130), ("11.0000", 485, 130),
            ("Total assets", 55, 150), ("15.3400", 385, 150), ("14.0000", 485, 150),
        ):
            page.insert_text((x, y), text, fontsize=10)
        document.save(path)
    return path


def test_end_to_end_calls_each_component_once_and_preserves_payload(pdf, monkeypatch):
    calls = []

    def load(path):
        ingestion = ingest_document(path)
        calls.append(ingestion)
        return ingestion

    def assemble(ingestion):
        assert ingestion is calls[0]
        result = extract_financial_records(ingestion)
        calls.append(result)
        return result

    monkeypatch.setattr(pipeline, "ingest_document", load)
    monkeypatch.setattr(pipeline, "extract_financial_records", assemble)
    result = pipeline.extract_financial_document(str(pdf))

    assert len(calls) == 2
    assert result.ingestion is calls[0] and result.financial is calls[1]
    assert result.status == "completed_with_warnings" and result.financial_stage.status == "completed"
    assert result.metrics.pages_loaded == result.metrics.statements_extracted == result.metrics.table_blocks_extracted == 1
    assert result.metrics.total_seconds >= result.metrics.ingestion_seconds + result.metrics.financial_extraction_seconds
    assert not result.metrics.ingestion_reused and result.metrics.error_count == 0
    assert result.financial_counts.source_slots == 6
    assert result.financial_counts.eligible_slots == result.financial_counts.assembled == 4
    assert result.financial_counts.excluded == 2
    assert result.metrics.ingestion_warning_occurrences == calls[0].metrics.warning_count
    assert result.metrics.observation_review_occurrences == sum(result.financial_counts.review_reasons.values())
    assert result.metrics.observations_requiring_review == 4
    observation = result.observations[0]
    cell = result.ingestion.financial_statements[0].blocks[0].rows[1].cells[1]
    assert observation.source.cell is cell and cell.eligibility.eligible
    assert observation.value.reported_amount.as_tuple() == Decimal("12.3400").as_tuple()
    assert observation.reporting_scope == "unknown" and "unknown_reporting_scope" in observation.review_reasons

    payload = json.loads(json.dumps(result.to_dict(), allow_nan=False))
    assert payload["schema_version"] == 1 and payload["document_id"] == result.document_id
    assert payload["ingestion"] == json.loads(json.dumps(result.ingestion.to_dict()))
    record = payload["financial"]["records"][0]
    serialized = record["observation"]
    assert serialized["source"]["cell"]["bbox"] == list(cell.bbox)
    assert serialized["source"]["cell"]["raw_text"] == "12.3400"
    assert serialized["source"]["statement_set_key"] == "set-0001"
    assert serialized["period"]["end"] == "2025-03-31"
    assert serialized["period"]["kind"] == "instant"
    assert serialized["value"]["reported_amount"] == record["parsing"]["amount"] == "12.3400"
    assert serialized["value"]["reported_scale"] == 4
    assert serialized["value"]["metric_kind"] == "monetary"
    assert serialized["value"]["currency_code"] is None and serialized["value"]["normalized_amount"] is None
    assert record["mapping"]["canonical_account"]["code"] == "cash_and_cash_equivalents"
    assert record["period"]["evidence"]["column_header"]["bbox"]
    assert result.financial_counts.approved == 0
    with pytest.raises(ValueError, match="Cannot approve"):
        replace(observation, review_status="approved")


def test_reused_ingestion_has_no_new_ingestion_time(pdf, monkeypatch):
    snapshot = ingest_document(pdf)
    def unexpected(*args):
        pytest.fail("Reuse must not invoke ingestion")
    monkeypatch.setattr(pipeline, "ingest_document", unexpected)
    result = pipeline.extract_from_ingestion(snapshot)
    assert result.ingestion is snapshot
    assert result.metrics.ingestion_reused and result.metrics.ingestion_seconds == 0
    assert result.metrics.total_seconds >= result.metrics.financial_extraction_seconds
    assert result.financial == extract_financial_records(snapshot)


def test_no_eligible_cells_preserves_exclusions(pdf):
    snapshot = ingest_document(pdf)
    stmt = snapshot.financial_statements[0]
    block = stmt.blocks[0]
    rows = tuple(replace(row, cells=tuple(
        replace(cell, eligibility=ValueEligibility(False, ("unresolved_column_identity",), ()))
        if cell.eligibility is not None else cell for cell in row.cells
    )) for row in block.rows)
    altered = replace(
        snapshot,
        financial_statements=(replace(stmt, blocks=(replace(block, rows=rows),)),),
        metrics=replace(snapshot.metrics, eligible_values=0, ineligible_values=6),
    )
    result = pipeline.extract_from_ingestion(altered)
    assert result.status == "no_eligible_cells" and result.financial_stage.status == "completed"
    assert result.financial_counts.excluded == 6 and result.financial_counts.assembled == 0
    assert not result.observations and result.metrics.error_count == 0


def test_no_detected_statements_skips_assembly(tmp_path, monkeypatch):
    path = tmp_path / "overview.pdf"
    with pymupdf.open() as doc:
        doc.new_page().insert_text((55, 40), "Annual business overview")
        doc.save(path)
    def unexpected(*args):
        pytest.fail("Table extraction should be skipped")
    monkeypatch.setattr(pipeline, "extract_financial_records", unexpected)
    result = pipeline.extract_financial_document(path)
    assert result.status == "no_statements"
    assert result.ingestion.page_count == 1 and result.financial is None
    assert result.financial_stage.reason == "no_primary_statements"


def test_failed_ingestion_preserves_upstream_error(tmp_path):
    result = pipeline.extract_financial_document(tmp_path / "missing.pdf")
    assert result.status == "ingestion_failed" and result.financial_stage.status == "skipped"
    assert result.ingestion.errors[0].code == "missing_source"
    assert result.metrics.ingestion_error_count == result.metrics.error_count == 1
    assert not result.pipeline_errors


def test_unreturned_ingestion_exception_is_reported(pdf, monkeypatch):
    def fail(*args):
        raise RuntimeError("ingestion process stopped")
    monkeypatch.setattr(pipeline, "ingest_document", fail)
    result = pipeline.extract_financial_document(pdf)
    assert result.status == "ingestion_failed" and result.ingestion is None
    assert result.pipeline_errors[0].exception_type == "RuntimeError"
    assert result.metrics.pipeline_error_count == 1


def test_financial_stage_exception_retains_valid_ingestion(pdf, monkeypatch):
    snapshot = ingest_document(pdf)
    def fail(*args):
        raise RuntimeError("could not assemble records")
    monkeypatch.setattr(pipeline, "extract_financial_records", fail)
    result = pipeline.extract_from_ingestion(snapshot)
    assert result.status == "financial_extraction_failed" and result.financial is None
    assert result.ingestion is snapshot
    assert result.pipeline_errors[0].stage == "financial_extraction"
    assert result.metrics.error_count == 1 and result.metrics.assembly_error_count == 0


def test_partial_ingestion_has_precedence_over_successful_reviewable_drafts(pdf):
    snapshot = ingest_document(pdf)
    partial = replace(snapshot, status="partial", errors=(
        ProcessingError("table_extraction", "missing_table_output", "No table on another page."),
    ))
    result = pipeline.extract_from_ingestion(partial)
    assert result.status == "partial" and result.financial_stage.status == "completed"
    assert result.financial_counts.assembled == 4 and result.metrics.error_count == 1
    skipped = pipeline.extract_from_ingestion(replace(partial, financial_statements=()))
    assert skipped.status == "partial" and skipped.financial_stage.reason == "no_usable_table_evidence"


def test_partial_assembly_preserves_invalid_source_cell_and_other_drafts(pdf):
    snapshot = ingest_document(pdf)
    stmt = snapshot.financial_statements[0]
    block = stmt.blocks[0]
    row = block.rows[1]
    bad = replace(row.cells[1], bbox=(10, 10, 4, 12))
    amended = replace(row, cells=(row.cells[0], bad, *row.cells[2:]))
    amended_block = replace(block, rows=(block.rows[0], amended, *block.rows[2:]))
    result = pipeline.extract_from_ingestion(replace(
        snapshot, financial_statements=(replace(stmt, blocks=(amended_block,)),),
    ))
    assert result.status == result.financial_stage.status == "partial"
    assert result.financial_counts.assembled == 3 and result.financial_counts.assembly_failures == 1
    assert result.metrics.error_count == 1 and not result.pipeline_errors
    failure = result.financial.failures[0]
    assert failure.cell is bad and failure.identity.page_number == 1
    payload = result.to_dict()
    assert payload["financial"]["failures"][0]["identity"]["row_id"] == row.row_id


def test_all_eligible_cells_fail_and_failure_records_are_retained(pdf):
    snapshot = replace(ingest_document(pdf), statement_sets=())
    result = pipeline.extract_from_ingestion(snapshot)
    assert result.status == "financial_extraction_failed"
    assert result.financial_stage.reason == "all_eligible_cells_failed"
    assert result.financial_counts.assembled == 0 and result.metrics.assembly_error_count == 4
    assert len(result.financial.failures) == 4 and result.ingestion is snapshot


def test_inconsistent_accounting_or_approval_at_stage_boundary_is_rejected(pdf, monkeypatch):
    snapshot = ingest_document(pdf)
    extraction = extract_financial_records(snapshot)
    for summary in (replace(extraction.summary, approved=1), replace(extraction.summary, eligible_slots=0)):
        monkeypatch.setattr(pipeline, "extract_financial_records",
                            lambda ingestion: replace(extraction, summary=summary))
        result = pipeline.extract_from_ingestion(snapshot)
        assert result.status == "financial_extraction_failed" and result.financial is None
        assert result.ingestion is snapshot and result.metrics.pipeline_error_count == 1


@pytest.mark.parametrize(("status", "exit_code"), [
    ("completed_with_warnings", 0), ("no_statements", 0), ("no_eligible_cells", 0),
    ("ingestion_failed", 1), ("partial", 3), ("financial_extraction_failed", 5),
])
def test_cli_exit_codes_and_json(pdf, monkeypatch, capsys, status, exit_code):
    result = replace(pipeline.extract_financial_document(pdf), status=status)
    monkeypatch.setattr(pipeline, "extract_financial_document", lambda path: result)
    monkeypatch.setattr(pipeline.sys, "argv", ["financial-pipeline", str(pdf)])
    assert pipeline.main() == exit_code
    streams = capsys.readouterr()
    assert json.loads(streams.out)["status"] == status
    assert streams.err.startswith(status) and "0 approved" in streams.err


def test_cli_save_uses_writer_and_reports_output_errors(pdf, monkeypatch, capsys, tmp_path):
    target = tmp_path / "result.json"
    def save(result, output):
        target.write_text(output, encoding="utf-8")
        return target
    monkeypatch.setattr(pipeline, "_save", save)
    monkeypatch.setattr(pipeline.sys, "argv", ["financial-pipeline", str(pdf), "--save"])
    assert pipeline.main() == 0
    streams = capsys.readouterr()
    assert not streams.out and "Saved " in streams.err
    assert json.loads(target.read_text(encoding="utf-8"))["schema_version"] == 1

    def fail(*args):
        raise OSError("unwritable location")
    monkeypatch.setattr(pipeline, "_save", fail)
    assert pipeline.main() == 4
    assert "unwritable location" in capsys.readouterr().err


def test_source_evaluation_matches_location_before_scoring_and_keeps_denominators(pdf):
    result = pipeline.extract_financial_document(pdf)
    with pymupdf.open(pdf) as document:
        anchor_box = document[0].search_for("12.3400")[0]
    anchor = ((anchor_box.x0 + anchor_box.x1) / 2, (anchor_box.y0 + anchor_box.y1) / 2)
    reference = SourceAnnotation(
        "observed", result.document_id, 1, anchor, True,
        {"amount": "14.0000", "reported_scale": 4, "period_start": None}, "Synthetic PDF cell",
    )
    missing = replace(reference, annotation_id="missing", anchor=(0, 0), expected={"amount": "1.00"})
    report = evaluate_financial_result(result, (reference, missing))
    assert report["coverage"]["matched_observations"] == 1
    assert report["coverage"]["missing_observations"] == 1
    assert report["metrics"]["amount"] == {
        "annotated": 2, "compared": 1, "agreed": 0, "disagreed": 1, "not_compared": 1,
    }
    assert report["metrics"]["reported_scale"]["agreed"] == 1
    assert report["metrics"]["period_start"]["agreed"] == 1
    assert report["consistency_checks"]["eligible_slots_assembled"] == 4


def test_excluded_anchor_flags_unexpected_observation_without_claiming_full_scope(pdf):
    result = pipeline.extract_financial_document(pdf)
    with pymupdf.open(pdf) as document:
        box = document[0].search_for("12.3400")[0]
    anchor = ((box.x0 + box.x1) / 2, (box.y0 + box.y1) / 2)
    reference = SourceAnnotation(
        "excluded", result.document_id, 1, anchor, False, {"eligible": False}, "Synthetic PDF cell",
    )
    report = evaluate_financial_result(result, (reference,))
    assert report["coverage"]["unexpected_observations_at_anchors"] == 1
    assert report["metrics"]["eligible"]["disagreed"] == 1
    with pytest.raises(ValueError, match="unique"):
        evaluate_financial_result(result, (reference, replace(reference, annotation_id="duplicate-anchor")))
    overlapping = replace(reference, annotation_id="inside-same-cell", anchor=(anchor[0] + 0.1, anchor[1]))
    collision = evaluate_financial_result(result, (reference, overlapping))
    assert collision["coverage"]["ambiguous_source_slots"] == 2
    assert collision["metrics"]["eligible"]["not_compared"] == 2
    with pytest.raises(ValueError, match="evaluated document"):
        evaluate_financial_result(result, (replace(reference, document_id="unrelated"),))


@pytest.mark.parametrize("amount", [1.25, "NaN", "unreadable"])
def test_benchmark_requires_finite_decimal_strings(amount):
    with pytest.raises(ValueError, match="finite Decimal"):
        SourceAnnotation("id", "doc", 1, (1, 2), True, {"amount": amount}, "Source")
