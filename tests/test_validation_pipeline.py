"""Integration coverage for the runtime workflow and its failure boundaries."""

import json
from dataclasses import replace

import pymupdf
import pytest

from test_financial_pipeline import pdf  # Reuse the source-backed extraction fixture.
from src.financial.pipeline import extract_financial_document
from src.financial.validation import pipeline
from src.financial.validation.currency_units import UnitDeclaration, observation_target
from src.financial.validation.entity_scope import EntityScopeEvidence
from src.financial.validation.models import ValidationEvidence, ValidationTarget


def supplied_units(doc):
    target = ValidationTarget(doc.document_id, doc.ingestion.statement_sets[0].statement_set_key)
    proof = ValidationEvidence(target, "currency_units", "explicit_source", "test_legend", "INR lakhs", 1)
    return (UnitDeclaration(proof, "statement_set"),)


def supplied_identity(doc, scope):
    target = ValidationTarget(doc.document_id, doc.ingestion.statement_sets[0].statement_set_key)
    document = ValidationTarget(doc.document_id)
    cin = "L12345XX1999PLC123456"
    evidence = (
        EntityScopeEvidence(ValidationEvidence(document, "issuer", "explicit_source", "test_registry",
                                               "Example Limited", 1), "Example Limited", cin),
        EntityScopeEvidence(ValidationEvidence(target, "scope", "explicit_source", "test_heading",
                                               scope, 1), "Example Limited", scope=scope),
    )
    return pipeline.DocumentEvidence(currency_units=supplied_units(doc), entity_scope=evidence)


def test_reused_extraction_is_immutable_and_serialization_is_exact(pdf, monkeypatch):
    doc = extract_financial_document(pdf)
    snapshot = doc.to_dict()
    monkeypatch.setattr(pipeline, "extract_financial_document", lambda path: pytest.fail("unexpected extraction"))
    inputs = pipeline.ValidationInputs(documents={doc.document_id: pipeline.DocumentEvidence(currency_units=supplied_units(doc))})
    result = pipeline.validate_financial_results((doc,), evidence=inputs)
    assert result.status == "completed_with_unresolved" and result.comparison_status == "single_document"
    assert result.documents[0] is doc and result.metrics.ingestion_seconds == result.metrics.extraction_seconds == 0
    assert result.metrics.normalized == result.metrics.observations_reviewed == 4
    assert result.metrics.exclusions == 2 and result.metrics.approved == 0
    assert result.metrics.readiness_blockers["review.company_binding:unverified"] == 4
    assert result.metrics.validation_blockers["account.context"] == 4
    assert len(result.metrics.validation_outcomes) > 1
    assert doc.to_dict() == snapshot
    payload = json.loads(json.dumps(result.to_dict(), allow_nan=False))
    assert payload["schema_version"] == 1
    row = payload["observations"][0]
    assert row["normalization"]["value"]["reported_amount"] == "12.3400"
    assert row["normalization"]["value"]["normalized_amount"] == "1234000.0000"
    assert row["normalization"]["trace"]["factor"] == "100000"
    assert row["target"] == row["review"]["target"] and "original" not in row["review"]
    assert [item.name for item in result.stages] == list(pipeline._STAGES)
    assert all(item.status == "completed" for item in result.stages)
    assert result.observations == pipeline.validate_financial_results((doc,), evidence=inputs).observations


def test_multiple_reports_keep_scope_isolation_and_comparative_disagreement(pdf, tmp_path):
    changed = tmp_path / "second.pdf"
    with pymupdf.open(pdf) as document:
        page = document[0]
        rect = page.search_for("12.3400")[0]
        page.add_redact_annot(rect)
        page.apply_redactions()
        page.insert_text((385, 130), "13.3400", fontsize=10)
        document.save(changed)
    first, second = extract_financial_document(pdf), extract_financial_document(changed)
    for scope, expected in (("standalone", 1), ("consolidated", 0)):
        inputs = pipeline.ValidationInputs(documents={
            first.document_id: supplied_identity(first, "standalone"),
            second.document_id: supplied_identity(second, scope),
        })
        result = pipeline.validate_financial_results((first, second), evidence=inputs)
        assert result.comparison_status == "multi_document"
        assert result.metrics.observations == 8 and result.metrics.comparative_discrepancies == expected
        assert result.metrics.comparative_pairs == (4 if expected else 0)
        assert sum(bool(row.review.use_restrictions) for row in result.observations) == 2 * expected
        assert result.reconciliations and result.metrics.approved == 0


def test_stage_failure_retains_earlier_results_and_skips_dependents(pdf, monkeypatch):
    doc = extract_financial_document(pdf)
    inputs = pipeline.ValidationInputs(documents={doc.document_id: pipeline.DocumentEvidence(currency_units=supplied_units(doc))})

    def failed(*args, **kwargs):
        raise RuntimeError("synthetic reconciliation failure")

    monkeypatch.setattr(pipeline, "reconcile", failed)
    result = pipeline.validate_financial_results((doc,), evidence=inputs)
    assert result.status == "partial"
    assert result.errors[0].stage == "reconciliation"
    assert result.comparatives is not None and result.reconciliations is None
    assert all(row.normalization.trace and row.review is None for row in result.observations)
    assert [stage.status for stage in result.stages[-3:]] == ["failed", "skipped", "skipped"]
    assert result.metrics.observations_reviewed == result.metrics.approved == 0


def test_integrity_rejects_substituted_source_without_running_validation(pdf):
    doc = extract_financial_document(pdf)
    original = doc.financial.records[0]
    bad_cell = replace(original.observation.source.cell, raw_text="99.00")
    bad = replace(original, observation=replace(original.observation,
                                                source=replace(original.observation.source, cell=bad_cell)))
    altered = replace(doc, financial=replace(doc.financial, records=(bad, *doc.financial.records[1:])))
    result = pipeline.validate_financial_results((altered,))
    assert result.status == "validation_failed" and not result.observations
    assert result.errors[0].stage == "source_integrity"
    assert result.documents == (altered,)


def test_missing_report_yields_partial_batch_and_cli_exit_codes(pdf, tmp_path, capsys):
    missing = tmp_path / "missing.pdf"
    result = pipeline.validate_pdfs((pdf, missing))
    assert result.status == "partial" and result.metrics.documents_received == 2
    assert result.metrics.observations == 4
    assert all("pipeline.partial_execution" in row.review.blockers for row in result.observations)
    assert pipeline.main([str(missing)]) == 1
    assert json.loads(capsys.readouterr().out)["status"] == "financial_extraction_failed"
    assert pipeline.main([str(pdf)]) == 0
    report = capsys.readouterr()
    assert json.loads(report.out)["status"] == "completed_with_unresolved"
    assert "0 approved" in report.err


def test_no_observations_has_a_distinct_successful_status(tmp_path):
    path = tmp_path / "front.pdf"
    with pymupdf.open() as doc:
        doc.new_page().insert_text((50, 50), "Annual report")
        doc.save(path)
    result = pipeline.validate_pdfs((path,))
    assert result.status == "no_observations" and not result.errors
    assert result.stages[0].status == "completed"
    assert all(stage.status == "skipped" for stage in result.stages[1:])


def test_cli_save_writes_versioned_payload_and_reports_writer_error(pdf, tmp_path, monkeypatch, capsys):
    target = tmp_path / "saved.json"

    def save(result, payload):
        target.write_text(payload, encoding="utf-8")
        return target

    monkeypatch.setattr(pipeline, "_save", save)
    assert pipeline.main([str(pdf), "--save"]) == 0
    assert json.loads(target.read_text(encoding="utf-8"))["schema_version"] == 1
    assert "Saved" in capsys.readouterr().err

    def unavailable(result, payload):
        raise OSError("output directory unavailable")

    monkeypatch.setattr(pipeline, "_save", unavailable)
    assert pipeline.main([str(pdf), "--save"]) == 4
