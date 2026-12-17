import json
from dataclasses import replace
from pathlib import Path

import pymupdf
import pytest

from src.ingestion import pipeline, table_extractor


def _text(page, text, x, y):
    page.insert_text((x, y), text, fontsize=10)


def _balance(page, *, header=True, units=True, scope="Standalone ", continuation=False):
    title = "Balance Sheet (Contd.)" if continuation else "Balance Sheet as at 31 March 2025"
    _text(page, f"{scope}{title}", 55, 40)
    if units:
        _text(page, "All amounts in INR lakhs", 55, 60)
    if header:
        _text(page, "Particulars", 55, 85)
        _text(page, "31 March 2025", 344, 85)
        _text(page, "31 March 2024", 444, 85)
    for label, current, prior, y in (
        ("Current assets", "12.00", "11.00", 110),
        ("Total assets", "15.00", "14.00", 130),
    ):
        _text(page, label, 55, y)
        _text(page, current, 385, y)
        _text(page, prior, 485, y)


@pytest.fixture
def pdf_path(tmp_path: Path) -> Path:
    path = tmp_path / "report.pdf"
    with pymupdf.open() as doc:
        doc.set_metadata({"title": "Sample financial report"})
        _balance(doc.new_page())
        doc.save(path)
    return path


def test_ingestion_reuses_inputs_and_preserves_geometry_eligibility_and_json(pdf_path, monkeypatch):
    baseline = table_extractor.extract_financial_tables(pdf_path)
    real_load, real_detect, real_extract = (
        pipeline.load_pdf, pipeline.detect_statement_sets, pipeline.extract_detected_tables,
    )
    calls = {}

    def load(path):
        assert "document" not in calls
        calls["document"] = real_load(path)
        return calls["document"]

    def detect(document):
        assert document is calls["document"] and "sets" not in calls
        calls["sets"] = real_detect(document)
        return calls["sets"]

    def extract(document, sets):
        assert document is calls["document"] and sets is calls["sets"]
        return real_extract(document, sets)

    def unexpected(*args):
        pytest.fail("Table extraction must reuse the pipeline inputs")

    monkeypatch.setattr(pipeline, "load_pdf", load)
    monkeypatch.setattr(pipeline, "detect_statement_sets", detect)
    monkeypatch.setattr(pipeline, "extract_detected_tables", extract)
    monkeypatch.setattr(table_extractor, "load_pdf", unexpected)
    monkeypatch.setattr(table_extractor, "detect_statement_sets", unexpected)
    result = pipeline.ingest_document(str(pdf_path))

    assert result.status == "completed" and not result.errors
    assert result.document is calls["document"] and result.statement_sets is calls["sets"]
    assert result.financial_statements == baseline
    assert result.detections[0].scope == "standalone"
    assert result.statement_sets[0].evidence[0].page_number == 1
    assert result.statement_sets[0].statement_set_key == "set-0001"
    assert result.detections[0].statement_set_key == "set-0001"
    assert result.financial_statements[0].statement_set_key == "set-0001"
    cell = result.financial_statements[0].blocks[0].rows[0].cells[1]
    assert cell.raw_text == "12.00" and cell.eligibility.eligible
    with pymupdf.open(pdf_path) as doc:
        assert (pymupdf.Rect(cell.bbox) & doc[0].search_for(cell.raw_text)[0]).get_area() > 0

    payload = json.loads(json.dumps(result.to_dict()))
    assert payload["document_id"] == result.document.file_id
    assert payload["document"]["metadata"]["title"] == "Sample financial report"
    assert "Total assets" in payload["document"]["pages"][0]["text"]
    assert payload["document"]["pages"][0]["page_number"] == 1
    assert not payload["document"]["pages"][0]["needs_ocr"]
    assert payload["statement_sets"][0]["detections"][0]["statement_set_key"] == "set-0001"
    assert payload["financial_statements"][0]["statement_set_key"] == "set-0001"
    metrics = result.metrics
    assert metrics.pages_loaded == metrics.statement_page_detections == metrics.detected_statement_pages == 1
    assert metrics.primary_statement_pages == metrics.primary_pages_with_extracted_blocks == 1
    assert metrics.statement_sets_detected == metrics.financial_statements_extracted == metrics.table_blocks_extracted == 1
    assert metrics.eligible_values == metrics.value_cell_status_counts["reported"] == 4
    assert metrics.ineligible_values == metrics.warning_count == metrics.error_count == 0
    assert all(stage.status == "completed" and stage.elapsed_seconds >= 0 for stage in result.stages)
    assert metrics.total_seconds >= sum(stage.elapsed_seconds for stage in result.stages)


@pytest.mark.parametrize(("create", "code"), [(False, "missing_source"), (True, "invalid_pdf")])
def test_invalid_and_missing_inputs(tmp_path, create, code):
    path = tmp_path / "invalid.pdf"
    if create:
        path.write_bytes(b"not a valid PDF")
    result = pipeline.ingest_document(path)
    assert result.status == "failed" and result.document_id is None
    assert [stage.status for stage in result.stages] == ["failed", "skipped", "skipped"]
    assert result.errors[0].code == code and str(path) in result.errors[0].message
    assert result.metrics.pages_loaded == result.metrics.table_blocks_extracted == 0


@pytest.mark.parametrize("notes_only", [False, True])
def test_no_primary_statements_retains_text_and_skips_extraction(tmp_path, notes_only):
    path = tmp_path / "no-tables.pdf"
    with pymupdf.open() as doc:
        page = doc.new_page()
        if notes_only:
            _text(page, "Notes to the financial statements", 55, 40)
            _text(page, "Note 1 Accounting policies", 55, 60)
        else:
            _text(page, "Annual company overview", 55, 40)
        doc.save(path)
    result = pipeline.ingest_document(path)
    assert result.status == "no_statements"
    assert result.page_count == 1
    assert len(result.detections) == int(notes_only)
    assert result.stages[-1].reason == "no_primary_statement_detections"
    assert not result.financial_statements and not result.errors


def test_warnings_do_not_change_eligibility_or_count_scope_copies(tmp_path):
    path = tmp_path / "units.pdf"
    with pymupdf.open() as doc:
        page = doc.new_page()
        _balance(page, units=False, scope="")
        doc.new_page()
        doc.save(path)
    result = pipeline.ingest_document(path)
    assert result.status == "completed_with_warnings"
    assert result.stages[0].status == result.stages[2].status == "completed_with_warnings"
    assert result.metrics.warning_counts["page"] == result.metrics.warning_counts["block"] == 1
    assert result.metrics.warning_counts["statement_set"] == 1
    assert result.metrics.warning_counts["detection"] == result.metrics.warning_counts["statement"] == 0
    assert result.metrics.warning_count == 3
    cell = result.financial_statements[0].blocks[0].rows[0].cells[-1]
    assert cell.eligibility.eligible
    assert cell.eligibility.review_indicators == ("unknown_reporting_scope", "unresolved_currency_or_units")


@pytest.mark.parametrize("stage", ["statement_detection", "table_extraction"])
def test_stage_exceptions_preserve_successful_outputs(pdf_path, monkeypatch, stage):
    def failure(*args):
        raise RuntimeError("Parser could not interpret the page")

    monkeypatch.setattr(pipeline, {
        "statement_detection": "detect_statement_sets", "table_extraction": "extract_detected_tables",
    }[stage], failure)
    result = pipeline.ingest_document(pdf_path)
    assert result.status == "partial" and result.document is not None
    assert bool(result.statement_sets) == (stage == "table_extraction")
    assert not result.financial_statements and result.metrics.table_blocks_extracted == 0
    assert (result.errors[0].stage, result.errors[0].exception_type) == (stage, "RuntimeError")
    assert "interpret" in result.errors[0].message


def test_failed_table_blocks_are_partial_with_page_evidence(tmp_path):
    path = tmp_path / "incomplete-tables.pdf"
    with pymupdf.open() as doc:
        _balance(doc.new_page())
        page = doc.new_page()
        _text(page, "Standalone Balance Sheet (Contd.)", 55, 40)
        _text(page, "Total assets", 55, 110)
        _text(page, "12.50", 400, 110)
        doc.save(path)
    result = pipeline.ingest_document(path)
    assert result.status == result.stages[-1].status == "partial"
    assert result.metrics.table_blocks_extracted == result.metrics.failed_table_blocks == 1
    assert result.metrics.error_count == 1
    assert result.errors[0].page_number == 2 and result.errors[0].block_id
    failed = [b for s in result.financial_statements for b in s.blocks if b.method == "failed"][0]
    assert any(word.raw_text == "12.50" for word in failed.raw_words)


def test_cli_json_and_failed_exit_code(tmp_path, monkeypatch, capsys):
    monkeypatch.setattr(pipeline.sys, "argv", ["pipeline", str(tmp_path / "missing.pdf")])
    assert pipeline.main() == 1
    captured = capsys.readouterr()
    assert json.loads(captured.out)["status"] == "failed"
    assert "1 errors" in captured.err


def test_missing_table_output_is_a_partial_ingestion(pdf_path, monkeypatch):
    monkeypatch.setattr(pipeline, "extract_detected_tables", lambda *args: ())
    result = pipeline.ingest_document(pdf_path)
    assert result.status == "partial"
    assert result.stages[-1].status == "failed"
    assert result.errors[0].code == "missing_table_output"
    assert result.errors[0].page_number == 1


@pytest.mark.parametrize("second_scope", ["Standalone", "Consolidated"])
def test_same_period_and_type_sets_keep_distinct_owners(tmp_path, second_scope):
    path = tmp_path / "two-sets.pdf"
    with pymupdf.open() as doc:
        _balance(doc.new_page())
        _text(doc.new_page(), f"{second_scope} Financial Statements", 55, 40)
        _balance(doc.new_page(), scope=f"{second_scope} ")
        _balance(doc.new_page(), scope="", continuation=True)
        doc.save(path)

    result = pipeline.ingest_document(path)
    groups = result.statement_sets
    statements = result.financial_statements
    assert [g.statement_set_key for g in groups] == ["set-0001", "set-0002"]
    assert [s.statement_set_key for s in statements] == ["set-0001", "set-0002"]
    assert [s.reporting_scope for s in statements] == ["standalone", second_scope.lower()]
    assert {s.period_end for s in statements} == {"2025-03-31"}
    assert {s.statement_type for s in statements} == {"balance_sheet"}
    assert statements[1].continuations == ((3, 4),)
    assert all(hit.statement_set_key == group.statement_set_key
               for group in groups for hit in group.detections)
    assert not result.errors


@pytest.mark.parametrize(("invalid", "message"), [
    ("legacy", "Missing statement_set_key"),
    ("duplicate", "Duplicate statement_set_key"),
    ("missing_hit", "has statement_set_key None"),
    ("mismatched_hit", "is nested in"),
])
def test_precomputed_association_errors_are_explicit(pdf_path, monkeypatch, invalid, message):
    loaded = pipeline.load_pdf(pdf_path)
    (group,) = pipeline.detect_statement_sets(loaded)
    (hit,) = group.detections
    sets = {
        "legacy": (replace(group, statement_set_key=None),),
        "duplicate": (group, group),
        "missing_hit": (replace(group, detections=(replace(hit, statement_set_key=None),)),),
        "mismatched_hit": (replace(group, detections=(replace(hit, statement_set_key="set-0020"),)),),
    }[invalid]
    with pytest.raises(table_extractor.StatementSetAssociationError, match=message):
        table_extractor.extract_detected_tables(loaded, sets)
    monkeypatch.setattr(pipeline, "detect_statement_sets", lambda document: sets)
    result = pipeline.ingest_document(pdf_path)
    assert result.status == "partial" and result.errors[0].code == "invalid_statement_set_association"
    assert result.statement_sets == sets and not result.financial_statements


def test_legacy_json_remains_readable_without_fabricating_ownership(pdf_path):
    payload = json.loads(json.dumps(pipeline.ingest_document(pdf_path).to_dict()))
    for group in payload["statement_sets"]:
        del group["statement_set_key"]
        for hit in group["detections"]:
            del hit["statement_set_key"]
    for statement in payload["financial_statements"]:
        del statement["statement_set_key"]
    # Legacy readers can still consume the JSON as evidence. Extraction requires new keyed input.
    legacy = json.loads(json.dumps(payload))
    assert "statement_set_key" not in legacy["statement_sets"][0]
    assert "statement_set_key" not in legacy["financial_statements"][0]
