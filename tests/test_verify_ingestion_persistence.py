"""Offline checks of ingestion verification admission and expected outcomes."""

from types import SimpleNamespace
from unittest.mock import Mock

import pytest

from src.database import verify_ingestion_persistence as harness
from src.database.ingestion_runs import IngestionSnapshotConflict

FLAG = "--allow-rollback-fixture-writes"
REPORTS = "--allow-moldtek-report-registration"


@pytest.mark.parametrize("args", [[], [REPORTS], ["--allow-rollback"]])
def test_requires_explicit_rollback_authorization(monkeypatch, args):
    load = Mock()
    monkeypatch.setattr(harness, "load_migration_sandbox", load)
    with pytest.raises(SystemExit, match="2"):
        harness.main(args)
    load.assert_not_called()


@pytest.mark.parametrize(("port", "allow_reports"), [(55434, True), (55433, False), (55433, True)])
def test_sandbox_admission_precedes_report_selection_and_rollback(monkeypatch, port, allow_reports):
    sandbox = SimpleNamespace(port=port, run_id="651294fc74254526ba2d491ec7212690")
    reports = Mock(return_value=[("test fixture", {})])
    synthetic, moldtek = Mock(), Mock()
    rollback = Mock(side_effect=lambda _sandbox, _root, storage, exercise, _verify: exercise(Mock(), storage))
    monkeypatch.setattr(harness, "load_migration_sandbox", lambda: sandbox)
    monkeypatch.setattr(harness, "_fixture_storage", lambda: (Mock(), Mock()))
    monkeypatch.setattr(harness, "_read_report_inputs", reports)
    monkeypatch.setattr(harness, "_synthetic", synthetic)
    monkeypatch.setattr(harness, "_moldtek", moldtek)
    monkeypatch.setattr(harness, "_run_rollback", rollback)
    assert harness.main([FLAG, REPORTS] if allow_reports else [FLAG]) == (1 if port == 55434 else 0)
    if port == 55434:
        reports.assert_not_called()
        rollback.assert_not_called()
    elif allow_reports:
        reports.assert_called_once()
        moldtek.assert_called_once()
        synthetic.assert_not_called()
    else:
        synthetic.assert_called_once()
        reports.assert_not_called()
        moldtek.assert_not_called()


def test_baseline_count_check_uses_saved_detections_rows_and_columns(monkeypatch):
    saved = [{"statement_sets": [{"detections": [1, 2, 3]}],
              "financial_statements": [{"blocks": [{"rows": [1], "columns": [1, 2]}]}]}]
    graph = Mock()
    counts = Mock(return_value=(*harness._BASELINE, 3, 1, 2))
    monkeypatch.setattr(harness, "_counts", counts)
    assert harness._verify_baseline_counts([graph], saved)[-3:] == (3, 1, 2)
    counts.return_value = (*harness._BASELINE, 2, 1, 2)
    with pytest.raises(harness.VerificationError, match="counts differ"):
        harness._verify_baseline_counts([graph], saved)


def test_moldtek_summary_labels_match_verified_cell_categories(monkeypatch, tmp_path, capsys):
    graphs, reports, registrations = [], [], []
    for index, counts in enumerate(((198, 567, 205, 244, 52, 174, 48), (202, 451, 199, 228, 53, 159, 47))):
        pages, values, eligible, structural, detections, rows, columns = counts
        graph = SimpleNamespace(
            pages=range(pages), statement_sets=[None], statements=range(4), blocks=range(10),
            detections=range(detections), rows=range(rows),
            columns=[SimpleNamespace(id=1, role="value"), SimpleNamespace(id=2, role="label")]
                    + [SimpleNamespace(id=i, role="note") for i in range(3, columns + 1)],
            cells=[SimpleNamespace(column_id=1, eligible=i < eligible) for i in range(values)]
                  + [SimpleNamespace(column_id=2, eligible=None) for _ in range(structural)],
        )
        graphs.append(graph)
        path = tmp_path / f"fixture-{index}.pdf"
        path.touch()
        digest = f"digest-{index}"
        reports.append((path, {
            "document_id": digest, "statement_sets": [{"detections": range(detections)}],
            "financial_statements": [{"blocks": [{"rows": range(rows), "columns": range(columns)}]}],
        }))
        identity = SimpleNamespace(sha256_hex=digest)
        registrations.append(SimpleNamespace(document=SimpleNamespace(
            id=index, managed=SimpleNamespace(identity=identity, key=f"key-{index}"),
        )))

    totals = harness._verify_baseline_counts(graphs, [source for _, source in reports])
    assert totals.eligible + totals.ineligible == totals.value_slots == 1018
    assert totals.value_slots + totals.label_and_note == totals.cells == 1490
    monkeypatch.setattr(harness, "register_document", Mock(side_effect=registrations))
    monkeypatch.setattr(harness, "_capture", Mock(return_value=SimpleNamespace(_managed=Mock())))
    monkeypatch.setattr(harness, "_compare_baseline", Mock())
    monkeypatch.setattr(harness, "_compare_graph", Mock())
    monkeypatch.setattr(harness, "_roundtrip", Mock(side_effect=[(None, graph) for graph in graphs]))
    monkeypatch.setattr(harness, "_table_counts", Mock(return_value={
        "documents": 2, "ingestion_runs": 2, "run_pages": 400, "statement_sets": 2, "statements": 8,
        "table_blocks": 20, "table_cells": 1490, "statement_detections": 105, "table_rows": 333, "table_columns": 95,
    }))
    harness._moldtek(Mock(), Mock(), reports)
    assert "(1018 value slots, 404 eligible and 614 ineligible, plus 472 label and note cells)." in capsys.readouterr().out


def test_unexpected_conflict_replay_is_a_failure(monkeypatch):
    persist = Mock()
    monkeypatch.setattr(harness, "persist_ingestion", persist)
    with pytest.raises(harness.VerificationError, match="accepted"):
        harness._expect_conflict(Mock(), {})
    persist.side_effect = IngestionSnapshotConflict("Conflicting capture.")
    harness._expect_conflict(Mock(), {})


def test_roundtrip_rejects_unexpected_reuse_for_a_new_capture(monkeypatch):
    receipt = SimpleNamespace(run_id=1, disposition="reused")
    monkeypatch.setattr(harness, "persist_ingestion", Mock(return_value=receipt))
    monkeypatch.setattr(harness, "get_ingestion_by_id", Mock(return_value=Mock()))
    with pytest.raises(harness.VerificationError, match="unexpected identities"):
        harness._roundtrip(Mock(), {"session_factory": Mock()}, cross_check=False)


def test_unexpected_error_keeps_credentials_out_of_diagnostic(monkeypatch, capsys):
    monkeypatch.setattr(harness, "load_migration_sandbox",
                        Mock(side_effect=RuntimeError("postgresql://private:secret@localhost")))
    assert harness.main([FLAG]) == 1
    assert "secret" not in capsys.readouterr().err


def test_synthetic_pdf_exercises_all_nine_evidence_tables(tmp_path):
    from src.ingestion.pipeline import ingest_document

    path = tmp_path / "fixture.pdf"
    path.write_bytes(harness._synthetic_pdf())
    result = ingest_document(path)
    statement, = result.financial_statements
    block, = statement.blocks
    assert result.status == "completed" and result.page_count == 1
    assert len(result.statement_sets) == len(result.detections) == 1
    assert (len(block.rows), len(block.columns), sum(len(row.cells) for row in block.rows)) == (2, 3, 6)
