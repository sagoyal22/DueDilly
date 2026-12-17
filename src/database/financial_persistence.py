"""Persist an immutable draft extraction within an existing PostgreSQL transaction."""

from dataclasses import asdict, dataclass
from datetime import datetime, timezone
from types import MappingProxyType
from collections.abc import Mapping
from typing import Literal
from uuid import UUID

from sqlalchemy import select
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.orm import Session

from src.database.ingestion_persistence import IngestionRequest, _locator, _request_configuration, _text
from src.database.ingestion_runs import (
    _SEAL, PersistedIngestionEvidence, _capture_identity, _fingerprint, _stored_identity, _values, _verified_graph,
)
from src.database.models import FinancialExtractionRun, IngestionRun
from src.financial.pipeline import FinancialPipelineResult, SCHEMA_VERSION, _json_ready, _validate_extraction
from src.financial.record_extractor import CellIdentity
from src.ingestion.managed import ManagedIngestionResult

_STATUSES = {"completed", "completed_with_warnings", "no_statements", "no_eligible_cells",
             "partial", "ingestion_failed", "financial_extraction_failed"}


class FinancialSnapshotError(ValueError):
    """Financial evidence conflicts with its selected source or request."""


class FinancialSnapshotConflict(FinancialSnapshotError):
    """The persistence UUID belongs to a different extraction snapshot."""


@dataclass(frozen=True, slots=True)
class FinancialExtractionRequest:
    persistence_key: UUID
    ingestion_run_id: int
    source_locator: str
    build_id: str | None
    taxonomy_identity: str
    configuration: dict
    started_at: datetime | None = None
    finished_at: datetime | None = None


@dataclass(frozen=True, slots=True)
class PersistedFinancialExtraction:
    id: int
    ingestion_run_id: int
    persistence_key: UUID
    request_fingerprint: bytes
    snapshot_fingerprint: str
    disposition: Literal["created", "reused"]
    draft_cells: Mapping[CellIdentity, int]


def _require(condition: bool, message: str) -> None:
    if not condition:
        raise FinancialSnapshotError(message)


def _match_ingestion(result: FinancialPipelineResult, graph: PersistedIngestionEvidence) -> None:
    run = graph.run
    source = result.ingestion
    if run.status == "failed":
        _require(result.status == "ingestion_failed" and result.financial is None
                 and (source is None or (
                     source.status == "failed" and source.document is None
                     and not source.statement_sets and not source.financial_statements
                 )), "A failed parent cannot supply accepted financial evidence.")
        return

    document = graph.registered_document
    _require(source is not None and source.document is not None and document is not None
             and source.document_id == document.managed.identity.sha256_hex and source.status == run.status
             and result.status != "ingestion_failed",
             "The financial result does not use the selected verified ingestion source.")
    request = IngestionRequest(
        run.persistence_key, run.source_locator, run.pipeline_version, run.extractor_version,
        run.payload_schema_version, {key: value for key, value in run.configuration.items() if key != _SEAL},
        run.started_at, run.finished_at, document.managed.identity,
    )
    captured = ManagedIngestionResult(document, source, run.source_locator)
    legacy_configuration = "configuration_hex_types" not in (run.request_manifest or {}).get("inputs", {})
    _require(_capture_identity(request, captured, None, legacy_configuration=legacy_configuration)
             == _stored_identity(run),
             "The financial result differs from the selected ingestion capture.")


def _source_slots(graph: PersistedIngestionEvidence) -> dict:
    columns = {column.id: column for column in graph.columns}
    cells = {cell.id: cell for cell in graph.cells}
    _require(len(graph.table_ids.cells) == len(cells)
             and set(graph.table_ids.cells.values()) == cells.keys(), "The persisted cell identities are ambiguous.")
    slots = {}
    for identity, id_ in graph.table_ids.cells.items():
        cell = cells[id_]
        value_role = columns[cell.column_id].role == "value"
        _require(value_role == identity.column_id.startswith("value_")
                 and (value_role or cell.eligible is None), "Persisted value positions disagree with column roles.")
        if value_role:
            slots[identity] = cell
    return slots


def _stored_cell_payload(identity: CellIdentity, cell) -> dict:
    return {
        "column_id": identity.column_id, "raw_text": cell.raw_text, "bbox": cell.bbox, "status": cell.status,
        "eligibility": None if cell.eligible is None else {
            "eligible": cell.eligible, "exclusion_reasons": cell.exclusion_reasons,
            "review_indicators": cell.review_indicators,
        },
    }


def _serialize_snapshot(result: FinancialPipelineResult, graph: PersistedIngestionEvidence) -> tuple[dict | None, dict]:
    _require(result.status in _STATUSES, "Unsupported financial extraction outcome.")
    extraction = result.financial
    _require(extraction is not None or result.status not in {"completed", "completed_with_warnings", "no_eligible_cells"},
             "The financial outcome requires a draft snapshot.")
    if extraction is None:
        return None, {}
    _require(result.status not in {"no_statements", "ingestion_failed"},
             "The financial outcome cannot carry a draft snapshot.")
    _require(not extraction.failures or result.status in {"partial", "financial_extraction_failed"},
             "Assembly failures require a partial or failed financial outcome.")
    _require(result.status != "no_eligible_cells" or extraction.summary.eligible_slots == 0,
             "The no-eligible-cells outcome contains eligible slots.")
    try:
        _validate_extraction(extraction, result.ingestion)
    except ValueError:
        raise FinancialSnapshotError("Financial extraction counts or authority disagree with ingestion evidence.") from None
    slots = _source_slots(graph)
    statements = {row.id: row for row in graph.statements}
    seen = set()
    drafts = {}

    def adapt(identity, cell, value, *, eligible):
        stored = slots.get(identity)
        _require(stored is not None and identity not in seen,
                 "A financial source is missing, duplicated or outside the selected ingestion run.")
        _require(_json_ready(asdict(cell)) == _stored_cell_payload(identity, stored),
                 "Draft source token, geometry or eligibility differs.")
        _require((stored.eligible is True) == eligible, "The source slot is in the wrong extraction category.")
        seen.add(identity)
        return {"cell_id": stored.id, "value": _json_ready(asdict(value))}

    records = []
    for draft in extraction.records:
        observation = draft.observation
        source = observation.source
        value = observation.value
        _require(source.ingestion_run_id == graph.run.id and source.column_role == "value",
                 "The draft does not cite the selected ingestion run.")
        _require(observation.reporting_company_id is None and observation.review_status == "needs_review"
                 and not (value.currency_verified or value.units_verified)
                 and all(item is None for item in (value.normalized_amount, value.normalized_unit, value.unit_multiplier,
                                                   value.normalization_convention_version)),
                 "Draft snapshots cannot contain approval, company binding or validation normalization.")
        _require((str(value.reported_amount), value.reported_scale, observation.period) == (
            str(draft.parsing.amount), draft.parsing.reported_scale, draft.period.period,
        ), "Draft reported amount, precision or period differs from its extraction evidence.")
        identity = CellIdentity(source.document_id, source.statement_set_key, source.statement_id,
                                observation.statement_type, source.block_id, source.row_id, source.cell.column_id,
                                source.page_number)
        statement_ref = graph.source_ids.statements.get((source.statement_set_key, source.statement_id))
        statement = statements.get(statement_ref.statement_id) if statement_ref is not None else None
        _require(statement is not None and (observation.reporting_scope, observation.reporting_entity) == (
            statement.reporting_scope, statement.reported_entity,
        ), "Draft scope or reported entity differs from the persisted source statement.")
        entry = adapt(identity, source.cell, draft, eligible=True)
        records.append(entry)
        drafts[identity] = entry["cell_id"]
    exclusions = [adapt(item.identity, item.cell, item, eligible=False) for item in extraction.exclusions]
    failures = [adapt(item.identity, item.cell, item, eligible=True) for item in extraction.failures]
    _require(seen == slots.keys(), "The extraction snapshot does not account for every persisted value slot.")
    return {
        "records": records, "exclusions": exclusions, "failures": failures,
        "summary": _json_ready(asdict(extraction.summary)),
        "by_statement_type": {key: _json_ready(asdict(counts)) for key, counts in extraction.by_statement_type.items()},
    }, drafts


def _prepare(request: FinancialExtractionRequest, result: FinancialPipelineResult,
             graph: PersistedIngestionEvidence) -> tuple[dict, str, dict]:
    _locator(request.source_locator)
    _require(isinstance(request.persistence_key, UUID) and request.ingestion_run_id == graph.run.id
             and request.persistence_key != graph.run.persistence_key,
             "A separate extraction UUID and the exact parent ingestion run are required.")
    _require(_text(request.taxonomy_identity) and (request.build_id is None or _text(request.build_id))
             and type(request.configuration) is dict, "Provide taxonomy identity and safe JSON configuration.")
    times = (request.started_at, request.finished_at)
    _require(times == (None, None) or (all(isinstance(item, datetime) and item.utcoffset() is not None for item in times)
             and request.started_at.astimezone(timezone.utc) <= request.finished_at.astimezone(timezone.utc)),
             "Extraction timestamps must both be absent or ordered timezone-aware values.")
    _match_ingestion(result, graph)
    snapshot, drafts = _serialize_snapshot(result, graph)
    parent = _stored_identity(graph.run)
    manifest = {"layer": "financial_extraction", "mode": "execute", "version": 1, "inputs": {
        "ingestion": {"persistence_key": str(parent.persistence_key), "request_sha256": parent.request_fingerprint.hex(),
                      "capture_sha256": parent.snapshot_fingerprint},
        "source_locator": request.source_locator, "build_id": request.build_id,
        "taxonomy_identity": request.taxonomy_identity, **_request_configuration(request.configuration),
    }}
    request_digest = bytes.fromhex(_fingerprint(manifest))
    errors = [{"stage": error.stage, "code": error.code, "exception_type": error.exception_type,
               "message": (f"The {error.stage.replace('_', ' ')} stage failed."
                           if error.exception_type is not None else error.message)} for error in result.pipeline_errors]
    values = {
        "persistence_key": request.persistence_key, "request_fingerprint": request_digest, "fingerprint_version": 1,
        "request_manifest": manifest, "ingestion_run_id": graph.run.id, "source_locator": request.source_locator,
        "status": result.status, "build_id": request.build_id, "payload_schema_version": SCHEMA_VERSION,
        "started_at": request.started_at, "finished_at": request.finished_at, "financial_stage": asdict(result.financial_stage),
        "metrics": asdict(result.metrics), "pipeline_errors": errors, "financial_snapshot": snapshot,
    }
    capture = {key: item for key, item in values.items()
               if key not in {"persistence_key", "ingestion_run_id", "financial_snapshot"}}
    if snapshot is not None:
        records = []
        for entry in snapshot["records"]:
            record = entry["value"]
            observation = record["observation"]
            source = {key: item for key, item in observation["source"].items() if key != "ingestion_run_id"}
            records.append({**record, "observation": {**observation, "source": source}})
        capture["financial_snapshot"] = {
            **snapshot,
            "records": records,
            "exclusions": [entry["value"] for entry in snapshot["exclusions"]],
            "failures": [entry["value"] for entry in snapshot["failures"]],
        }
    else:
        capture["financial_snapshot"] = None
    return values, _fingerprint(capture), drafts


class FinancialExtractionRepository:
    """Insert or replay draft evidence. The calling transaction owns commit and rollback."""

    def __init__(self, session: Session) -> None:
        self._session = session

    def insert(self, request: FinancialExtractionRequest, result: FinancialPipelineResult) -> PersistedFinancialExtraction:
        session = self._session
        _require(session.in_transaction(), "Financial snapshot writes require a caller-owned transaction.")
        connection = session.connection()
        _require(connection.dialect.name == "postgresql" and not connection.connection.driver_connection.autocommit
                 and connection.get_isolation_level() == "READ COMMITTED",
                 "Financial snapshot writes require PostgreSQL READ COMMITTED with autocommit disabled.")
        parent = session.get(IngestionRun, request.ingestion_run_id)
        _require(parent is not None, "The selected ingestion run does not exist.")
        graph = _verified_graph(session, parent)
        values, fingerprint, drafts = _prepare(request, result, graph)
        claim = (insert(FinancialExtractionRun).values(**values)
                 .on_conflict_do_nothing(index_elements=[FinancialExtractionRun.persistence_key])
                 .returning(FinancialExtractionRun.id))
        run_id = session.execute(claim).scalar_one_or_none()
        disposition = "created"
        if run_id is None:
            winner = session.execute(select(FinancialExtractionRun).where(
                FinancialExtractionRun.persistence_key == request.persistence_key,
            )).scalar_one_or_none()
            if winner is None or _values(winner, "id", "recorded_at") != values:
                raise FinancialSnapshotConflict("The extraction UUID belongs to a different request or snapshot.")
            run_id, disposition = winner.id, "reused"
        return PersistedFinancialExtraction(run_id, parent.id, request.persistence_key, values["request_fingerprint"],
                                            fingerprint, disposition, MappingProxyType(drafts))
