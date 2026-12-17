"""Offline financial snapshot mapping from the existing ingestion and assembly contracts."""

from contextlib import contextmanager
from dataclasses import replace
from datetime import datetime, timezone
from decimal import Decimal
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import MagicMock, Mock
from uuid import UUID

import pytest
from sqlalchemy.dialects import postgresql
from sqlalchemy.exc import OperationalError

from src.database import financial_persistence as persistence
from src.database.connection import DatabaseSessionError, transaction
from src.database.document_registration import PersistedDocument
from src.database.ingestion_persistence import IngestionIdentityMap, IngestionRequest, RunPageRef, StatementRef, _table_rows
from src.database.ingestion_runs import _SEAL, _capture_identity
from src.database.models import FinancialExtractionRun, IngestionRun
from src.financial.pipeline import FinancialPipelineError, extract_from_ingestion
from src.financial.record_extractor import AssemblyFailure, _counts
from src.ingestion.managed import ManagedIngestionResult
from src.ingestion.pipeline import ingest_document
from src.storage.base import ManagedDocument
from src.storage.identity import compute_file_identity, storage_key
from test_financial_pipeline import pdf

NOW = datetime(2026, 1, 1, tzinfo=timezone.utc)
SECRET = "sensitive @:/%?#"


def sealed_fixture(path, *, run_id=7):
    """Build offline counterparts of the sealed graph's cell and parent fields."""
    result = ingest_document(path)
    identity = compute_file_identity(path)
    managed = ManagedDocument("local", storage_key(identity.sha256_hex), identity)
    source = Path(managed.key)
    result = replace(result, source_path=source, document=replace(result.document, source_path=source))
    document = PersistedDocument(8, managed)
    locator = "reports/draft.pdf"
    request = IngestionRequest(UUID(int=run_id), locator, "ingest-build", "table-build", 1, {}, NOW, NOW, identity)
    capture = _capture_identity(request, ManagedIngestionResult(document, result, locator), None)
    run = IngestionRun(
        id=run_id, status=result.status, persistence_key=request.persistence_key, source_locator=locator,
        request_fingerprint=capture.request_fingerprint, pipeline_version=request.pipeline_version,
        extractor_version=request.extractor_version, payload_schema_version=1, started_at=NOW, finished_at=NOW,
        configuration={_SEAL: {"version": 1, "capture_sha256": capture.snapshot_fingerprint}},
    )
    sets = {group.statement_set_key: n for n, group in enumerate(result.statement_sets, 1)}
    parents = IngestionIdentityMap(run_id, {p.page_number: RunPageRef(run_id, p.page_number) for p in result.document.pages},
        sets, {(s.statement_set_key, s.statement_id): StatementRef(
            run_id, sets[s.statement_set_key], i, s.source_pages,
        ) for i, s in enumerate(result.financial_statements, 1)}, {})
    columns, cells, cell_ids = [], [], {}
    for entry in _table_rows(result, parents).values():
        for column in entry.columns.values():
            column.id = len(columns) + 1
            columns.append(column)
        for key, cell in entry.cells.items():
            cell.id = len(cells) + 1
            cell.column_id = entry.columns[key.column_id].id
            cell_ids[key] = cell.id
            cells.append(cell)
    statements = [SimpleNamespace(id=parents.statements[s.statement_set_key, s.statement_id].statement_id,
                                  reporting_scope=s.reporting_scope, reported_entity=s.reporting_entity)
                  for s in result.financial_statements]
    graph = SimpleNamespace(run=run, registered_document=document, columns=columns, cells=cells,
                            statements=statements, source_ids=parents,
                            table_ids=SimpleNamespace(cells=cell_ids))
    return result, graph


@pytest.fixture
def draft(pdf):
    source, graph = sealed_fixture(pdf)
    request = persistence.FinancialExtractionRequest(UUID(int=30), graph.run.id, graph.run.source_locator,
                                                     "financial-build", "taxonomy-build", {})
    return extract_from_ingestion(source, ingestion_run_id=graph.run.id), request, graph


def test_maps_entire_original_draft_with_exact_decimal_precision(draft):
    result, request, graph = draft
    values, fingerprint, cells = persistence._prepare(request, result, graph)
    snapshot = values["financial_snapshot"]
    assert len(fingerprint) == 64 and values["ingestion_run_id"] == graph.run.id
    assert values["started_at"] is values["finished_at"] is None
    assert values["metrics"]["ingestion_reused"] and values["financial_stage"]["elapsed_seconds"] >= 0
    assert values["request_manifest"]["inputs"]["taxonomy_identity"] == "taxonomy-build"
    assert len(cells) == len(snapshot["records"]) == 4 and len(snapshot["exclusions"]) == 2
    for key, cell_id in cells.items():
        assert graph.table_ids.cells[key] == cell_id
    record = snapshot["records"][0]["value"]
    obs = record["observation"]
    assert obs["value"]["reported_amount"] == record["parsing"]["amount"] == "12.3400"
    assert obs["value"]["reported_scale"] == 4 and obs["value"]["normalized_amount"] is None
    assert obs["reporting_company_id"] is None and obs["review_status"] == "needs_review"
    assert obs["source"]["ingestion_run_id"] == graph.run.id and obs["source"]["cell"]["raw_text"] == "12.3400"
    assert record["period"]["evidence"]["column_header"]["raw_text"] == "31 March 2025"
    assert record["mapping"]["canonical_account"]["code"] == "cash_and_cash_equivalents"
    assert snapshot["summary"]["approved"] == 0


@pytest.mark.parametrize("change", ["wrong run", "wrong block", "missing", "raw", "ineligible", "duplicate", "bound",
                                    "company binding", "normalized", "precision", "scope"])
def test_rejects_inconsistent_or_unverified_draft_sources(draft, change):
    result, request, graph = draft
    first, *remaining = result.financial.records
    obs, source = first.observation, first.observation.source
    if change == "wrong run":
        source = replace(source, ingestion_run_id=99)
    elif change == "wrong block":
        source = replace(source, block_id="unknown")
    elif change == "raw":
        source = replace(source, cell=replace(source.cell, raw_text="12"))
    elif change == "bound":
        source = replace(source, cell=replace(source.cell, bbox=(1, 2, 3, 4)))
    elif change == "company binding":
        obs = replace(obs, reporting_company_id=9)
    elif change == "normalized":
        obs = replace(obs, value=replace(obs.value, normalized_amount=Decimal("12")))
    elif change == "precision":
        obs = replace(obs, value=replace(obs.value, reported_amount=Decimal("12.34")))
    elif change == "scope":
        obs = replace(obs, reporting_scope="consolidated")
    elif change == "duplicate":
        remaining[0] = first
    elif change == "missing":
        graph.table_ids.cells.pop(next(iter(graph.table_ids.cells)))
    else:
        indexed = {cell.id: cell for cell in graph.cells}
        eligible = next(cell for cell in indexed.values() if cell.eligible)
        eligible.eligible = False
    extraction = replace(result.financial, records=(replace(first, observation=replace(obs, source=source)), *remaining))
    with pytest.raises(persistence.FinancialSnapshotError):
        persistence._prepare(request, replace(result, financial=extraction), graph)


def test_parent_capture_and_request_uuids_are_independent(draft):
    result, request, graph = draft
    other_parent = replace(result.ingestion, metrics=replace(result.ingestion.metrics, total_seconds=1))
    with pytest.raises(persistence.FinancialSnapshotError, match="selected ingestion capture"):
        persistence._prepare(request, replace(result, ingestion=other_parent), graph)
    with pytest.raises(persistence.FinancialSnapshotError, match="separate extraction UUID"):
        persistence._prepare(replace(request, persistence_key=graph.run.persistence_key), result, graph)
    original, snapshot, _ = persistence._prepare(request, result, graph)
    rerun, repeated, _ = persistence._prepare(replace(request, persistence_key=UUID(int=31)), result, graph)
    assert rerun["request_fingerprint"] == original["request_fingerprint"] and snapshot == repeated
    different, _, _ = persistence._prepare(replace(request, configuration={"overrides": []}), result, graph)
    null, _, _ = persistence._prepare(replace(request, configuration={"overrides": None}), result, graph)
    assert len({entry["request_fingerprint"] for entry in (original, different, null)}) == 3


def test_preserves_partial_and_failed_assembly_evidence(draft):
    result, request, graph = draft
    extraction = result.financial
    first, *remaining = extraction.records
    source = first.observation.source
    identity = next(key for key in graph.table_ids.cells if
                    (key.row_id, key.column_id) == (source.row_id, source.cell.column_id))
    failures = (AssemblyFailure(identity, source.cell, "unverified_period_input"),)
    counts = _counts(remaining, extraction.exclusions, failures)
    partial = replace(extraction, records=tuple(remaining), failures=failures, summary=counts,
                      by_statement_type={"balance_sheet": counts})
    values, _, refs = persistence._prepare(request, replace(result, status="partial", financial=partial), graph)
    assert values["financial_snapshot"]["failures"][0]["cell_id"] == graph.table_ids.cells[identity]
    assert identity not in refs
    failed = replace(result, status="financial_extraction_failed", financial=None, pipeline_errors=(
        FinancialPipelineError("financial_extraction", "financial_extraction_error", SECRET, "RuntimeError"),
    ))
    values, _, refs = persistence._prepare(request, failed, graph)
    assert values["financial_snapshot"] is None and not refs
    assert SECRET not in repr(values["pipeline_errors"])


def test_failed_ingestion_parent_keeps_null_snapshot(draft):
    result, request, graph = draft
    graph.run.status = "failed"
    graph.registered_document = None
    failed = replace(result, status="ingestion_failed", ingestion=None, financial=None)
    values, _, refs = persistence._prepare(request, failed, graph)
    assert values["ingestion_run_id"] == graph.run.id and values["financial_snapshot"] is None
    assert not refs


def _session(graph):
    session = MagicMock()
    session.in_transaction.return_value = True
    connection = session.connection.return_value
    connection.dialect.name = "postgresql"
    connection.connection.driver_connection.autocommit = False
    connection.get_isolation_level.return_value = "READ COMMITTED"
    session.get.return_value = graph.run
    return session


def test_claim_uses_unique_uuid_and_exact_retry_without_overwrite(draft, monkeypatch):
    result, request, graph = draft
    session = _session(graph)
    monkeypatch.setattr(persistence, "_verified_graph", Mock(return_value=graph))
    candidate = persistence._prepare(request, result, graph)[0]
    claim = Mock(**{"scalar_one_or_none.return_value": 80})
    conflict = Mock(**{"scalar_one_or_none.return_value": None})
    current = FinancialExtractionRun(id=80, **candidate)
    winner = Mock(**{"scalar_one_or_none.return_value": current})
    session.execute.side_effect = [claim, conflict, winner, conflict, winner]
    repo = persistence.FinancialExtractionRepository(session)
    created = repo.insert(request, result)
    repeated = repo.insert(request, result)
    assert created.id == repeated.id == 80
    assert created.disposition == "created" and repeated.disposition == "reused"
    assert created.draft_cells == repeated.draft_cells and created.snapshot_fingerprint == repeated.snapshot_fingerprint
    with pytest.raises(persistence.FinancialSnapshotConflict):
        repo.insert(request, replace(result, metrics=replace(result.metrics, total_seconds=10)))
    compiled = str(session.execute.call_args_list[0].args[0].compile(dialect=postgresql.dialect()))
    assert "ON CONFLICT (persistence_key) DO NOTHING RETURNING financial_extraction_runs.id" in compiled
    assert current.financial_snapshot == candidate["financial_snapshot"]
    session.commit.assert_not_called()
    session.flush.assert_not_called()


def test_extraction_replay_rejects_float_configuration_as_literal(draft, monkeypatch):
    result, request, graph = draft
    session = _session(graph)
    monkeypatch.setattr(persistence, "_verified_graph", Mock(return_value=graph))
    original = replace(request, configuration={"threshold": 0.5})
    literal = replace(request, configuration={"threshold": 0.5.hex()})
    values, _, _ = persistence._prepare(original, result, graph)
    current = FinancialExtractionRun(id=80, **values)
    session.execute.side_effect = [
        Mock(**{"scalar_one_or_none.return_value": None}),
        Mock(**{"scalar_one_or_none.return_value": current}),
    ]
    with pytest.raises(persistence.FinancialSnapshotConflict):
        persistence.FinancialExtractionRepository(session).insert(literal, result)


def test_legacy_float_ingestion_remains_a_valid_extraction_parent(draft):
    result, request, graph = draft
    run = graph.run
    config = {"threshold": 0.5}
    managed = ManagedIngestionResult(graph.registered_document, result.ingestion, run.source_locator)
    ingestion_request = IngestionRequest(
        run.persistence_key, run.source_locator, run.pipeline_version, run.extractor_version,
        run.payload_schema_version, config, run.started_at, run.finished_at,
        graph.registered_document.managed.identity,
    )
    legacy = _capture_identity(ingestion_request, managed, None, legacy_configuration=True)
    assert legacy.request_fingerprint != _capture_identity(ingestion_request, managed, None).request_fingerprint
    run.request_fingerprint = legacy.request_fingerprint
    run.request_manifest = {"inputs": {"configuration": {"threshold": 0.5.hex()}}}
    run.configuration = {**config, _SEAL: {"version": 1, "capture_sha256": legacy.snapshot_fingerprint}}
    values, _, _ = persistence._prepare(request, result, graph)
    assert values["ingestion_run_id"] == run.id


def test_database_failure_propagates_to_caller_transaction_and_redacts(draft, monkeypatch):
    result, request, graph = draft
    session = _session(graph)
    session.__enter__.return_value = session
    rolled_back = []

    @contextmanager
    def begin():
        try:
            yield
        except OperationalError:
            rolled_back.append(True)
            raise

    session.begin.side_effect = begin
    session.execute.side_effect = OperationalError("insert", {}, RuntimeError(SECRET))
    monkeypatch.setattr(persistence, "_verified_graph", Mock(return_value=graph))
    with pytest.raises(DatabaseSessionError) as error:
        with transaction(lambda: session) as active:
            persistence.FinancialExtractionRepository(active).insert(request, result)
    assert rolled_back and SECRET not in str(error.value)
    session.commit.assert_not_called()
