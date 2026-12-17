"""Capture, atomically persist, and retrieve complete ingestion evidence."""

from collections import Counter
from contextlib import nullcontext
from dataclasses import dataclass, replace
from datetime import date, datetime, timezone
from hashlib import sha256
import json
from types import MappingProxyType
from typing import Literal
from uuid import UUID
from weakref import WeakSet

from sqlalchemy import select
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.orm import Session, sessionmaker

from src.database.connection import DatabaseConnectionError, DatabaseSessionError, open_session, transaction
from src.database.document_registration import DocumentRepository, PersistedDocument
from src.database.ingestion_persistence import (
    IngestionEvidenceRepository, IngestionIdentityMap, IngestionMappingError, IngestionRequest,
    IngestionTableIdentityMap, RunPageRef, StatementRef, _table_rows, identify_ingestion_request,
)
from src.database.models import (
    IngestionRun, RunPage, Statement, StatementDetection, StatementSet, TableBlock, TableCell, TableColumn, TableRow,
)
from src.financial.record_extractor import CellIdentity
from src.ingestion.managed import ManagedIngestionError, ManagedIngestionResult, ingest_managed_document
from src.storage.base import DocumentStorage, StorageError
from src.storage.identity import DocumentIdentityError, StorageKeyError

_SEAL = "_due_dilly_ingestion_snapshot"


class IngestionPersistenceError(RuntimeError):
    """A safe complete-run persistence or retrieval error."""


class IngestionSnapshotConflict(IngestionPersistenceError):
    """The persistence UUID belongs to a different request or capture."""


class IngestionEvidenceIncomplete(IngestionPersistenceError):
    """Stored rows failed complete-evidence verification."""


@dataclass(frozen=True, slots=True)
class IngestionRetryIdentity:
    persistence_key: UUID
    request_fingerprint: bytes
    snapshot_fingerprint: str


class IngestionCommitUncertain(IngestionPersistenceError):
    def __init__(self, identity: IngestionRetryIdentity) -> None:
        self.identity = identity
        super().__init__("Ingestion finalization is uncertain. Reconcile the saved request and snapshot in a fresh session.")


@dataclass(frozen=True, slots=True, weakref_slot=True, repr=False, eq=False)
class CapturedIngestion:
    """Process-local capture issued by the protected ingestion boundary."""

    identity: IngestionRetryIdentity
    _request: IngestionRequest
    _managed: ManagedIngestionResult | None
    _failure: ManagedIngestionError | None

    @property
    def managed_result(self) -> ManagedIngestionResult | None:
        """Expose the captured input for downstream financial extraction."""
        return self._managed


_issued_captures: WeakSet[CapturedIngestion] = WeakSet()


@dataclass(frozen=True, slots=True)
class PersistedIngestionEvidence:
    run: IngestionRun
    registered_document: PersistedDocument | None
    pages: tuple[RunPage, ...]
    statement_sets: tuple[StatementSet, ...]
    statements: tuple[Statement, ...]
    detections: tuple[StatementDetection, ...]
    blocks: tuple[TableBlock, ...]
    rows: tuple[TableRow, ...]
    columns: tuple[TableColumn, ...]
    cells: tuple[TableCell, ...]
    source_ids: IngestionIdentityMap
    table_ids: IngestionTableIdentityMap


@dataclass(frozen=True, slots=True)
class PersistedIngestion:
    run_id: int
    disposition: Literal["created", "reused"]
    identity: IngestionRetryIdentity
    source_ids: IngestionIdentityMap
    table_ids: IngestionTableIdentityMap


def _json_default(value):
    if isinstance(value, datetime):
        return value.astimezone(timezone.utc).isoformat()
    if isinstance(value, date):
        return value.isoformat()
    if isinstance(value, bytes):
        return value.hex()
    raise TypeError("Unsupported snapshot value.")


def _fingerprint(payload) -> str:
    try:
        encoded = json.dumps(payload, sort_keys=True, ensure_ascii=False, separators=(",", ":"), allow_nan=False,
                             default=_json_default).encode("utf-8")
    except (TypeError, ValueError, UnicodeError):
        raise IngestionMappingError("Ingestion evidence cannot be encoded as canonical JSON.") from None
    return sha256(encoded).hexdigest()


def _capture_identity(request, managed, failure, *, legacy_configuration=False) -> IngestionRetryIdentity:
    identity = identify_ingestion_request(request)
    request_digest = identity.request_fingerprint
    if legacy_configuration:
        manifest = identity.request_manifest
        inputs = {key: item for key, item in manifest["inputs"].items() if key != "configuration_hex_types"}
        request_digest = bytes.fromhex(_fingerprint({**manifest, "inputs": inputs}))
    digest = _fingerprint({
        "version": 1, "request": request_digest, "payload_schema_version": request.payload_schema_version,
        "started_at": request.started_at, "finished_at": request.finished_at,
        "result": managed.to_dict()["ingestion"] if managed is not None else {"failed": failure.code},
        "managed_source": managed.registered_document.managed.key if managed is not None else None,
    })
    return IngestionRetryIdentity(request.persistence_key, request_digest, digest)


def capture_ingestion(
    document_id: int, *, persistence_key: UUID, source_locator: str, pipeline_version: str, extractor_version: str,
    payload_schema_version: int, configuration: dict, storage: DocumentStorage, session_factory: sessionmaker[Session],
) -> CapturedIngestion:
    """Capture an authorized invocation through the real protected ingestion entry point."""
    started = datetime.now(timezone.utc)
    request = IngestionRequest(persistence_key, source_locator, pipeline_version, extractor_version,
                               payload_schema_version, configuration, started, started, None)
    identify_ingestion_request(request)
    if _SEAL in configuration:
        raise IngestionMappingError("Ingestion configuration uses a reserved snapshot field.")
    managed = failure = None
    try:
        managed = ingest_managed_document(document_id, storage=storage, session_factory=session_factory,
                                         submitted_locator=source_locator)
    except ManagedIngestionError as error:
        failure = ManagedIngestionError(error.code, "Managed source ingestion failed.")
    request = replace(request, finished_at=datetime.now(timezone.utc),
                      submitted_identity=managed.registered_document.managed.identity if managed is not None else None)
    capture = CapturedIngestion(_capture_identity(request, managed, failure), request, managed, failure)
    _issued_captures.add(capture)
    return capture


def _values(row, *exclude: str) -> dict:
    return {column.key: getattr(row, column.key) for column in row.__table__.columns if column.key not in exclude}


def _stored_identity(run: IngestionRun) -> IngestionRetryIdentity:
    seal = run.configuration.get(_SEAL)
    if not isinstance(seal, dict) or seal.get("version") != 1 or not isinstance(seal.get("capture_sha256"), str):
        raise IngestionEvidenceIncomplete("The stored run has no supported complete evidence seal.")
    return IngestionRetryIdentity(run.persistence_key, run.request_fingerprint, seal["capture_sha256"])


def _load_rows(session, model, statement) -> tuple:
    # Use fresh data-only model instances so returned values never trigger lazy loads.
    return tuple(model(**row) for row in session.execute(statement).mappings())


def _load_graph(session: Session, run: IngestionRun) -> PersistedIngestionEvidence:
    run_id = run.id
    pages = _load_rows(session, RunPage, select(RunPage.__table__).where(RunPage.run_id == run_id)
                       .order_by(RunPage.page_number))
    sets = _load_rows(session, StatementSet, select(StatementSet.__table__).where(StatementSet.run_id == run_id)
                      .order_by(StatementSet.set_ordinal))
    statements = _load_rows(session, Statement, select(Statement.__table__).where(Statement.run_id == run_id)
                            .order_by(Statement.statement_ordinal))
    detections = _load_rows(session, StatementDetection, select(StatementDetection.__table__)
                            .join(StatementSet.__table__, StatementSet.id == StatementDetection.set_id)
                            .where(StatementDetection.run_id == run_id)
                            .order_by(StatementSet.set_ordinal, StatementDetection.detection_ordinal))
    blocks = _load_rows(session, TableBlock, select(TableBlock.__table__)
                         .join(Statement.__table__, Statement.id == TableBlock.statement_id)
                         .where(TableBlock.run_id == run_id)
                         .order_by(Statement.statement_ordinal, TableBlock.block_ordinal))
    block_order = (Statement.statement_ordinal, TableBlock.block_ordinal)
    rows = _load_rows(session, TableRow, select(TableRow.__table__)
                       .join(TableBlock.__table__, TableBlock.id == TableRow.block_id)
                       .join(Statement.__table__, Statement.id == TableBlock.statement_id)
                       .where(TableBlock.run_id == run_id).order_by(*block_order, TableRow.row_ordinal))
    columns = _load_rows(session, TableColumn, select(TableColumn.__table__)
                          .join(TableBlock.__table__, TableBlock.id == TableColumn.block_id)
                          .join(Statement.__table__, Statement.id == TableBlock.statement_id)
                          .where(TableBlock.run_id == run_id).order_by(*block_order, TableColumn.column_ordinal))
    cells = _load_rows(session, TableCell, select(TableCell.__table__)
                        .join(TableBlock.__table__, TableBlock.id == TableCell.block_id)
                        .join(Statement.__table__, Statement.id == TableBlock.statement_id)
                        .join(TableRow.__table__, TableRow.id == TableCell.row_id)
                        .join(TableColumn.__table__, TableColumn.id == TableCell.column_id)
                        .where(TableBlock.run_id == run_id)
                        .order_by(*block_order, TableRow.row_ordinal, TableColumn.column_ordinal))
    try:
        content = run.request_manifest["inputs"]["content"]
        document_hash = content.get("sha256")
        document = None
        if run.document_id is not None:
            document = DocumentRepository(session).get_by_id(run.document_id)
            if (document is None or document.managed.identity.sha256_hex != document_hash
                    or document.managed.identity.byte_length != content.get("byte_length")):
                raise IngestionEvidenceIncomplete("The stored run conflicts with its registered document identity.")
        set_keys = {row.id: row.source_set_key for row in sets}
        statement_keys = {row.id: (set_keys[row.set_id], row.source_statement_key) for row in statements}
        statement_types = {row.id: row.statement_type for row in statements}
        block_keys = {row.id: (*statement_keys[row.statement_id], row.source_block_key) for row in blocks}
        block_rows = {row.id: row for row in blocks}
        row_keys = {row.id: row.source_row_key for row in rows}
        column_keys = {row.id: row.source_column_key for row in columns}
        source_ids = IngestionIdentityMap(
            run_id, MappingProxyType({row.page_number: RunPageRef(run_id, row.page_number) for row in pages}),
            MappingProxyType({key: id_ for id_, key in set_keys.items()}),
            MappingProxyType({statement_keys[row.id]: StatementRef(run_id, row.set_id, row.id, tuple(row.source_pages))
                              for row in statements}),
            MappingProxyType({(set_keys[row.set_id], row.detection_ordinal): row.id for row in detections}),
        )
        table_ids = IngestionTableIdentityMap(
            run_id, MappingProxyType({key: id_ for id_, key in block_keys.items()}),
            MappingProxyType({(block_keys[row.block_id], row.source_row_key): row.id for row in rows}),
            MappingProxyType({(block_keys[row.block_id], row.source_column_key): row.id for row in columns}),
            MappingProxyType({
                CellIdentity(document_hash, *block_keys[row.block_id][:2],
                             statement_types[block_rows[row.block_id].statement_id], block_keys[row.block_id][2],
                             row_keys[row.row_id], column_keys[row.column_id], block_rows[row.block_id].page_number): row.id
                for row in cells
            }),
        )
    except (KeyError, TypeError, AttributeError, ValueError, DocumentIdentityError):
        raise IngestionEvidenceIncomplete("Stored source identities cannot be reconstructed.") from None
    return PersistedIngestionEvidence(IngestionRun(**_values(run)), document, pages, sets, statements, detections, blocks,
                                     rows, columns, cells, source_ids, table_ids)


def _graph_fingerprint(graph: PersistedIngestionEvidence) -> str:
    """Seal all mapped evidence with source keys in place of generated relationship IDs."""
    run = _values(graph.run, "id", "document_id", "persistence_key", "recorded_at")
    run["configuration"] = {key: value for key, value in run["configuration"].items() if key != _SEAL}
    sets = {id_: key for key, id_ in graph.source_ids.statement_sets.items()}
    statements = {ref.statement_id: key for key, ref in graph.source_ids.statements.items()}
    blocks = {id_: key for key, id_ in graph.table_ids.blocks.items()}
    rows = {id_: key for key, id_ in graph.table_ids.rows.items()}
    columns = {id_: key for key, id_ in graph.table_ids.columns.items()}
    managed = graph.registered_document.managed if graph.registered_document is not None else None
    return _fingerprint({
        "version": 1, "run": run, "managed_source": (managed.backend, managed.key) if managed is not None else None,
        "pages": [_values(row, "run_id") for row in graph.pages],
        "sets": [_values(row, "id", "run_id") for row in graph.statement_sets],
        "statements": [(_values(row, "id", "run_id", "set_id"), sets[row.set_id]) for row in graph.statements],
        "detections": [(_values(row, "id", "run_id", "set_id", "statement_id"), sets[row.set_id],
                        statements[row.statement_id] if row.statement_id is not None else None)
                       for row in graph.detections],
        "blocks": [(_values(row, "id", "run_id", "statement_id"), statements[row.statement_id]) for row in graph.blocks],
        "rows": [(_values(row, "id", "block_id"), blocks[row.block_id]) for row in graph.rows],
        "columns": [(_values(row, "id", "block_id"), blocks[row.block_id]) for row in graph.columns],
        "cells": [(_values(row, "id", "block_id", "row_id", "column_id"), blocks[row.block_id],
                   rows[row.row_id], columns[row.column_id]) for row in graph.cells],
    })


def _verified_graph(session: Session, run: IngestionRun) -> PersistedIngestionEvidence:
    _stored_identity(run)
    graph = _load_graph(session, run)
    if _graph_fingerprint(graph) != run.configuration[_SEAL].get("graph_sha256"):
        raise IngestionEvidenceIncomplete("The stored graph differs from its complete evidence seal.")
    return graph


def _read_run(session: Session, key: UUID) -> IngestionRun | None:
    return session.execute(select(IngestionRun).where(IngestionRun.persistence_key == key)).scalar_one_or_none()


def get_ingestion_by_id(run_id: int, *, session_factory: sessionmaker[Session]) -> PersistedIngestionEvidence | None:
    with open_session(session_factory) as session:
        run = session.get(IngestionRun, run_id)
        return _verified_graph(session, run) if run is not None else None


def get_ingestion_by_key(key: UUID, *, session_factory: sessionmaker[Session]) -> PersistedIngestionEvidence | None:
    with open_session(session_factory) as session:
        run = _read_run(session, key)
        return _verified_graph(session, run) if run is not None else None


def reconcile_ingestion(identity: IngestionRetryIdentity, *,
                        session_factory: sessionmaker[Session]) -> PersistedIngestionEvidence | None:
    with open_session(session_factory) as session:
        run = _read_run(session, identity.persistence_key)
        if run is None:
            return None
        if _stored_identity(run) != identity:
            raise IngestionSnapshotConflict("The stored ingestion differs from the expected request or snapshot.")
        return _verified_graph(session, run)


def list_document_ingestions(
    document_id: int, *, session_factory: sessionmaker[Session], limit: int = 100,
) -> tuple[IngestionRun, ...]:
    if type(limit) is not int or not 1 <= limit <= 1000:
        raise ValueError("Ingestion history limit must be from 1 through 1000.")
    with open_session(session_factory) as session:
        return _load_rows(session, IngestionRun, select(IngestionRun.__table__)
                          .where(IngestionRun.document_id == document_id)
                          .order_by(IngestionRun.recorded_at.desc(), IngestionRun.id.desc()).limit(limit))


def _verify_coverage(graph, source_ids, table_ids, managed) -> None:
    if graph.source_ids != source_ids or (table_ids is not None and graph.table_ids != table_ids):
        raise IngestionEvidenceIncomplete("Read-back source identities differ from the inserted evidence.")
    if managed is None:
        expected = Counter()
    else:
        result = managed.ingestion
        expected = Counter(pages=len(result.document.pages), statement_sets=len(result.statement_sets),
                           statements=len(result.financial_statements), detections=len(result.detections))
        for statement in result.financial_statements:
            for block in statement.blocks:
                expected.update(blocks=1, rows=len(block.rows), columns=len(block.columns),
                                cells=sum(len(row.cells) for row in block.rows))
    if expected != Counter({name: len(getattr(graph, name))
                            for name in ("pages", "statement_sets", "statements", "detections",
                                         "blocks", "rows", "columns", "cells")}):
        raise IngestionEvidenceIncomplete("Read-back row counts differ from the captured evidence.")


def _write(session: Session, capture: CapturedIngestion) -> PersistedIngestion:
    repo = IngestionEvidenceRepository(session)
    repo._require_transaction()
    if session.connection().get_isolation_level() != "READ COMMITTED":
        raise IngestionPersistenceError("Ingestion persistence requires PostgreSQL READ COMMITTED.")
    managed, request, identity = capture._managed, capture._request, capture.identity
    run, rows = (repo.prepare_managed(managed, request) if managed is not None
                 else repo.prepare_failed(capture._failure, request))
    if managed is not None:
        sets = {key: row.set_ordinal for key, row in rows.sets.items()}
        _table_rows(managed.ingestion, IngestionIdentityMap(
            0, {row.page_number: RunPageRef(0, row.page_number) for row in rows.pages}, sets,
            {key: StatementRef(0, sets[key[0]], row.statement_ordinal, tuple(row.source_pages))
             for key, row in rows.statements.items()}, {},
        ))
    claim = (
        insert(IngestionRun).values(**_values(run, "id", "recorded_at"))
        .on_conflict_do_nothing(index_elements=[IngestionRun.persistence_key]).returning(IngestionRun.id)
    )
    run_id = session.execute(claim).scalar_one_or_none()
    if run_id is None:
        winner = _read_run(session, identity.persistence_key)
        if winner is None:
            raise IngestionEvidenceIncomplete("The conflicting run could not be read.")
        if _stored_identity(winner) != identity or winner.document_id != run.document_id:
            raise IngestionSnapshotConflict("The persistence key already belongs to a different request or capture.")
        graph = _verified_graph(session, winner)
        return PersistedIngestion(winner.id, "reused", identity, graph.source_ids, graph.table_ids)

    source_ids = repo._insert(run, rows, claimed_id=run_id)
    table_ids = repo.insert_tables(managed, source_ids) if managed is not None else None
    inserted = session.get(IngestionRun, run_id)
    graph = _load_graph(session, inserted)
    _verify_coverage(graph, source_ids, table_ids, managed)
    inserted.configuration = {**inserted.configuration, _SEAL: {
        "version": 1, "capture_sha256": identity.snapshot_fingerprint, "graph_sha256": _graph_fingerprint(graph),
    }}
    session.flush()
    return PersistedIngestion(run_id, "created", identity, graph.source_ids, graph.table_ids)


def persist_ingestion(
    capture: CapturedIngestion, *, storage: DocumentStorage, session_factory: sessionmaker[Session],
) -> PersistedIngestion:
    """Persist a trusted capture, with verified bytes protected through transaction finalization."""
    if (not isinstance(capture, CapturedIngestion) or capture not in _issued_captures
            or (capture._managed is None) == (capture._failure is None)
            or capture.identity != _capture_identity(capture._request, capture._managed, capture._failure)):
        raise IngestionMappingError("An intact capture from protected ingestion is required.")
    result = None
    try:
        guard = (storage.open_verified(capture._managed.registered_document.managed)
                 if capture._managed is not None else nullcontext())
        with guard, transaction(session_factory) as session:
            result = _write(session, capture)
    except (DatabaseConnectionError, DatabaseSessionError):
        if result is not None:
            raise IngestionCommitUncertain(capture.identity) from None
        raise IngestionPersistenceError("The ingestion transaction failed before finalization.") from None
    except (StorageError, StorageKeyError, DocumentIdentityError, OSError):
        if result is not None:
            raise IngestionCommitUncertain(capture.identity) from None
        raise IngestionPersistenceError("Protected access to the captured source failed.") from None
    return result
