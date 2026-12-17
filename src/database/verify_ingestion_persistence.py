"""Verify complete ingestion in the existing rollback-only PostgreSQL sandbox."""

from collections import Counter
from io import BytesIO
import json
from pathlib import Path
import sys
from typing import NamedTuple
from unittest.mock import patch
from uuid import uuid4

import pymupdf
from sqlalchemy import event, func, select, update
from sqlalchemy.orm import sessionmaker

from notebooks.evaluate_currency_units import without_timings
from src.database.document_registration import register_document
from src.database.ingestion_persistence import _process_evidence, _source_rows, _table_rows
from src.database.ingestion_runs import (
    IngestionEvidenceIncomplete, IngestionPersistenceError, IngestionSnapshotConflict, _values, capture_ingestion,
    get_ingestion_by_id, get_ingestion_by_key, list_document_ingestions, persist_ingestion, reconcile_ingestion,
)
from src.database.integrity_fixtures import TABLES
from src.database.migration_sandbox import SandboxError, load_migration_sandbox
from src.database.models import RunPage, TableCell
from src.database.verify_document_lifecycle import _run_rollback
from src.database.verify_document_registration import (
    VerificationError, _AuthorizationParser, _check_target, _fixture_storage, _require,
)
from src.database.verify_storage_integrity import _verify_artifacts
from src.storage.identity import compute_file_identity

_ROOT = Path(__file__).resolve().parents[2]
_REPORTS = (
    ("27th Annual Report 2023-24.pdf", "ba467f889c84"),
    ("Moldtek Packaging AR 2024-25_.pdf", "b5eafe3bbbac"),
)
_BASELINE = (400, 2, 8, 20, 1018, 404, 614, 472, 1490)


def _synthetic_pdf() -> bytes:
    with pymupdf.open() as pdf:
        page = pdf.new_page()
        for x, y, text in (
            (55, 40, "Standalone Balance Sheet as at 31 March 2025"), (55, 60, "All amounts in INR lakhs"),
            (55, 85, "Particulars"), (344, 85, "31 March 2025"), (444, 85, "31 March 2024"),
            (55, 110, "Current assets"), (385, 110, "12.00"), (485, 110, "11.00"),
            (55, 130, "Total assets"), (385, 130, "15.00"), (485, 130, "14.00"),
        ):
            page.insert_text((x, y), text, fontsize=10)
        return pdf.tobytes()


def _read_report_inputs() -> list[tuple[Path, dict]]:
    reports = []
    for name, prefix in _REPORTS:
        path = _ROOT / "data" / "raw" / "moldtek" / name
        baseline = _ROOT / "data" / "processed" / "ingestion" / f"{Path(name).stem}-{prefix}.json"
        _require(path.is_file() and baseline.is_file(), "An approved local report or saved baseline is unavailable.")
        saved = json.loads(baseline.read_text(encoding="utf-8"))
        _require(saved["document_id"].startswith(prefix)
                 and compute_file_identity(path).sha256_hex == saved["document_id"],
                 "A local report differs from its saved baseline digest.")
        reports.append((path, saved))
    return reports


def _compare_baseline(capture, baseline: dict) -> None:
    actual = without_timings(json.loads(json.dumps(capture._managed.to_dict()["ingestion"])))
    expected = without_timings(baseline)
    expected = {**expected, "source_path": actual["source_path"],
                "document": {**expected["document"], "source_path": actual["document"]["source_path"]}}
    differences = sorted(key for key in actual.keys() | expected.keys() if actual.get(key) != expected.get(key))
    _require(not differences, "Saved ingestion baseline differs in: " + ", ".join(
        key for key in differences if key in actual
    ) + (" (unexpected baseline fields)" if any(key not in actual for key in differences) else ""))


def _compare_rows(actual, expected, *excluded) -> None:
    _require(len(actual) == len(expected), "Round-trip row count differs from the capture.")
    for stored, source in zip(actual, expected, strict=True):
        _require(_values(stored, *excluded) == _values(source, *excluded),
                 f"Round-trip evidence differs in {stored.__tablename__}.")


def _compare_graph(capture, graph) -> None:
    result = capture._managed.ingestion
    _require(graph.registered_document == capture._managed.registered_document
             and graph.run.status == result.status and graph.run.pdf_metadata == result.document.metadata
             and graph.run.page_count == len(result.document.pages)
             and all(getattr(graph.run, key) == value for key, value in _process_evidence(result).items()),
             "Round-trip registered identity or run evidence differs.")
    _require([(page.page_number, page.page_text, page.needs_ocr) for page in graph.pages]
             == [(page.page_number, page.text, page.needs_ocr) for page in result.document.pages],
             "Round-trip text, page number or OCR evidence differs.")
    source = _source_rows(result, list(graph.pages))
    _compare_rows(graph.statement_sets, list(source.sets.values()), "id", "run_id")
    _compare_rows(graph.statements, list(source.statements.values()), "id", "run_id", "set_id")
    _compare_rows(graph.detections, [row for row, _ in source.detections.values()],
                  "id", "run_id", "set_id", "statement_id")
    _require(all(row.set_id == graph.source_ids.statement_sets[key[0]]
                 and row.statement_id == (graph.source_ids.statements[parent].statement_id if parent else None)
                 for row, (key, (_, parent)) in zip(graph.detections, source.detections.items(), strict=True)),
             "Round-trip detection parent differs.")
    tables = _table_rows(result, graph.source_ids)
    _compare_rows(graph.blocks, [entry.block for entry in tables.values()], "id")
    for name, ids in (("rows", graph.table_ids.rows), ("columns", graph.table_ids.columns)):
        expected = [(key, item_key, item) for key, entry in tables.items()
                    for item_key, item in getattr(entry, name).items()]
        stored = getattr(graph, name)
        _compare_rows(stored, [item for _, _, item in expected], "id", "block_id")
        _require(all(ids[key, item_key] == row.id and row.block_id == graph.table_ids.blocks[key]
                     for row, (key, item_key, _) in zip(stored, expected, strict=True)),
                 f"Round-trip table {name} parent or identity differs.")
    expected_cells = [(key, source_id, row) for key, entry in tables.items() for source_id, row in entry.cells.items()]
    _compare_rows(graph.cells, [row for _, _, row in expected_cells], "id", "block_id", "row_id", "column_id")
    _require(len(graph.table_ids.cells) == len(expected_cells) and all(
        graph.table_ids.cells.get(source_id) == row.id and row.block_id == graph.table_ids.blocks[key]
        and row.row_id == graph.table_ids.rows[key, source_id.row_id]
        and row.column_id == graph.table_ids.columns[key, source_id.column_id]
        for row, (key, source_id, _) in zip(graph.cells, expected_cells, strict=True)
    ), "CellIdentity mapping differs from the captured evidence.")


class _BaselineCounts(NamedTuple):
    pages: int
    sets: int
    statements: int
    blocks: int
    value_slots: int
    eligible: int
    ineligible: int
    label_and_note: int
    cells: int
    detections: int
    rows: int
    columns: int


def _counts(graph) -> _BaselineCounts:
    roles = {column.id: column.role for column in graph.columns}
    values = [cell for cell in graph.cells if roles[cell.column_id] == "value"]
    eligible = sum(cell.eligible is True for cell in values)
    return _BaselineCounts(len(graph.pages), len(graph.statement_sets), len(graph.statements), len(graph.blocks),
                           len(values), eligible, len(values) - eligible, len(graph.cells) - len(values),
                           len(graph.cells), len(graph.detections), len(graph.rows), len(graph.columns))


def _verify_baseline_counts(graphs, sources) -> _BaselineCounts:
    totals = _BaselineCounts(*map(sum, zip(*(_counts(graph) for graph in graphs), strict=True)))
    expected = (sum(len(source["statement_sets"][i]["detections"]) for source in sources
                    for i in range(len(source["statement_sets"]))),
                sum(len(block["rows"]) for source in sources for st in source["financial_statements"]
                    for block in st["blocks"]),
                sum(len(block["columns"]) for source in sources for st in source["financial_statements"]
                    for block in st["blocks"]))
    _require(totals == (*_BASELINE, *expected), "Persisted Mold-Tek evidence counts differ from the saved baseline.")
    return totals


def _table_counts(connection) -> dict[str, int]:
    return {name: count for name, table in TABLES.items()
            if (count := connection.scalar(select(func.count()).select_from(table)))}


def _capture(document_id, options, *, locator, key=None, configuration=None):
    return capture_ingestion(
        document_id, persistence_key=uuid4() if key is None else key, source_locator=locator,
        pipeline_version="task-7.6.5-fixture", extractor_version="task-7.6.5-fixture",
        payload_schema_version=1, configuration={} if configuration is None else configuration, **options,
    )


def _roundtrip(capture, options, *, cross_check=True):
    receipt = persist_ingestion(capture, **options)
    reads = {"session_factory": options["session_factory"]}
    graph = get_ingestion_by_id(receipt.run_id, **reads)
    retrieved = [graph]
    if cross_check:
        retrieved.extend((get_ingestion_by_key(receipt.identity.persistence_key, **reads),
                          reconcile_ingestion(receipt.identity, **reads)))
    _require(receipt.disposition == "created" and all(
        item is not None and item.run.id == receipt.run_id and item.source_ids == receipt.source_ids
        and item.table_ids == receipt.table_ids for item in retrieved
    ), "Ingestion creation, sealed retrieval or reconciliation returned unexpected identities.")
    return receipt, graph


def _expect_conflict(capture, options) -> None:
    try:
        persist_ingestion(capture, **options)
    except IngestionSnapshotConflict:
        return
    raise VerificationError("Conflicting ingestion snapshot was accepted.")


def _late_failure(connection, factory, capture, options) -> None:
    injected = False

    def invalidate_cell(session, _context, _instances):
        nonlocal injected
        for row in session.new:
            if isinstance(row, TableCell):
                row.status, row.raw_text = "reported", None
                injected = True
                return

    before = _table_counts(connection)
    event.listen(factory, "before_flush", invalidate_cell)
    try:
        try:
            persist_ingestion(capture, **options)
        except IngestionPersistenceError:
            _require(injected, "The attempted write failed before its synthetic late cell violation.")
        else:
            raise VerificationError("The synthetic late cell violation was accepted.")
    finally:
        event.remove(factory, "before_flush", invalidate_cell)
    _require(_table_counts(connection) == before and get_ingestion_by_key(
        capture.identity.persistence_key, session_factory=factory,
    ) is None, "The late failure left ingestion fixture rows.")


def _synthetic(connection, storage):
    factory = sessionmaker(bind=connection, join_transaction_mode="create_savepoint")
    options = {"storage": storage, "session_factory": factory}
    registered = register_document(BytesIO(_synthetic_pdf()), **options).document
    locator = "synthetic/ingestion.pdf"
    captured = _capture(registered.id, options, locator=locator)
    first, graph = _roundtrip(captured, options)
    _require(graph.run.status == "completed", "Synthetic completed fixture did not complete extraction.")
    _compare_graph(captured, graph)
    before = _table_counts(connection)
    repeated = persist_ingestion(captured, **options)
    _require(repeated.disposition == "reused" and repeated.run_id == first.run_id
             and repeated.source_ids == first.source_ids and repeated.table_ids == first.table_ids,
             "Exact replay did not return the original run and cell identities.")
    conflict = _capture(registered.id, options, locator=locator, key=captured.identity.persistence_key,
                        configuration={"fixture": "conflict"})
    _expect_conflict(conflict, options)
    _require(_table_counts(connection) == before, "Replay or conflict changed fixture counts.")

    second_capture = _capture(registered.id, options, locator=locator)
    second, second_graph = _roundtrip(second_capture, options)
    _require(second.run_id != first.run_id, "Intentional reprocessing reused an existing run.")
    _compare_graph(second_capture, second_graph)
    _late_failure(connection, factory, _capture(registered.id, options, locator=locator), options)
    with patch("src.ingestion.pipeline.extract_detected_tables", side_effect=OSError("Synthetic extraction failure.")):
        partial_capture = _capture(registered.id, options, locator=locator)
    partial, partial_graph = _roundtrip(partial_capture, options)
    _require(partial_graph.run.status == "partial" and partial_graph.pages and partial_graph.detections
             and not partial_graph.blocks, "Partial ingestion did not retain available source evidence.")
    _compare_graph(partial_capture, partial_graph)
    failed, failed_graph = _roundtrip(_capture((1 << 63) - 1, options, locator="synthetic/missing.pdf"), options)
    _require(failed_graph.run.status == "failed" and failed_graph.registered_document is None
             and failed_graph.run.document_id is None and failed_graph.run.page_count is None
             and failed_graph.run.pdf_metadata is None and not failed.source_ids.pages and not failed.table_ids.cells,
             "Failed verification was stored with accepted document evidence.")

    tamper = connection.begin_nested()
    try:
        connection.execute(update(RunPage).where(RunPage.run_id == first.run_id).values(page_text="Fixture mutation"))
        try:
            get_ingestion_by_id(first.run_id, session_factory=factory)
        except IngestionEvidenceIncomplete:
            pass
        else:
            raise VerificationError("Graph retrieval accepted mutated fixture evidence.")
    finally:
        tamper.rollback()
    _compare_graph(captured, get_ingestion_by_id(first.run_id, session_factory=factory))
    history = list_document_ingestions(registered.id, session_factory=factory)
    _require([run.id for run in history] == [partial.run_id, second.run_id, first.run_id],
             "Document run history did not preserve the expected distinct runs.")
    _require(_table_counts(connection) == {
        "documents": 1, "ingestion_runs": 4, "run_pages": 3, "statement_sets": 3, "statements": 2,
        "statement_detections": 3, "table_blocks": 2, "table_rows": 4, "table_columns": 6, "table_cells": 12,
    }, "Synthetic fixture database counts differ.")
    return {registered.managed.key: registered.managed.identity}


def _moldtek(connection, storage, reports):
    factory = sessionmaker(bind=connection, join_transaction_mode="create_savepoint")
    options = {"storage": storage, "session_factory": factory}
    graphs, retained = [], {}
    for ordinal, (path, baseline) in enumerate(reports, start=1):
        with path.open("rb") as submitted:
            registered = register_document(submitted, **options).document
        _require(registered.managed.identity.sha256_hex == baseline["document_id"],
                 "Published report differs from its saved baseline digest.")
        capture = _capture(registered.id, options, locator=f"public-report/{ordinal}")
        _require(capture._managed is not None, "A baseline capture failed protected source verification.")
        _compare_baseline(capture, baseline)
        _, graph = _roundtrip(capture, options, cross_check=False)
        _compare_graph(capture, graph)
        graphs.append(graph)
        retained[registered.managed.key] = registered.managed.identity
    totals = _verify_baseline_counts(graphs, [baseline for _, baseline in reports])
    _require(_table_counts(connection) == {
        "documents": 2, "ingestion_runs": 2, "run_pages": totals.pages, "statement_sets": totals.sets,
        "statements": totals.statements, "table_blocks": totals.blocks, "table_cells": totals.cells,
        "statement_detections": totals.detections, "table_rows": totals.rows, "table_columns": totals.columns,
    }, "Mold-Tek fixture database counts differ.")
    print(f"Mold-Tek fixture counts before rollback: {totals.pages} pages, {totals.sets} sets, "
          f"{totals.statements} statements, {totals.detections} detections, {totals.blocks} blocks, {totals.rows} rows, "
          f"{totals.columns} columns and {totals.cells} cells ({totals.value_slots} value slots, "
          f"{totals.eligible} eligible and {totals.ineligible} ineligible, "
          f"plus {totals.label_and_note} label and note cells).")
    return retained


def main(argv=None) -> int:
    parser = _AuthorizationParser(description=__doc__, allow_abbrev=False)
    parser.add_argument("--allow-rollback-fixture-writes", action="store_true", required=True)
    parser.add_argument("--allow-moldtek-report-registration", action="store_true",
                        help="Run the separately authorized public report baseline instead of synthetic fixtures.")
    args = parser.parse_args(argv)
    try:
        sandbox = load_migration_sandbox()
        _check_target(sandbox, committed=False)
        reports = _read_report_inputs() if args.allow_moldtek_report_registration else []
        root, storage = _fixture_storage()
        exercise = (lambda connection, adapter: _moldtek(connection, adapter, reports)) if reports else _synthetic
        _run_rollback(sandbox, root, storage, exercise,
                      lambda path, adapter, expected: _verify_artifacts(path, adapter, expected, empty_staging=True))
    except (VerificationError, SandboxError) as error:
        print(f"Ingestion verification failed. {error}", file=sys.stderr)
        return 1
    except Exception:
        print("Ingestion verification stopped during source, sandbox or database work.", file=sys.stderr)
        return 1
    if reports:
        print("Verified the two Mold-Tek ingestion graphs and baseline evidence.")
    else:
        print("Verified synthetic ingestion, replay, conflicts, rollback, partial and failed runs, and graph seals.")
    print("Fixtures rolled back. Revision 003 is unchanged and all 18 application tables are empty. "
          "Retained managed PDFs verified.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
