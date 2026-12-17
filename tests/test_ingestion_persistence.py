"""Offline source-row mapping and caller transaction checks."""

from dataclasses import replace
from datetime import date, datetime, timedelta, timezone
from io import BytesIO
from pathlib import Path
from unittest.mock import MagicMock
from uuid import UUID

import pytest
from sqlalchemy.exc import OperationalError

from src.database.connection import DatabaseSessionError, transaction
from src.database.document_registration import PersistedDocument
from src.database.ingestion_persistence import (
    IngestionEvidenceRepository, IngestionIdentityMap, IngestionMappingError, IngestionRequest, RunPageRef, StatementRef,
    _table_rows,
    identify_ingestion_request,
)
from src.database.models import (
    Document, IngestionRun, RunPage, Statement, StatementDetection, StatementSet, TableBlock, TableCell, TableColumn, TableRow,
)
from src.financial.record_extractor import CellIdentity
from src.ingestion.managed import ManagedIngestionError, ManagedIngestionResult
from src.ingestion.pdf_loader import PDFDocument, PDFPage
from src.ingestion.pipeline import IngestionResult, ProcessingError, StageResult, _metrics
from src.ingestion.statement_detector import FinancialStatementSet, ReportingScopeEvidence
from src.ingestion.statement_detector import StatementDetection as Hit
from src.ingestion.table_extractor import (
    FinancialCell, FinancialColumn, FinancialRow, FinancialStatement, NonfinancialLine, SourceText,
    TableBlock as ExtractedBlock, ValueEligibility,
)
from src.storage.base import ManagedDocument
from src.storage.identity import compute_identity, storage_key

NOW = datetime(2026, 1, 1, tzinfo=timezone.utc)
SECRET = "private token @:/%?#"


@pytest.fixture
def evidence():
    identity = compute_identity(BytesIO(b"synthetic PDF bytes"))
    key = "set-0001"
    locator = "uploads/report.pdf"
    managed = ManagedDocument("local", storage_key(identity.sha256_hex), identity)
    pages = (PDFPage(1, "Heading\nTotal assets"), PDFPage(2, "Continuation"), PDFPage(3, ""))
    pdf = PDFDocument(Path(managed.key), identity.sha256_hex, {"title": "Report", "author": None}, pages)
    first = Hit(1, "balance_sheet", "unknown", "Heading", "Total assets", ("verbatim",), ("scope_not_stated",), key)
    second = replace(first, page_number=2, heading="Continuation")
    notes = replace(first, page_number=2, statement_type="notes", heading="Notes")
    evidence = ReportingScopeEvidence(1, "As at 31 March 2025", "statement_heading", "direct", period_end="2025-03-31")
    group = FinancialStatementSet("Reported entity", "2025-03-31", "unknown", (first, second, notes),
                                  (evidence,), ("ambiguous_scope",), key)
    statement = FinancialStatement(identity.sha256_hex, "statement-key", "balance_sheet", "unknown",
                                   "Reported entity", "unresolved period token", (1, 2), ((1, 2),), (),
                                   ("table warning",), key)
    errors = (ProcessingError("table_extraction", "table_extraction_error", SECRET, "OSError", page_number=2),)
    stages = (StageResult("pdf_loading", "completed", 0.25), StageResult("statement_detection", "completed", 0.5),
              StageResult("table_extraction", "partial", 1.0))
    metrics = replace(_metrics(pdf, (group,), (statement,), list(errors), 0), total_seconds=1.75)
    result = IngestionResult(pdf.source_path, pdf, (group,), (statement,), stages, "partial", errors, metrics)
    request = IngestionRequest(UUID(int=1), locator, "pipeline-build", "extractor-build", 1,
                               {"threshold": 0.5, "option": "₹"}, NOW, NOW + timedelta(seconds=2), identity)
    return ManagedIngestionResult(PersistedDocument(7, managed), result, locator), request


@pytest.fixture
def database(evidence):
    managed, _ = evidence
    source = managed.registered_document.managed
    session, factory = MagicMock(), MagicMock()
    factory.return_value = session
    session.__enter__.return_value = session
    session.in_transaction.return_value = True
    session.connection.return_value.dialect.name = "postgresql"
    session.connection.return_value.connection.driver_connection.autocommit = False
    session.get.return_value = Document(id=7, content_sha256=source.identity.digest, storage_backend=source.backend,
                                        storage_key=source.key, byte_length=source.identity.byte_length)
    added = []
    session.add.side_effect = added.append
    session.add_all.side_effect = added.extend

    def flush():
        for index, row in enumerate(added, start=100):
            if not isinstance(row, RunPage) and row.id is None:
                row.id = index

    session.flush.side_effect = flush
    return session, factory, added


def test_maps_entire_source_hierarchy_in_the_callers_transaction(evidence, database):
    managed, request = evidence
    session, _, added = database
    refs = IngestionEvidenceRepository(session).insert_managed(managed, request)
    run, first, second, blank, group, statement, hit, continued, notes = added
    assert isinstance(run, IngestionRun) and isinstance(group, StatementSet) and isinstance(statement, Statement)
    assert run.document_id == 7 and run.source_locator == request.source_locator
    assert run.status == "partial" and run.page_count == 3 and run.pdf_metadata == {"title": "Report", "author": None}
    assert run.pipeline_version == "pipeline-build" and run.extractor_version == "extractor-build"
    assert run.started_at == NOW and run.finished_at == request.finished_at
    assert run.configuration == request.configuration and run.stages[2]["elapsed_seconds"] == 1.0
    assert run.metrics["total_seconds"] == 1.75 and run.metrics["warning_count"] > 0
    assert run.errors[0]["page_number"] == 2 and run.errors[0]["exception_type"] == "OSError"
    assert SECRET not in repr(run.errors)
    assert [(row.run_id, row.page_number, row.page_text, row.needs_ocr) for row in (first, second, blank)] == [
        (run.id, 1, "Heading\nTotal assets", False), (run.id, 2, "Continuation", False), (run.id, 3, "", True),
    ]
    assert group.reporting_company_id is None and group.scope == "unknown" and group.reported_entity == "Reported entity"
    assert group.period_end == date(2025, 3, 31) and group.period_end_raw == "2025-03-31"
    assert group.ambiguity == ["ambiguous_scope"] and group.scope_evidence == [{
        "page_number": 1, "text": "As at 31 March 2025", "kind": "statement_heading", "strength": "direct",
        "scope": "unknown", "reporting_entity": None, "period_end": "2025-03-31",
    }]
    assert statement.period_end is None and statement.period_end_raw == "unresolved period token"
    assert statement.source_pages == [1, 2] and statement.continuations == [[1, 2]]
    assert statement.warnings == ["table warning"] and statement.set_id == group.id
    assert all(isinstance(row, StatementDetection) and row.run_id == run.id and row.set_id == group.id
               for row in (hit, continued, notes))
    assert (hit.statement_id, continued.statement_id, notes.statement_id) == (statement.id, statement.id, None)
    assert hit.body_evidence == "Total assets" and hit.scope_evidence == ["verbatim"]
    assert notes.statement_type == "notes" and notes.page_number == 2
    assert refs.pages[3] == RunPageRef(run.id, 3)
    assert refs.statement_sets["set-0001"] == group.id
    assert refs.statements["set-0001", "statement-key"] == StatementRef(run.id, group.id, statement.id, (1, 2))
    assert refs.detections["set-0001", 3] == notes.id
    assert session.flush.call_count == 4
    session.commit.assert_not_called()
    session.rollback.assert_not_called()


def test_an_intentional_rerun_reuses_source_keys_only_within_the_new_run(evidence, database):
    managed, request = evidence
    session, _, added = database
    repo = IngestionEvidenceRepository(session)
    first = repo.insert_managed(managed, request)
    second = repo.insert_managed(managed, replace(request, persistence_key=UUID(int=2)))
    runs = [row for row in added if isinstance(row, IngestionRun)]
    assert first.run_id != second.run_id and first.statement_sets.keys() == second.statement_sets.keys()
    assert first.statement_sets["set-0001"] != second.statement_sets["set-0001"]
    assert runs[0].document_id == runs[1].document_id == 7
    assert runs[0].request_fingerprint == runs[1].request_fingerprint


def test_request_fingerprint_retains_immutable_inputs_excluding_timings_and_ids(evidence):
    _, request = evidence
    identity = identify_ingestion_request(request)
    assert identity.request_manifest["inputs"]["configuration"] == {"threshold": "0x1.0000000000000p-1", "option": "₹"}
    assert len(identity.request_fingerprint) == 32 and identity.fingerprint_version == 1
    retry = replace(request, persistence_key=UUID(int=99), finished_at=NOW + timedelta(seconds=5),
                    configuration={"option": "₹", "threshold": 0.5})
    assert identify_ingestion_request(retry).request_fingerprint == identity.request_fingerprint
    assert identify_ingestion_request(replace(request, configuration={})).request_fingerprint != identity.request_fingerprint
    assert identify_ingestion_request(replace(request, submitted_identity=None)).request_manifest["inputs"]["content"] == {
        "unavailable": True,
    }


@pytest.mark.parametrize("locator", ["C:/private/report.pdf", "//private/report.pdf", "https://u:p@example.org/a",
                                     "https://example.org/a?token=secret", "../private/report.pdf"])
def test_rejects_unsafe_locator_without_echoing_it(evidence, locator):
    with pytest.raises(IngestionMappingError) as error:
        identify_ingestion_request(replace(evidence[1], source_locator=locator))
    assert locator not in str(error.value)


@pytest.mark.parametrize("problem", ["pages", "evidence page", "set", "hit", "duplicate hit", "statement parent",
                                      "ambiguous", "continuation", "document", "database", "locator"])
def test_inconsistent_graph_is_rejected_before_add(evidence, database, problem):
    managed, request = evidence
    result = managed.ingestion
    group, = result.statement_sets
    statement, = result.financial_statements
    session, _, added = database
    if problem == "pages":
        result = replace(result, document=replace(result.document, pages=(
            result.document.pages[0], result.document.pages[0], result.document.pages[2],
        )))
    elif problem == "evidence page":
        result = replace(result, statement_sets=(replace(group, evidence=(replace(group.evidence[0], page_number=9),)),))
    elif problem == "set":
        result = replace(result, statement_sets=(group, group))
    elif problem in ("hit", "duplicate hit"):
        hits = group.detections + (group.detections[0],) if problem == "duplicate hit" else (
            replace(group.detections[0], statement_set_key="set-0002"), *group.detections[1:],
        )
        result = replace(result, statement_sets=(replace(group, detections=hits),))
    elif problem == "statement parent":
        result = replace(result, financial_statements=(replace(statement, statement_set_key="set-0002"),))
    elif problem == "ambiguous":
        result = replace(result, financial_statements=(statement, replace(statement, statement_id="other")))
    elif problem == "continuation":
        result = replace(result, financial_statements=(replace(statement, continuations=((1, 3),)),))
    elif problem == "document":
        result = replace(result, financial_statements=(replace(statement, document_id="0" * 64),))
    elif problem == "database":
        session.get.return_value.byte_length += 1
    else:
        request = replace(request, source_locator="another.pdf")
    with pytest.raises(IngestionMappingError):
        IngestionEvidenceRepository(session).insert_managed(replace(managed, ingestion=result), request)
    assert not added
    session.flush.assert_not_called()


def test_failed_source_is_distinct_from_verified_partial(evidence, database):
    _, request = evidence
    session, _, added = database
    refs = IngestionEvidenceRepository(session).insert_failed(ManagedIngestionError("source_unavailable", SECRET), request)
    run, = added
    assert run.status == "failed" and run.document_id is run.page_count is run.pdf_metadata is None
    assert run.metrics == {} and run.stages[0]["elapsed_seconds"] is None
    assert run.errors[0]["code"] == "source_unavailable" and SECRET not in repr(run.errors)
    assert not (refs.pages or refs.statement_sets or refs.statements or refs.detections)


def test_rejects_raw_failure_diagnostic_used_as_code(evidence, database):
    session, _, added = database
    with pytest.raises(IngestionMappingError, match="safe managed-source failure code") as error:
        IngestionEvidenceRepository(session).insert_failed(ManagedIngestionError(SECRET, SECRET), evidence[1])
    assert SECRET not in str(error.value) and not added


def test_primary_detection_may_remain_unlinked_after_partial_extraction(evidence, database):
    managed, request = evidence
    session, _, added = database
    result = replace(managed.ingestion, financial_statements=())
    refs = IngestionEvidenceRepository(session).insert_managed(replace(managed, ingestion=result), request)
    assert not refs.statements and len(refs.detections) == 3
    assert all(row.statement_id is None for row in added if isinstance(row, StatementDetection))


def test_requires_transaction_and_flush_failure_reaches_caller_rollback(evidence, database):
    managed, request = evidence
    session, factory, added = database
    session.in_transaction.return_value = False
    with pytest.raises(IngestionMappingError, match="caller-owned transaction"):
        IngestionEvidenceRepository(session).insert_managed(managed, request)
    assert not added
    session.in_transaction.return_value = True
    session.flush.side_effect = OperationalError("insert", {}, RuntimeError(SECRET))
    with pytest.raises(DatabaseSessionError) as error:
        with transaction(factory) as active:
            IngestionEvidenceRepository(active).insert_managed(managed, request)
    assert SECRET not in str(error.value)
    assert session.begin.return_value.__exit__.call_args.args[0] is OperationalError
    session.commit.assert_not_called()
    session.rollback.assert_not_called()


@pytest.fixture
def table_evidence(evidence):
    managed, request = evidence
    bounds = (1.0, 2.0, 3.0, 4.0)
    header = SourceText("31 March 2025", bounds)
    label = SourceText("Repeated", bounds)
    continuation = SourceText("label", bounds)
    cells = (
        FinancialCell("label", "Repeated", bounds, "reported"),
        FinancialCell("note", "12(a)", bounds, "reported"),
        FinancialCell("value_1", "1,234.00", bounds, "reported", ValueEligibility(True, (), ("review",))),
        FinancialCell("value_2", "0.00", bounds, "zero", ValueEligibility(True, (), ())),
        FinancialCell("value_3", "—", bounds, "dash", ValueEligibility(False, ("dash",), ())),
        FinancialCell("value_4", None, None, "empty", ValueEligibility(False, ("blank",), ())),
        FinancialCell("value_5", "1 2", bounds, "ambiguous", ValueEligibility(False, ("split",), ())),
        FinancialCell("value_6", None, None, "failed", ValueEligibility(False, ("no_geometry",), ())),
    )
    columns = (FinancialColumn("label", "label"), FinancialColumn("note", "note"),
               *(FinancialColumn(f"value_{number}", "value", header) for number in range(1, 7)))
    row = FinancialRow("row-1", "Repeated", bounds, "unresolved", (label, continuation), 5.0,
                       "12(a)", cells, ("unassigned_numeric_tokens",))
    repeated = replace(row, row_id="row-2", cells=())
    block = ExtractedBlock("block-1", 1, "coordinates", 90, bounds, columns, (header,), (label,), (row, repeated),
                           ("rotated",), (label, continuation), (NonfinancialLine(header, "page_furniture"),))
    sibling = replace(block, block_id="block-2", rows=())
    failed = replace(block, block_id="block-3", source_page=2, method="failed", bbox=None,
                     rows=(), columns=(), warnings=("no_coordinates",))
    statement = replace(managed.ingestion.financial_statements[0], blocks=(block, sibling, failed))
    return replace(managed, ingestion=replace(managed.ingestion, financial_statements=(statement,))), request


def _table_parents(repo, session, added, managed, request):
    refs = repo.insert_managed(managed, request)
    session.get.return_value = next(row for row in added if isinstance(row, IngestionRun))
    session.scalars.return_value = list(refs.pages)
    session.execute.side_effect = [
        iter(refs.statement_sets.items()),
        MagicMock(**{"all.return_value": [
            (key[0], key[1], ref.statement_id, ref.set_id, list(ref.source_pages), "balance_sheet", "unknown")
            for key, ref in refs.statements.items()
        ]}),
    ]
    return refs


def test_persists_original_table_graph_and_cell_identities(table_evidence, database):
    managed, request = table_evidence
    session, _, added = database
    repo = IngestionEvidenceRepository(session)
    parents = _table_parents(repo, session, added, managed, request)
    ids = repo.insert_tables(managed, parents)
    assert ids.run_id == parents.run_id and len(ids.blocks) == 3
    blocks = [row for row in added if isinstance(row, TableBlock)]
    rows = [row for row in added if isinstance(row, TableRow)]
    columns = [row for row in added if isinstance(row, TableColumn)]
    cells = [row for row in added if isinstance(row, TableCell)]
    assert [(block.block_ordinal, block.page_number, block.method) for block in blocks] == [
        (1, 1, "coordinates"), (2, 1, "coordinates"), (3, 2, "failed"),
    ]
    assert all(block.run_id == ids.run_id and block.statement_id == parents.statements["set-0001", "statement-key"].statement_id
               for block in blocks)
    assert blocks[0].rotation_applied == 90 and blocks[0].bbox == [1.0, 2.0, 3.0, 4.0]
    assert blocks[2].bbox is None and blocks[2].warnings == ["no_coordinates"]
    assert blocks[0].excluded_lines == [{"source": blocks[0].header_fragments[0], "reason": "page_furniture"}]
    assert blocks[0].currency_unit_evidence == blocks[0].raw_words[:1]
    assert [(row.row_ordinal, row.raw_text, row.note_reference) for row in rows] == [
        (1, "Repeated", "12(a)"), (2, "Repeated", "12(a)"),
    ]
    assert [fragment["raw_text"] for fragment in rows[0].label_fragments] == ["Repeated", "label"]
    assert rows[0].kind == "unresolved" and rows[0].warnings == ["unassigned_numeric_tokens"]
    first_columns = columns[:8]
    assert [column.column_ordinal for column in first_columns] == list(range(1, 9))
    assert first_columns[2].period_header_text == first_columns[3].period_header_text == "31 March 2025"
    assert first_columns[2].period_header_bbox == blocks[0].bbox
    assert first_columns[0].period_header_text is first_columns[0].period_header_bbox is None
    assert [(cell.status, cell.raw_text, cell.eligible) for cell in cells] == [
        ("reported", "Repeated", None), ("reported", "12(a)", None), ("reported", "1,234.00", True),
        ("zero", "0.00", True), ("dash", "—", False), ("empty", None, False), ("ambiguous", "1 2", False),
        ("failed", None, False),
    ]
    assert cells[2].review_indicators == ["review"] and cells[4].exclusion_reasons == ["dash"]
    assert [(cell.block_id, cell.row_id, cell.column_id) for cell in cells] == [
        (blocks[0].id, rows[0].id, column.id) for column in first_columns
    ]
    key = ("set-0001", "statement-key", "block-1")
    cell_key = CellIdentity(managed.ingestion.document_id, *key[:2], "balance_sheet", key[2], "row-1", "value_1", 1)
    assert ids.blocks[key] == blocks[0].id and ids.rows[key, "row-1"] == rows[0].id
    assert ids.columns[key, "value_1"] == first_columns[2].id and ids.cells[cell_key] == cells[2].id
    assert session.flush.call_count == 7
    session.commit.assert_not_called()


@pytest.mark.parametrize("problem", ["block", "row", "column", "cell", "foreign column", "foreign page",
                                      "foreign run", "missing statement", "geometry", "eligibility"])
def test_table_preflight_rejects_invalid_source_identities_and_evidence(table_evidence, database, problem):
    managed, request = table_evidence
    session, _, _ = database
    parents = IngestionEvidenceRepository(session).insert_managed(managed, request)
    statement, = managed.ingestion.financial_statements
    block, sibling, failed = statement.blocks
    row, repeated = block.rows
    if problem == "block":
        sibling = block
    elif problem == "row":
        block = replace(block, rows=(row, row))
    elif problem == "column":
        block = replace(block, columns=(*block.columns, block.columns[0]))
    elif problem in ("cell", "foreign column", "eligibility"):
        cell = row.cells[0] if problem == "cell" else (
            replace(row.cells[0], column_id="sibling-only") if problem == "foreign column"
            else replace(row.cells[0], eligibility=ValueEligibility(True, (), ()))
        )
        if problem == "foreign column":
            sibling = replace(sibling, columns=(FinancialColumn("sibling-only", "label"),))
        cells = (cell, *row.cells[1:]) if problem == "eligibility" else (*row.cells, cell)
        block = replace(block, rows=(replace(row, cells=cells), repeated))
    elif problem == "foreign page":
        block = replace(block, source_page=3)
    elif problem == "foreign run":
        parents = replace(parents, pages={**parents.pages, 1: RunPageRef(parents.run_id + 1, 1)})
    elif problem == "missing statement":
        parents = replace(parents, statements={})
    else:
        block = replace(block, bbox=(1.0, 2.0, float("inf"), 4.0))
    result = replace(managed.ingestion, financial_statements=(replace(statement, blocks=(block, sibling, failed)),))
    with pytest.raises(IngestionMappingError):
        _table_rows(result, parents)


def test_rejects_statement_ids_from_another_run_before_table_writes(table_evidence, database):
    managed, request = table_evidence
    session, _, added = database
    repo = IngestionEvidenceRepository(session)
    parents = _table_parents(repo, session, added, managed, request)
    key, ref = next(iter(parents.statements.items()))
    forged = replace(parents, statements={key: replace(ref, statement_id=ref.statement_id + 1)})
    with pytest.raises(IngestionMappingError, match="persisted run statements"):
        repo.insert_tables(managed, forged)
    session.add_all.assert_not_called()


def test_table_flush_failure_leaves_rollback_with_source_transaction(table_evidence, database):
    managed, request = table_evidence
    session, factory, added = database
    with pytest.raises(DatabaseSessionError):
        with transaction(factory) as active:
            repo = IngestionEvidenceRepository(active)
            parents = _table_parents(repo, session, added, managed, request)
            session.flush.side_effect = OperationalError("insert", {}, RuntimeError(SECRET))
            repo.insert_tables(managed, parents)
    assert session.begin.return_value.__exit__.call_args.args[0] is OperationalError
    session.commit.assert_not_called()
    session.rollback.assert_not_called()


@pytest.fixture
def complete_run(table_evidence, database, monkeypatch):
    """SQLAlchemy-shaped in-memory rows for complete-run integration tests."""
    from src.database import ingestion_runs as complete
    from collections import defaultdict
    from contextlib import contextmanager
    from unittest.mock import Mock

    managed, request = table_evidence
    source = database[0].get.return_value
    tables = defaultdict(list, {"documents": [source]})
    statements = []
    store = {"fail_cells": False, "lose_commit": False, "guard": False, "sessions": 0}

    def execute(clause):
        from sqlalchemy.dialects import postgresql

        compiled = clause.compile(dialect=postgresql.dialect())
        params = compiled.params
        statements.append(str(compiled))
        result = MagicMock()
        if clause.is_insert:
            winner = next((row for row in tables["ingestion_runs"] if row.persistence_key == params["persistence_key"]), None)
            if winner is None:
                winner = IngestionRun(id=len(tables["ingestion_runs"]) + 1, recorded_at=NOW, **params)
                tables["ingestion_runs"].append(winner)
                result.scalar_one_or_none.return_value = winner.id
            else:
                result.scalar_one_or_none.return_value = None
            return result
        if "JOIN statement_sets" in str(compiled) and "reporting_scope" in str(compiled):
            keys = {row.id: row.source_set_key for row in tables["statement_sets"]}
            result.all.return_value = [
                (keys[row.set_id], row.source_statement_key, row.id, row.set_id, row.source_pages,
                 row.statement_type, row.reporting_scope)
                for row in tables["statements"] if row.run_id == params["run_id_1"]
            ]
            return result
        columns = list(clause.selected_columns)
        table = columns[0].table.name
        rows = list(tables[table])
        for field in ("document_id", "persistence_key", "run_id"):
            if f"{field}_1" not in params:
                continue
            if table in ("table_rows", "table_columns", "table_cells"):
                block_run = {row.id: row.run_id for row in tables["table_blocks"]}
                rows = [row for row in rows if block_run[row.block_id] == params[f"{field}_1"]]
            else:
                rows = [row for row in rows if getattr(row, field) == params[f"{field}_1"]]
        if table == "ingestion_runs":
            rows.sort(key=lambda row: row.id, reverse=True)
        result.scalar_one_or_none.return_value = rows[0] if rows else None
        result.mappings.return_value = [complete._values(row) for row in rows]
        result.__iter__.return_value = [tuple(getattr(row, c.key) for c in columns) for row in rows]
        return result

    def factory():
        store["sessions"] += 1
        session = MagicMock()
        session.__enter__.return_value = session
        session.in_transaction.return_value = True
        connection = session.connection.return_value
        connection.dialect.name = "postgresql"
        connection.connection.driver_connection.autocommit = False
        connection.get_isolation_level.return_value = "READ COMMITTED"
        session.execute.side_effect = execute
        session.get.side_effect = lambda model, id_: next(
            (row for row in tables[model.__tablename__] if row.id == id_), None,
        )
        session.scalars.side_effect = lambda clause: [values[0] for values in execute(clause)]
        pending = []
        session.add.side_effect = pending.append
        session.add_all.side_effect = pending.extend

        def flush():
            assert store["guard"] or all(isinstance(row, IngestionRun) for row in pending)
            if store["fail_cells"] and any(isinstance(row, TableCell) for row in pending):
                raise OperationalError("insert", {}, RuntimeError(SECRET))
            for row in pending:
                bucket = tables[row.__tablename__]
                if not isinstance(row, RunPage):
                    row.id = len(bucket) + 1
                bucket.append(row)
            pending.clear()

        @contextmanager
        def begin():
            before = {key: list(rows) for key, rows in tables.items()}
            try:
                yield
            except BaseException:
                tables.clear()
                tables.update(before)
                raise
            if store["lose_commit"]:
                raise OperationalError("commit", {}, RuntimeError(SECRET))

        session.begin.side_effect = begin
        session.flush.side_effect = flush
        return session

    @contextmanager
    def protected(_):
        store["guard"] = True
        try:
            yield BytesIO()
        finally:
            store["guard"] = False

    loader = Mock(return_value=managed)
    monkeypatch.setattr(complete, "ingest_managed_document", loader)
    storage = Mock()
    storage.open_verified.side_effect = protected

    def capture(key=1, **changes):
        options = dict(persistence_key=UUID(int=key), source_locator=request.source_locator,
                       pipeline_version=request.pipeline_version, extractor_version=request.extractor_version,
                       payload_schema_version=1, configuration=request.configuration)
        return complete.capture_ingestion(7, **(options | changes), storage=storage, session_factory=factory)

    return complete, capture, {"storage": storage, "session_factory": factory}, tables, statements, store, loader


def test_complete_run_replay_retrieval_and_history(complete_run):
    complete, capture, options, tables, sql, _, loader = complete_run
    snapshot = capture()
    created = complete.persist_ingestion(snapshot, **options)
    reused = complete.persist_ingestion(snapshot, **options)
    assert (created.disposition, reused.disposition, created.run_id, reused.run_id) == ("created", "reused", 1, 1)
    assert created.source_ids == reused.source_ids and created.table_ids == reused.table_ids
    loader.assert_called_once()
    assert "ON CONFLICT (persistence_key) DO NOTHING" in next(line for line in sql if line.startswith("INSERT"))
    read = {"session_factory": options["session_factory"]}
    graph = complete.get_ingestion_by_id(1, **read)
    by_key = complete.get_ingestion_by_key(UUID(int=1), **read)
    assert graph.source_ids == by_key.source_ids == created.source_ids
    assert graph.table_ids == by_key.table_ids == created.table_ids
    assert [cell.raw_text for cell in graph.cells] == ["Repeated", "12(a)", "1,234.00", "0.00", "—", None, "1 2", None]
    assert [block.block_ordinal for block in graph.blocks] == [1, 2, 3]
    assert graph.run.status == "partial" and graph.statement_sets[0].reporting_company_id is None
    assert complete.get_ingestion_by_id(99, **read) is None
    assert complete.get_ingestion_by_key(UUID(int=99), **read) is None
    assert complete.persist_ingestion(capture(2), **options).run_id == 2
    assert [run.id for run in complete.list_document_ingestions(7, **read)] == [2, 1]
    assert len(tables["ingestion_runs"]) == 2 and len(tables["table_cells"]) == 16


def test_rejects_conflicting_capture_and_incomplete_winner(complete_run):
    complete, capture, options, tables, _, _, loader = complete_run
    snapshot = capture()
    complete.persist_ingestion(snapshot, **options)
    changed = capture(configuration={"option": []})
    with pytest.raises(complete.IngestionSnapshotConflict):
        complete.persist_ingestion(changed, **options)
    changed_source = replace(snapshot._managed, ingestion=replace(snapshot._managed.ingestion, errors=()))
    changed_identity = complete._capture_identity(snapshot._request, changed_source, None)
    assert changed_identity.request_fingerprint == snapshot.identity.request_fingerprint
    assert changed_identity.snapshot_fingerprint != snapshot.identity.snapshot_fingerprint
    loader.return_value = changed_source
    with pytest.raises(complete.IngestionSnapshotConflict):
        complete.persist_ingestion(capture(), **options)
    assert len(tables["ingestion_runs"]) == 1
    tables["table_cells"].pop()
    with pytest.raises(complete.IngestionEvidenceIncomplete):
        complete.persist_ingestion(snapshot, **options)


def test_capture_mutation_and_absent_empty_request_inputs(complete_run):
    complete, capture, options, tables, _, _, _ = complete_run
    absent = capture(configuration={})
    empty = capture(configuration={"option": []})
    null = capture(configuration={"option": None})
    assert len({item.identity.request_fingerprint for item in (absent, empty, null)}) == 3
    empty._request.configuration["option"].append("changed")
    with pytest.raises(IngestionMappingError, match="intact capture"):
        complete.persist_ingestion(empty, **options)
    with pytest.raises(IngestionMappingError, match="intact capture"):
        complete.persist_ingestion(replace(absent), **options)
    assert not tables["ingestion_runs"]


def test_hex_literal_and_float_cannot_replay_or_reconcile_each_other(complete_run):
    complete, capture, options, tables, _, _, _ = complete_run
    original = capture(configuration={"nested": [0.5]})
    literal = capture(configuration={"nested": [0.5.hex()]})
    assert original.identity.request_fingerprint != literal.identity.request_fingerprint
    complete.persist_ingestion(original, **options)
    with pytest.raises(complete.IngestionSnapshotConflict):
        complete.persist_ingestion(literal, **options)
    with pytest.raises(complete.IngestionSnapshotConflict):
        complete.reconcile_ingestion(literal.identity, session_factory=options["session_factory"])
    assert len(tables["ingestion_runs"]) == 1


def test_late_failure_rolls_back_and_lost_commit_reconciles_fresh(complete_run):
    complete, capture, options, tables, _, store, _ = complete_run
    snapshot = capture()
    store["fail_cells"] = True
    with pytest.raises(complete.IngestionPersistenceError) as error:
        complete.persist_ingestion(snapshot, **options)
    assert SECRET not in str(error.value)
    assert set(tables) == {"documents"} and not store["guard"]
    store.update(fail_cells=False, lose_commit=True)
    with pytest.raises(complete.IngestionCommitUncertain) as error:
        complete.persist_ingestion(snapshot, **options)
    assert error.value.identity == snapshot.identity and SECRET not in str(error.value)
    count = store["sessions"]
    graph = complete.reconcile_ingestion(snapshot.identity, session_factory=options["session_factory"])
    assert store["sessions"] == count + 1 and len(graph.cells) == 8
    with pytest.raises(complete.IngestionSnapshotConflict):
        complete.reconcile_ingestion(replace(snapshot.identity, snapshot_fingerprint="other"),
                                     session_factory=options["session_factory"])


def test_persists_sanitized_failed_attempt_and_successful_capture(complete_run):
    complete, capture, options, tables, _, _, loader = complete_run
    success = loader.return_value
    loader.side_effect = [ManagedIngestionError("source_unavailable", SECRET),
                          replace(success, ingestion=replace(success.ingestion, status="completed", errors=()))]
    failed = capture()
    receipt = complete.persist_ingestion(failed, **options)
    assert receipt.run_id == 1 and not receipt.source_ids.pages
    assert tables["ingestion_runs"][0].status == "failed" and tables["ingestion_runs"][0].document_id is None
    assert SECRET not in repr(tables["ingestion_runs"][0].errors)
    assert complete.persist_ingestion(capture(2), **options).run_id == 2
    assert tables["ingestion_runs"][1].status == "completed"


def test_live_harness_compares_round_trip_raw_evidence(complete_run):
    from src.database.verify_ingestion_persistence import VerificationError, _compare_graph

    complete, capture, options, _, _, _, _ = complete_run
    snapshot = capture()
    persisted = complete.persist_ingestion(snapshot, **options)
    graph = complete.get_ingestion_by_id(persisted.run_id, session_factory=options["session_factory"])
    _compare_graph(snapshot, graph)
    graph.cells[2].raw_text = "mismatched"
    with pytest.raises(VerificationError, match="table_cells"):
        _compare_graph(snapshot, graph)
