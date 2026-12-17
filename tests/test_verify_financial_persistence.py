"""Offline admission, count and fixture checks for the rollback-only financial command."""

from unittest.mock import Mock
from uuid import uuid4

import pytest

from src.database import verify_financial_persistence as verify
from src.database.financial_graph import ValidationCapture
from src.database.financial_persistence import _prepare
from src.database.financial_records import _project_drafts
from src.database.models import FinancialExtractionRun
from src.database.validation_persistence import ValidationRequest
from src.database.verify_ingestion_persistence import _BaselineCounts
from src.financial.pipeline import extract_from_ingestion
from src.financial.validation.pipeline import DocumentEvidence, ValidationInputs, validate_financial_results
from test_financial_persistence import sealed_fixture


def test_both_flags_are_independent_and_required_before_admission(monkeypatch):
    load = Mock()
    monkeypatch.setattr(verify, "load_migration_sandbox", load)
    with pytest.raises(SystemExit) as error:
        verify.main(["--allow-moldtek-report-registration"])
    assert error.value.code == 2
    load.assert_not_called()


@pytest.mark.parametrize("report_mode", [False, True])
def test_dispatch_reuses_target_and_final_artifact_checks(monkeypatch, report_mode, capsys):
    sandbox, root, storage = object(), object(), object()
    reports = [("report-path", {})]
    monkeypatch.setattr(verify, "load_migration_sandbox", lambda: sandbox)
    monkeypatch.setattr(verify, "_fixture_storage", lambda: (root, storage))
    check, synthetic, moldtek, artifacts = Mock(), Mock(), Mock(), Mock()
    report_loader = Mock(return_value=reports)
    monkeypatch.setattr(verify, "_check_target", check)
    monkeypatch.setattr(verify, "_read_report_inputs", report_loader)
    monkeypatch.setattr(verify, "_synthetic", synthetic)
    monkeypatch.setattr(verify, "_moldtek", moldtek)
    monkeypatch.setattr(verify, "_verify_artifacts", artifacts)

    def rollback(target, path, adapter, exercise, confirm):
        assert (target, path, adapter) == (sandbox, root, storage)
        retained = exercise("sandbox connection", storage)
        confirm(root, storage, retained)
        if report_mode:
            moldtek.assert_called_once_with("sandbox connection", storage, reports, retained)
            synthetic.assert_not_called()
        else:
            synthetic.assert_called_once_with("sandbox connection", storage, retained)
            moldtek.assert_not_called()

    monkeypatch.setattr(verify, "_run_rollback", rollback)
    args = ["--allow-rollback-fixture-writes"]
    if report_mode:
        args.append("--allow-moldtek-report-registration")
    assert verify.main(args) == 0
    check.assert_called_once_with(sandbox, committed=False)
    assert report_loader.call_count == int(report_mode)
    artifacts.assert_called_once_with(root, storage, {}, empty_staging=True)
    assert "all 18 application tables are empty" in capsys.readouterr().out


def test_failure_still_requests_final_artifact_checks(monkeypatch, capsys):
    monkeypatch.setattr(verify, "load_migration_sandbox", lambda: object())
    monkeypatch.setattr(verify, "_check_target", Mock())
    monkeypatch.setattr(verify, "_fixture_storage", lambda: ("root", "storage"))
    artifacts = Mock()
    monkeypatch.setattr(verify, "_verify_artifacts", artifacts)

    def exercise(connection, storage, retained):
        retained["verified-key"] = "identity"
        raise verify.VerificationError("late fixture error")

    def rollback(sandbox, root, storage, run, confirm):
        confirm(root, storage, run("connection", storage))

    monkeypatch.setattr(verify, "_synthetic", exercise)
    monkeypatch.setattr(verify, "_run_rollback", rollback)
    assert verify.main(["--allow-rollback-fixture-writes"]) == 1
    artifacts.assert_called_once_with("root", "storage", {"verified-key": "identity"}, empty_staging=True)
    captured = capsys.readouterr()
    assert "late fixture error" in captured.err and not captured.out


def test_moldtek_inventory_and_eligibility_labels():
    counts = _BaselineCounts(400, 2, 8, 20, 1018, 404, 614, 472, 1490, 105, 333, 95)
    assert verify._eligibility_summary(counts) == (
        "1490 cells (1018 value slots: 404 eligible, 614 ineligible; 472 label and note cells)"
    )
    with pytest.raises(verify.VerificationError):
        verify._eligibility_summary(counts._replace(eligible=1018, ineligible=404))
    inventory = verify._moldtek_inventory(counts)
    assert (inventory["financial_records"], inventory["validation_runs"], inventory["validation_run_inputs"],
            inventory["validation_results"], inventory["validation_result_records"]) == (404, 2, 4, 1750, 3558)


def test_real_synthetic_pdf_supplies_a_legitimate_changed_interpretation(tmp_path):
    from src.database.financial_persistence import FinancialExtractionRequest

    pdf = tmp_path / "finance.pdf"
    pdf.write_bytes(verify._synthetic_pdf())
    source, graph = sealed_fixture(pdf)
    assembled = extract_from_ingestion(source, ingestion_run_id=graph.run.id)
    request = FinancialExtractionRequest(uuid4(), graph.run.id, graph.run.source_locator, None, "fixture", {})
    extraction, _, _ = _prepare(request, assembled, graph)
    drafts = _project_drafts(FinancialExtractionRun(id=9, **extraction), graph)
    baseline = validate_financial_results((assembled,))
    capture = ValidationCapture(ValidationRequest(uuid4(), (), {}), baseline, ())
    cell, other = verify._synthetic_cells(capture, drafts)
    assert cell != other and cell in {item.cell_id for item in drafts.values()}
    override = ValidationInputs(documents={assembled.document_id: DocumentEvidence(currency_units=())})
    changed = validate_financial_results((assembled,), evidence=override)
    before = {row.target: row.review.interpretation.value for row in baseline.observations}
    after = {row.target: row.review.interpretation.value for row in changed.observations}
    assert sum(value.normalized_amount is not None for value in before.values()) == 2
    assert all(value.normalized_amount is None and value.reported_amount == before[target].reported_amount
               for target, value in after.items())


def test_producer_rejections_target_existing_constraints(monkeypatch):
    checker = Mock()
    monkeypatch.setattr(verify, "verify_rejection", checker)
    verify._reject_producers("connection", verify.FinancialRecord(id=10), other_cell=20, other_extraction=30)
    cases = [call.args[1] for call in checker.call_args_list]
    assert all(case.sqlstate == "23503" for case in cases)
    assert [case.constraint for case in cases] == [
        "fk_financial_records_producer_input",
        ("fk_financial_records_producer_input", "fk_financial_records_producer_result"),
        "fk_financial_records_producer_result",
        "fk_financial_records_producer_result",
    ]
    assert [next(iter(case.statement.compile().params.values())) for case in cases] == [30, 999, 999, 20]
