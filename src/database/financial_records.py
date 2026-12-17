"""Inspect source-bound draft projections and existing financial interpretation versions."""

from collections.abc import Mapping
from copy import deepcopy
from dataclasses import dataclass
from datetime import date
from decimal import Decimal, InvalidOperation
from types import MappingProxyType

from sqlalchemy import select
from sqlalchemy.orm import Session

from src.database.financial_persistence import FinancialSnapshotError, _require, _source_slots, _stored_cell_payload
from src.database.ingestion_runs import PersistedIngestionEvidence, _fingerprint, _stored_identity, _values, _verified_graph
from src.database.models import FinancialExtractionRun, FinancialRecord, IngestionRun
from src.financial.record_extractor import CellIdentity


@dataclass(frozen=True, slots=True)
class InitialDraftProjection:
    """Reported fields and draft evidence for a source cell awaiting a validation producer."""

    identity: CellIdentity
    cell_id: int
    ingestion_run_id: int
    extraction_run_id: int
    original_account_label: str | None
    account_code: str | None
    mapping_status: str
    scope: str
    reported_entity: str | None
    period_kind: str | None
    period_start: date | None
    period_end: date | None
    column_context: str | None
    instant_role: str | None
    draft_period_status: str
    metric_kind: str | None
    reported_amount: Decimal | None
    reported_scale: int | None
    currency_code: str | None
    reported_unit: str | None
    review_status: str
    review_reasons: tuple[str, ...]
    draft_evidence: dict


def _reported_amount(value: str | None, scale: int | None) -> Decimal | None:
    _require(scale is None or (type(scale) is int and scale >= 0), "Draft reported precision is invalid.")
    if value is None:
        return None
    _require(isinstance(value, str), "Draft reported amounts require exact Decimal strings.")
    amount = Decimal(value)
    _require(amount.is_finite(), "Draft reported amount must be finite.")
    return amount


def _date(token: str | None) -> date | None:
    return date.fromisoformat(token) if token is not None else None


def _draft_identity(observation: dict) -> CellIdentity:
    source = observation["source"]
    return CellIdentity(source["document_id"], source["statement_set_key"], source["statement_id"],
                        observation["statement_type"], source["block_id"], source["row_id"],
                        source["cell"]["column_id"], source["page_number"])


def _project_drafts(
    extraction: FinancialExtractionRun, graph: PersistedIngestionEvidence,
) -> Mapping[CellIdentity, InitialDraftProjection]:
    """Resolve the original persisted snapshot by exact draft identity and raw evidence."""
    parent = _stored_identity(graph.run)
    manifest = extraction.request_manifest
    _require(extraction.ingestion_run_id == graph.run.id and extraction.fingerprint_version == 1
             and extraction.payload_schema_version == 1
             and manifest.get("layer") == "financial_extraction" and manifest.get("mode") == "execute"
             and manifest.get("version") == 1
             and manifest.get("inputs", {}).get("ingestion") == {
                 "persistence_key": str(parent.persistence_key), "request_sha256": parent.request_fingerprint.hex(),
                 "capture_sha256": parent.snapshot_fingerprint,
             } and extraction.request_fingerprint == bytes.fromhex(_fingerprint(manifest)),
             "The extraction request does not identify the exact sealed ingestion parent.")
    snapshot = extraction.financial_snapshot
    if snapshot is None:
        _require(extraction.status in {"no_statements", "partial", "ingestion_failed", "financial_extraction_failed"},
                 "The extraction outcome requires a draft snapshot.")
        return MappingProxyType({})
    _require(extraction.status in {"completed", "completed_with_warnings", "no_eligible_cells",
                                  "partial", "financial_extraction_failed"},
             "This extraction outcome cannot carry draft evidence.")

    slots = _source_slots(graph)
    statements = {row.id: row for row in graph.statements}
    drafts = {}
    seen = set()
    try:
        for category in ("records", "exclusions", "failures"):
            for entry in snapshot[category]:
                value = entry["value"]
                observation = value["observation"] if category == "records" else None
                identity = _draft_identity(observation) if observation is not None else CellIdentity(**value["identity"])
                stored = slots.get(identity)
                cell = observation["source"]["cell"] if observation is not None else value["cell"]
                _require(stored is not None and identity not in seen and type(entry["cell_id"]) is int
                         and entry["cell_id"] == stored.id and cell == _stored_cell_payload(identity, stored)
                         and (stored.eligible is True) == (category != "exclusions"),
                         "The snapshot contains a missing, ambiguous or inconsistent source cell.")
                seen.add(identity)
                if observation is None:
                    continue
                source = observation["source"]
                _require(source["ingestion_run_id"] == graph.run.id and source["column_role"] == "value"
                         and observation["reporting_company_id"] is None and observation["review_status"] == "needs_review",
                         "The draft has inconsistent ingestion lineage or review authority.")
                statement_ref = graph.source_ids.statements[identity.statement_set_key, identity.statement_id]
                statement = statements[statement_ref.statement_id]
                _require((observation["reporting_scope"], observation["reporting_entity"])
                         == (statement.reporting_scope, statement.reported_entity),
                         "Draft entity or scope differs from the original statement.")
                amount, period = observation["value"], observation["period"]
                _require(amount["currency_verified"] is False and amount["units_verified"] is False
                         and all(amount[key] is None for key in (
                             "normalized_amount", "normalized_unit", "unit_multiplier", "normalization_convention_version",
                         )), "Draft projection contains a validation-derived interpretation.")
                _require((amount["reported_amount"], amount["reported_scale"], period)
                         == (value["parsing"]["amount"], value["parsing"]["reported_scale"], value["period"]["period"]),
                         "Draft amount, precision or period conflicts with the original extraction evidence.")
                drafts[identity] = InitialDraftProjection(
                    identity, stored.id, graph.run.id, extraction.id, observation["original_account_label"],
                    observation["canonical_account_code"], observation["mapping_status"], observation["reporting_scope"],
                    observation["reporting_entity"], period["kind"], _date(period["start"]), _date(period["end"]),
                    period["column_context"], period["instant_role"], value["period"]["status"], amount["metric_kind"],
                    _reported_amount(amount["reported_amount"], amount["reported_scale"]), amount["reported_scale"],
                    amount["currency_code"], amount["reported_unit"], observation["review_status"],
                    tuple(observation["review_reasons"]), deepcopy(value),
                )
        summary = snapshot["summary"]
        _require(seen == slots.keys() and summary["source_slots"] == len(seen)
                 and summary["assembled"] == len(drafts) and summary["excluded"] == len(snapshot["exclusions"])
                 and summary["assembly_failures"] == len(snapshot["failures"])
                 and summary["eligible_slots"] == len(drafts) + len(snapshot["failures"]) and summary["approved"] == 0,
                 "The stored snapshot does not account for all source values.")
    except FinancialSnapshotError:
        raise
    except (KeyError, TypeError, ValueError, InvalidOperation):
        raise FinancialSnapshotError("The stored extraction snapshot has invalid draft evidence.") from None
    return MappingProxyType(drafts)


def _detached(row: FinancialRecord | None) -> FinancialRecord | None:
    return FinancialRecord(**deepcopy(_values(row))) if row is not None else None


class FinancialRecordRepository:
    """Project draft evidence and read existing versions in a caller-owned session."""

    def __init__(self, session: Session) -> None:
        self._session = session

    def project_initial(self, extraction_run_id: int) -> Mapping[CellIdentity, InitialDraftProjection]:
        extraction = self._session.get(FinancialExtractionRun, extraction_run_id)
        _require(extraction is not None and extraction.ingestion_run_id is not None,
                 "The selected extraction has no persisted ingestion parent.")
        run = self._session.get(IngestionRun, extraction.ingestion_run_id)
        _require(run is not None, "The parent ingestion run was not found.")
        return _project_drafts(extraction, _verified_graph(self._session, run))

    def get_by_id(self, record_id: int) -> FinancialRecord | None:
        return _detached(self._session.get(FinancialRecord, record_id))

    def list_for_extraction(self, extraction_run_id: int) -> tuple[FinancialRecord, ...]:
        statement = (select(FinancialRecord).where(FinancialRecord.extraction_run_id == extraction_run_id)
                     .order_by(FinancialRecord.cell_id, FinancialRecord.version_no))
        return tuple(_detached(row) for row in self._session.scalars(statement))

    def history_for_cell(self, cell_id: int) -> tuple[FinancialRecord, ...]:
        statement = (select(FinancialRecord).where(FinancialRecord.cell_id == cell_id)
                     .order_by(FinancialRecord.version_no))
        result = []
        predecessor = None
        for version, row in enumerate(self._session.scalars(statement), start=1):
            _require(row.cell_id == cell_id and row.version_no == version and row.supersedes_id == predecessor,
                     "Stored financial record history has an invalid predecessor or version.")
            predecessor = row.id
            result.append(_detached(row))
        return tuple(result)

    def current_for_cell(self, cell_id: int) -> FinancialRecord | None:
        statement = (select(FinancialRecord).where(FinancialRecord.cell_id == cell_id)
                     .order_by(FinancialRecord.version_no.desc()).limit(1))
        return _detached(self._session.scalars(statement).one_or_none())

    def resolve_draft_version(
        self, extraction_run_id: int, identity: CellIdentity, *, version_no: int,
    ) -> FinancialRecord | None:
        """Resolve an exact extracted draft and version to an existing materialized record."""
        _require(type(version_no) is int and version_no >= 1, "A positive financial record version is required.")
        projection = self.project_initial(extraction_run_id).get(identity)
        if projection is None:
            return None
        statement = select(FinancialRecord).where(
            FinancialRecord.cell_id == projection.cell_id, FinancialRecord.version_no == version_no,
            FinancialRecord.extraction_run_id == extraction_run_id,
        )
        return _detached(self._session.scalars(statement).one_or_none())
