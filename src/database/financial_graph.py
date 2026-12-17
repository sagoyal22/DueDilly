"""Capture, persist and read complete financial validation graphs under revision 003."""

from copy import deepcopy
from dataclasses import asdict, dataclass, replace
from datetime import date
from decimal import Decimal
from uuid import UUID

from sqlalchemy import BigInteger, cast, func, select
from sqlalchemy.orm import Session, sessionmaker

from src.database.connection import DatabaseConnectionError, DatabaseSessionError, open_session, transaction
from src.database.financial_persistence import FinancialExtractionRepository, FinancialExtractionRequest, _match_ingestion
from src.database.financial_records import FinancialRecordRepository
from src.database.ingestion_persistence import _text
from src.database.ingestion_runs import PersistedIngestionEvidence, _fingerprint, _load_rows, _values
from src.database.models import FinancialExtractionRun, FinancialRecord, ValidationResult, ValidationRun, ValidationRunInput
from src.database.models.validation import ValidationResultRecord
from src.database.validation_persistence import (
    _GRAPH_SEAL, ValidationPersistenceConflict, ValidationPersistenceError, ValidationProducerRef,
    ValidationRepository, ValidationRequest, _require,
)
from src.financial.pipeline import FinancialPipelineResult, _json_ready, extract_from_ingestion
from src.financial.validation.pipeline import ValidationInputs, ValidationPipelineResult, validate_financial_results
from src.ingestion.pipeline import IngestionResult

_INTENT = "financial_materialization_v1"


@dataclass(frozen=True, slots=True)
class MaterializationIntent:
    input_ordinal: int
    cell_id: int
    expected_head_id: int | None
    allow_append: bool = False


@dataclass(frozen=True, slots=True)
class ValidationCapture:
    request: ValidationRequest
    result: ValidationPipelineResult
    intents: tuple[MaterializationIntent, ...]
    method_version: str | None = None
    actor_ref: str | None = None
    change_reason: str | None = None


@dataclass(frozen=True, slots=True)
class FinancialGraphIdentity:
    persistence_key: UUID
    request_fingerprint: bytes
    snapshot_fingerprint: str
    graph_fingerprint: str


class FinancialCommitUncertain(ValidationPersistenceError):
    def __init__(self, identity: FinancialGraphIdentity):
        super().__init__("Financial transaction outcome is uncertain. Reconcile the same capture identity.")
        self.identity = identity


@dataclass(frozen=True, slots=True)
class MaterializedRecord:
    producer: ValidationProducerRef
    record: FinancialRecord
    disposition: str


@dataclass(frozen=True, slots=True)
class FinancialGraph:
    identity: FinancialGraphIdentity
    run: ValidationRun
    inputs: tuple[ValidationRunInput, ...]
    results: tuple[ValidationResult, ...]
    participants: tuple[ValidationResultRecord, ...]
    producers: tuple[ValidationProducerRef, ...]
    materializations: tuple[MaterializedRecord, ...]
    disposition: str


def capture_extraction(ingestion: IngestionResult, source: PersistedIngestionEvidence) -> FinancialPipelineResult:
    """Assemble from an already loaded ingestion, outside the write transaction."""
    result = extract_from_ingestion(ingestion, ingestion_run_id=source.run.id)
    _match_ingestion(result, source)
    return result


def persist_extraction(request: FinancialExtractionRequest, result: FinancialPipelineResult, *,
                       session_factory: sessionmaker[Session]):
    """Commit one immutable parent capture independently of validation."""
    with transaction(session_factory) as session:
        return FinancialExtractionRepository(session).insert(request, result)


def capture_validation(request: ValidationRequest, results: tuple[FinancialPipelineResult, ...], *,
                       evidence: ValidationInputs | None = None) -> ValidationCapture:
    """Evaluate typed extractions outside the write transaction and retain the original capture for retries."""
    return ValidationCapture(deepcopy(request), validate_financial_results(deepcopy(results), evidence=evidence), ())


def _intent_request(capture):
    request = capture.request
    _require(type(request.configuration) is dict and _INTENT not in request.configuration,
             "Provide JSON configuration without the reserved materialization key.")
    for item in capture.intents:
        _require(isinstance(item, MaterializationIntent)
                 and type(item.input_ordinal) is int and item.input_ordinal > 0
                 and type(item.cell_id) is int and item.cell_id > 0
                 and (item.expected_head_id is None or type(item.expected_head_id) is int and item.expected_head_id > 0)
                 and type(item.allow_append) is bool and (not item.allow_append or item.expected_head_id is not None),
                 "A materialization needs exact cell membership and a valid expected head.")
    intents = sorted(capture.intents, key=lambda item: item.cell_id)
    _require(len({item.cell_id for item in intents}) == len(intents), "Materialization intent repeats a source cell.")
    metadata = (capture.method_version, capture.actor_ref, capture.change_reason)
    _require(all(_text(value) for value in metadata) if intents else metadata == (None, None, None),
             "Provide method, actor and reason for an explicit materialization.")
    config = {**request.configuration, _INTENT: {
        "intents": [asdict(item) for item in intents],
        "method_version": capture.method_version, "actor_ref": capture.actor_ref, "change_reason": capture.change_reason,
    }}
    return replace(request, configuration=config), intents


def _projection(row):
    """Project the exact staged readiness interpretation onto SQL columns."""
    observation = row["payload"]["review"]["interpretation"]
    _require(observation["review_status"] == "needs_review" and row["reporting_company_id"] is None,
             "Materialization cannot grant financial or company authority.")
    # Keep unverified binding in the producer evidence, outside of the financial projection.
    observation = {**observation, "reporting_company_id": None}
    period, values = observation["period"], observation["value"]
    fiscal = row["payload"]["fiscal_period"]
    _require(fiscal is None or fiscal["status"] != "verified" or period == fiscal["period"],
             "Verified fiscal evidence differs from the producing interpretation.")
    def parsed(value):
        return date.fromisoformat(value) if value is not None else None

    def decimal(value):
        return Decimal(value) if value is not None else None

    return {
        "reporting_company_id": None, "original_account_label": observation["original_account_label"],
        "account_code": observation["canonical_account_code"], "mapping_status": observation["mapping_status"],
        "scope": observation["reporting_scope"], "period_kind": period["kind"], "period_start": parsed(period["start"]),
        "period_end": parsed(period["end"]), "fiscal_status": fiscal["status"] if fiscal is not None else "unverified",
        "column_context": period["column_context"], "instant_role": period["instant_role"],
        **{key: decimal(value) if key in {"reported_amount", "normalized_amount", "unit_multiplier"} else value
           for key, value in values.items()},
        "review_status": "needs_review", "review_reasons": observation["review_reasons"],
        "interpretation": observation,
    }


def _candidates(prepared, intents):
    bases = {(item.input_ordinal, item.cell_id): item for item in prepared.producers}
    result = []
    for intent in intents:
        basis = bases.get((intent.input_ordinal, intent.cell_id))
        _require(basis is not None, "Materialization has no exact observation producer.")
        row = prepared.results[basis.result_no - 1]
        _require(row["family"] == "observation" and
                 (row["input_ordinal"], row["cell_id"]) == (basis.input_ordinal, basis.cell_id),
                 "Materialization producer disagrees with the staged observation.")
        result.append((intent, basis, _projection(row)))
    return result


def _matches(record, projection):
    return all(getattr(record, key) == value for key, value in projection.items()
               if key not in {"review_status"})


def _materialize(session, capture, run_id, candidates):
    repository = FinancialRecordRepository(session)
    for intent, _, _ in candidates:
        session.execute(select(func.pg_advisory_xact_lock(cast(intent.cell_id, BigInteger))))
    mappings = []
    for intent, basis, projection in candidates:
        history = repository.history_for_cell(intent.cell_id)
        head = history[-1] if history else None
        _require((head.id if head else None) == intent.expected_head_id, "The expected financial head is stale.")
        if head is not None and _matches(head, projection):
            record, disposition = head, "reused"
        else:
            _require(head is None or intent.allow_append, "A changed interpretation requires explicit append intent.")
            record = FinancialRecord(
                **projection, cell_id=intent.cell_id, version_no=len(history) + 1, supersedes_id=intent.expected_head_id,
                extraction_run_id=basis.extraction_run_id, validation_run_id=run_id,
                validation_input_ordinal=basis.input_ordinal, producing_result_no=basis.result_no,
                method_version=capture.method_version, actor_ref=capture.actor_ref, change_reason=capture.change_reason,
            )
            session.add(record)
            session.flush()
            disposition = "created"
        mappings.append({"result_no": basis.result_no, "record_id": record.id, "disposition": disposition})
    return mappings


def _rows(session, model, run_id, *order):
    return _load_rows(session, model, select(model.__table__).where(model.validation_run_id == run_id).order_by(*order))


def _run(session, key):
    column = ValidationRun.persistence_key if isinstance(key, UUID) else ValidationRun.id
    rows = _load_rows(session, ValidationRun, select(ValidationRun.__table__).where(column == key))
    return rows[0] if rows else None


def _graph(session, run, seal, *, disposition, prepared=None, receipt=None, candidates=None):
    """Read all graph rows and pinned materializations without consulting current heads."""
    inputs = _rows(session, ValidationRunInput, run.id, ValidationRunInput.input_ordinal)
    results = _rows(session, ValidationResult, run.id, ValidationResult.result_no)
    links = _rows(session, ValidationResultRecord, run.id, ValidationResultRecord.result_no,
                  ValidationResultRecord.role, ValidationResultRecord.ordinal)
    owned = _rows(session, FinancialRecord, run.id, FinancialRecord.producing_result_no, FinancialRecord.id)
    input_by_ordinal = {row.input_ordinal: row for row in inputs}
    producers = tuple(
        ValidationProducerRef(row.input_ordinal, input_by_ordinal[row.input_ordinal].extraction_run_id,
                              row.cell_id, row.result_no, run.id)
        for row in results if row.family == "observation" and row.payload.get("review") is not None
    )
    by_number = {item.result_no: item for item in producers}
    result_by_number = {row.result_no: row for row in results}
    ids = [mapping["record_id"] for mapping in seal["mappings"]]
    _require(len(set(ids)) == len(ids), "The financial receipt has duplicate record mappings.")
    records = _load_rows(session, FinancialRecord, select(FinancialRecord.__table__).where(FinancialRecord.id.in_(ids)))
    by_id = {row.id: row for row in records}
    materializations = []
    for mapping in seal["mappings"]:
        basis, row = by_number.get(mapping["result_no"]), by_id.get(mapping["record_id"])
        status = mapping["disposition"]
        _require(basis is not None and row is not None and row.cell_id == basis.cell_id
                 and _matches(row, _projection(_values(result_by_number[basis.result_no])))
                 and status in {"created", "reused"}, "The pinned materialization is missing or inconsistent.")
        if status == "created":
            _require((row.validation_run_id, row.validation_input_ordinal, row.producing_result_no, row.extraction_run_id)
                     == (run.id, basis.input_ordinal, basis.result_no, basis.extraction_run_id),
                     "A created financial record has a different producer.")
        materializations.append(MaterializedRecord(basis, row, status))
    _require({row.id for row in owned} == {item.record.id for item in materializations if item.disposition == "created"},
             "The validation graph contains inconsistent owned materializations.")
    if prepared is not None:
        stored = _values(run, "id", "recorded_at")
        stored["effective_evidence"] = {key: val for key, val in stored["effective_evidence"].items() if key != _GRAPH_SEAL}
        _require(stored == prepared.run
                 and [_values(row, "validation_run_id") for row in inputs] == prepared.inputs
                 and [_values(row, "validation_run_id") for row in results] == prepared.results
                 and producers == receipt.producers,
                 "Read-back validation evidence differs from the captured graph.")
        expected_links = sorted((item.as_values() for item in receipt.participants),
                                key=lambda row: (row["result_no"], row["role"], row["ordinal"]))
        _require([_values(row) for row in links] == expected_links,
                 "Read-back participants differ from the evaluated observations.")
        _require([item.producer.result_no for item in materializations] == [item.result_no for _, item, _ in candidates],
                 "Read-back materializations differ from the requested observations.")
        intent_evidence = prepared.run["request_manifest"]["inputs"]["configuration"][_INTENT]
        for (intent, _, _), item in zip(candidates, materializations, strict=True):
            expected = item.record.supersedes_id if item.disposition == "created" else item.record.id
            _require(expected == intent.expected_head_id
                     and (item.disposition != "created" or expected is None or intent.allow_append),
                     "The original materialization does not match its predecessor intent.")
            if item.disposition == "created":
                _require(all(getattr(item.record, key) == intent_evidence[key]
                             for key in ("method_version", "actor_ref", "change_reason")),
                         "Recorded materialization provenance differs from the authorized intent.")
    run_values = _values(run, "recorded_at", "persistence_key")
    run_values["effective_evidence"] = {k: v for k, v in run.effective_evidence.items() if k != _GRAPH_SEAL}
    digest = _fingerprint({
        "run": run_values, "inputs": [_values(row) for row in inputs], "results": [_values(row) for row in results],
        "participants": [_values(row) for row in links], "mappings": seal["mappings"],
        "records": [_json_ready(_values(item.record, "created_at")) | {"created_at": item.record.created_at}
                    for item in materializations],
        "capture_sha256": seal["capture_sha256"],
    })
    if "graph_sha256" in seal:
        _require(seal["graph_sha256"] == digest, "The complete financial graph failed seal verification.")
    identity = FinancialGraphIdentity(run.persistence_key, run.request_fingerprint, seal["capture_sha256"], digest)
    return FinancialGraph(identity, run, inputs, results, links, producers, tuple(materializations), disposition), digest


def _sealed_graph(session, run, *, disposition="retrieved", prepared=None, receipt=None, candidates=None):
    _require(run is not None, "The claimed validation run could not be read.")
    seal = run.effective_evidence.get(_GRAPH_SEAL)
    _require(isinstance(seal, dict) and set(seal) == {"capture_sha256", "mappings", "graph_sha256"},
             "The validation run has no supported complete financial graph seal.")
    if prepared is not None and seal["capture_sha256"] != prepared.fingerprint:
        raise ValidationPersistenceConflict("The validation UUID belongs to a different complete capture.")
    try:
        return _graph(session, run, seal, disposition=disposition, prepared=prepared,
                      receipt=receipt, candidates=candidates)[0]
    except (ArithmeticError, KeyError, TypeError, ValueError) as error:
        if isinstance(error, ValidationPersistenceError):
            raise
        raise ValidationPersistenceError("Stored financial graph evidence is malformed.") from None


def write_financial_graph(session: Session, capture: ValidationCapture) -> FinancialGraph:
    """Write and verify a complete graph within a caller-owned transaction."""
    request, intents = _intent_request(capture)
    repository = ValidationRepository(session)
    prepared = repository._prepare_for_write(request, capture.result)
    candidates = _candidates(prepared, intents)
    receipt = repository._stage(prepared, integrated=True)
    if receipt.disposition == "reused":
        return _sealed_graph(session, _run(session, receipt.id), disposition="reused",
                             prepared=prepared, receipt=receipt, candidates=candidates)
    mappings = _materialize(session, capture, receipt.id, candidates)
    session.add_all([ValidationResultRecord(**item.as_values()) for item in receipt.participants])
    session.flush()
    seal = {"capture_sha256": prepared.fingerprint, "mappings": mappings}
    run = _run(session, receipt.id)
    _require(run is not None, "The claimed validation run could not be read.")
    _, digest = _graph(session, run, seal, disposition="created", prepared=prepared,
                       receipt=receipt, candidates=candidates)
    stored = session.get(ValidationRun, receipt.id)
    stored.effective_evidence = {**stored.effective_evidence, _GRAPH_SEAL: {**seal, "graph_sha256": digest}}
    session.flush()
    return _sealed_graph(session, _run(session, receipt.id), disposition="created",
                         prepared=prepared, receipt=receipt, candidates=candidates)


def persist_financial_graph(capture: ValidationCapture, *, session_factory: sessionmaker[Session]) -> FinancialGraph:
    result = None
    try:
        with transaction(session_factory) as session:
            result = write_financial_graph(session, capture)
    except (DatabaseConnectionError, DatabaseSessionError):
        if result is not None:
            raise FinancialCommitUncertain(result.identity) from None
        raise ValidationPersistenceError("The financial graph transaction failed before finalization.") from None
    return result


def retrieve_financial_graph(key: int | UUID, *, session_factory: sessionmaker[Session]) -> FinancialGraph | None:
    with open_session(session_factory) as session:
        run = _run(session, key)
        return _sealed_graph(session, run) if run is not None else None


def reconcile_financial_graph(identity: FinancialGraphIdentity, *,
                              session_factory: sessionmaker[Session]) -> FinancialGraph | None:
    result = retrieve_financial_graph(identity.persistence_key, session_factory=session_factory)
    if result is not None and result.identity != identity:
        raise ValidationPersistenceConflict("The stored financial graph differs from the expected capture.")
    return result


def retrieve_extraction(key: int | UUID, *, session_factory: sessionmaker[Session]) -> FinancialExtractionRun | None:
    column = FinancialExtractionRun.persistence_key if isinstance(key, UUID) else FinancialExtractionRun.id
    with open_session(session_factory) as session:
        rows = _load_rows(session, FinancialExtractionRun, select(FinancialExtractionRun.__table__).where(column == key))
        return rows[0] if rows else None
