"""Write the run and source hierarchy inside a caller-owned ingestion transaction."""

from collections.abc import Mapping
from dataclasses import dataclass
from datetime import date, datetime
from hashlib import sha256
import json
import math
from pathlib import Path
import re
from types import MappingProxyType
from urllib.parse import urlsplit
from uuid import UUID

from sqlalchemy import and_, select
from sqlalchemy.orm import Session

from src.database.document_registration import DocumentRepository
from src.database.models import (
    IngestionRun, RunPage, Statement, StatementDetection, StatementSet, TableBlock, TableCell, TableColumn, TableRow,
)
from src.financial.record_extractor import CellIdentity
from src.ingestion.managed import ManagedIngestionError, ManagedIngestionResult
from src.ingestion.pipeline import IngestionResult
from src.ingestion.table_extractor import Box, FinancialCell, SourceText
from src.storage.identity import ContentIdentity, DocumentIdentityError, storage_key

_SCOPES = {"standalone", "consolidated", "unknown"}
_KINDS = {"balance_sheet", "profit_and_loss", "cash_flow", "changes_in_equity"}
_MANAGED_STATUSES = {"completed", "completed_with_warnings", "partial", "no_statements"}


class IngestionMappingError(ValueError):
    """Ingestion evidence or request inputs cannot be mapped safely."""


@dataclass(frozen=True, slots=True)
class IngestionRequest:
    persistence_key: UUID
    source_locator: str
    pipeline_version: str
    extractor_version: str
    payload_schema_version: int
    configuration: dict
    started_at: datetime
    finished_at: datetime
    submitted_identity: ContentIdentity | None


@dataclass(frozen=True, slots=True)
class IngestionRequestIdentity:
    persistence_key: UUID
    request_manifest: dict
    request_fingerprint: bytes
    fingerprint_version: int = 1


@dataclass(frozen=True, slots=True)
class RunPageRef:
    run_id: int
    page_number: int


@dataclass(frozen=True, slots=True)
class StatementRef:
    run_id: int
    set_id: int
    statement_id: int
    source_pages: tuple[int, ...]


@dataclass(frozen=True, slots=True)
class IngestionIdentityMap:
    run_id: int
    pages: Mapping[int, RunPageRef]
    statement_sets: Mapping[str, int]
    statements: Mapping[tuple[str, str], StatementRef]
    detections: Mapping[tuple[str, int], int]


BlockKey = tuple[str, str, str]


@dataclass(frozen=True, slots=True)
class IngestionTableIdentityMap:
    run_id: int
    blocks: Mapping[BlockKey, int]
    rows: Mapping[tuple[BlockKey, str], int]
    columns: Mapping[tuple[BlockKey, str], int]
    cells: Mapping[CellIdentity, int]


def _require(condition: bool, message: str) -> None:
    if not condition:
        raise IngestionMappingError(message)


def _text(value: str) -> bool:
    return isinstance(value, str) and bool(value.strip()) and not any(ord(char) < 32 for char in value)


def _locator(value: str) -> None:
    _require(_text(value) and "\\" not in value and "?" not in value and "#" not in value,
             "Use a sanitized submitted locator without private paths, queries or fragments.")
    try:
        parsed = urlsplit(value)
        url_ok = parsed.scheme in {"http", "https"} and bool(parsed.hostname) and parsed.username is None
    except ValueError:
        url_ok = False
        parsed = None
    relative = parsed is not None and not parsed.scheme and not parsed.netloc and not value.startswith("/")
    _require(url_ok or (relative and ".." not in value.split("/") and "@" not in value),
             "Use a sanitized submitted locator without private paths or credentials.")


def _options(value, *, fingerprint: bool):
    """Copy JSON configuration and encode finite binary64 values for fingerprint v1."""
    if value is None or type(value) in (bool, int, str):
        return value
    if type(value) is float and math.isfinite(value):
        return value.hex() if fingerprint else value
    if type(value) is list:
        return [_options(item, fingerprint=fingerprint) for item in value]
    if type(value) is dict and all(isinstance(key, str) for key in value):
        return {key: _options(item, fingerprint=fingerprint) for key, item in value.items()}
    raise IngestionMappingError("Configuration must be finite JSON with string object keys.")


def _request_configuration(configuration: dict) -> dict:
    """Keep the v1 encoding and distinguish numeric values from literal hex strings."""
    encoded = _options(configuration, fingerprint=True)

    def hex_types(value, path=()):
        if isinstance(value, dict):
            for key in sorted(value):
                yield from hex_types(value[key], (*path, key))
        elif isinstance(value, list):
            for index, item in enumerate(value):
                yield from hex_types(item, (*path, index))
        elif type(value) is float:
            yield {"path": list(path), "type": "float"}
        elif isinstance(value, str) and value.startswith(("0x", "-0x")):
            try:
                if float.fromhex(value).hex() == value:
                    yield {"path": list(path), "type": "string"}
            except (ValueError, OverflowError):
                pass

    fields = {"configuration": encoded}
    types = list(hex_types(configuration))
    if types:
        fields["configuration_hex_types"] = types
    return fields


def identify_ingestion_request(request: IngestionRequest) -> IngestionRequestIdentity:
    """Compute the ingestion v1 request digest from explicit invocation inputs."""
    _locator(request.source_locator)
    _require(isinstance(request.persistence_key, UUID), "A caller-generated persistence UUID is required.")
    _require(_text(request.pipeline_version) and _text(request.extractor_version), "Actual build identifiers are required.")
    _require(type(request.payload_schema_version) is int and request.payload_schema_version > 0,
             "A positive payload schema version is required.")
    _require(all(isinstance(t, datetime) and t.utcoffset() is not None
                 for t in (request.started_at, request.finished_at))
             and request.finished_at >= request.started_at, "Actual ordered timezone-aware timestamps are required.")
    _require(type(request.configuration) is dict, "Ingestion configuration must be a JSON object.")
    source = request.submitted_identity
    _require(source is None or isinstance(source, ContentIdentity), "The submitted identity must be validated content.")
    manifest = {
        "layer": "ingestion", "mode": "execute", "version": 1,
        "inputs": {
            "source_locator": request.source_locator,
            "content": {"sha256": source.sha256_hex, "byte_length": source.byte_length} if source else {"unavailable": True},
            **_request_configuration(request.configuration),
            "pipeline_version": request.pipeline_version, "extractor_version": request.extractor_version,
        },
    }
    try:
        canonical = json.dumps(manifest, sort_keys=True, ensure_ascii=False, separators=(",", ":"), allow_nan=False)
        digest = sha256(canonical.encode("utf-8")).digest()
    except (ValueError, UnicodeError):
        raise IngestionMappingError("Ingestion request cannot be encoded as canonical UTF-8 JSON.") from None
    return IngestionRequestIdentity(request.persistence_key, manifest, digest)


def _run(request: IngestionRequest, **evidence) -> IngestionRun:
    identity = identify_ingestion_request(request)
    return IngestionRun(
        persistence_key=identity.persistence_key, request_fingerprint=identity.request_fingerprint,
        fingerprint_version=identity.fingerprint_version, request_manifest=identity.request_manifest,
        source_locator=request.source_locator, pipeline_version=request.pipeline_version,
        extractor_version=request.extractor_version, payload_schema_version=request.payload_schema_version,
        started_at=request.started_at, finished_at=request.finished_at,
        configuration=_options(request.configuration, fingerprint=False), **evidence,
    )


def _process_evidence(result: IngestionResult) -> dict:
    metrics = result.metrics
    return {
        "stages": [{"stage": stage.stage, "status": stage.status, "elapsed_seconds": stage.elapsed_seconds,
                    "reason": stage.reason} for stage in result.stages],
        "errors": [{"stage": error.stage, "code": error.code,
                    "message": (f"The {error.stage.replace('_', ' ')} stage failed for the managed PDF."
                                if error.exception_type is not None else error.message),
                    "exception_type": error.exception_type, "page_number": error.page_number,
                    "block_id": error.block_id} for error in result.errors],
        "metrics": {
            "total_seconds": metrics.total_seconds, "pages_loaded": metrics.pages_loaded,
            "pages_needing_ocr": metrics.pages_needing_ocr,
            "statement_page_detections": metrics.statement_page_detections,
            "detected_statement_pages": metrics.detected_statement_pages,
            "primary_statement_pages": metrics.primary_statement_pages,
            "statement_sets_detected": metrics.statement_sets_detected,
            "financial_statements_extracted": metrics.financial_statements_extracted,
            "primary_pages_with_extracted_blocks": metrics.primary_pages_with_extracted_blocks,
            "table_blocks_extracted": metrics.table_blocks_extracted,
            "failed_table_blocks": metrics.failed_table_blocks,
            "value_cell_status_counts": dict(metrics.value_cell_status_counts),
            "eligible_values": metrics.eligible_values, "ineligible_values": metrics.ineligible_values,
            "warning_counts": dict(metrics.warning_counts), "warning_count": metrics.warning_count,
            "error_count": metrics.error_count,
        },
    }


def _period(token: str | None) -> dict:
    projected = None
    if token is not None:
        try:
            parsed = date.fromisoformat(token)
        except ValueError:
            pass
        else:
            if parsed.isoformat() == token:
                projected = parsed
    return {"period_end": projected, "period_end_raw": token}


@dataclass
class _SourceRows:
    pages: list[RunPage]
    sets: dict[str, StatementSet]
    statements: dict[tuple[str, str], Statement]
    detections: dict[tuple[str, int], tuple[StatementDetection, tuple[str, str] | None]]


def _source_rows(result: IngestionResult, page_rows: list[RunPage]) -> _SourceRows:
    pages = {row.page_number for row in page_rows}
    sets = {}
    hits = {}
    for ordinal, source in enumerate(result.statement_sets, start=1):
        key = source.statement_set_key
        _require(key == f"set-{ordinal:04d}" and key not in sets and source.scope in _SCOPES,
                 "Invalid, duplicate or out-of-order statement-set identity or scope.")
        _require(all(type(item.page_number) is int and item.page_number in pages and item.scope in _SCOPES
                     for item in source.evidence),
                 "Statement-set evidence refers to an invalid run page or scope.")
        sets[key] = StatementSet(
            set_ordinal=ordinal, source_set_key=key, reporting_company_id=None, reported_entity=source.reporting_entity,
            scope=source.scope, ambiguity=list(source.ambiguity), **_period(source.period_end),
            scope_evidence=[{
                "page_number": item.page_number, "text": item.text, "kind": item.kind, "strength": item.strength,
                "scope": item.scope, "reporting_entity": item.reporting_entity, "period_end": item.period_end,
            } for item in source.evidence],
        )
        for number, hit in enumerate(source.detections, start=1):
            signature = (key, hit.page_number, hit.statement_type, hit.scope)
            _require(hit.statement_set_key == key and type(hit.page_number) is int
                     and hit.page_number in pages and hit.scope in _SCOPES
                     and hit.statement_type in _KINDS | {"notes"} and signature not in hits,
                     "Detection has an invalid parent, page, type, scope or duplicate source identity.")
            hits[signature] = (number, hit)

    statements = {}
    owners = {}
    for ordinal, source in enumerate(result.financial_statements, start=1):
        key = source.statement_set_key
        identity = (key, source.statement_id)
        _require(key in sets and _text(source.statement_id) and identity not in statements
                 and source.document_id == result.document_id and source.reporting_scope in _SCOPES
                 and source.statement_type in _KINDS, "Invalid or duplicate statement identity, scope or parent.")
        _require(bool(source.source_pages) and all(type(page) is int for page in source.source_pages)
                 and tuple(sorted(set(source.source_pages))) == source.source_pages,
                 "Statement source pages must be strictly ordered and unique.")
        expected_edges = tuple(zip(source.source_pages, source.source_pages[1:]))
        _require(source.continuations == expected_edges and all(right == left + 1 for left, right in expected_edges),
                 "Statement continuation does not connect consecutive run pages.")
        for page in source.source_pages:
            signature = (key, page, source.statement_type, source.reporting_scope)
            _require(signature in hits and signature not in owners,
                     "Statement page has no matching detection or has ambiguous ownership.")
            owners[signature] = identity
        _require(all(block.source_page in source.source_pages for block in source.blocks),
                 "Statement block refers to a page outside its owning statement.")
        statements[identity] = Statement(
            statement_ordinal=ordinal, source_statement_key=source.statement_id, statement_type=source.statement_type,
            reporting_scope=source.reporting_scope, reported_entity=source.reporting_entity, **_period(source.period_end),
            source_pages=list(source.source_pages), continuations=[list(edge) for edge in source.continuations],
            warnings=list(source.warnings),
        )
    detections = {
        (signature[0], ordinal): (StatementDetection(
            detection_ordinal=ordinal, page_number=hit.page_number, statement_type=hit.statement_type, scope=hit.scope,
            heading=hit.heading, body_evidence=hit.body_evidence, scope_evidence=list(hit.scope_evidence),
            ambiguity=list(hit.ambiguity),
        ), owners.get(signature))
        for signature, (ordinal, hit) in hits.items()
    }
    return _SourceRows(page_rows, sets, statements, detections)


def _rectangle(box: Box) -> list[float]:
    _require(len(box) == 4 and all(type(value) in (float, int) and math.isfinite(value) for value in box)
             and box[0] <= box[2] and box[1] <= box[3], "Source geometry must be a finite ordered rectangle.")
    return list(box)


def _source_text(source: SourceText) -> dict:
    return {"raw_text": source.raw_text, "bbox": _rectangle(source.bbox)}


def _cell(source: FinancialCell, role: str) -> TableCell:
    status = source.status
    eligibility = source.eligibility
    _require(status in {"reported", "zero", "dash", "empty", "ambiguous", "failed"},
             "Cell classification is unsupported.")
    _require(status not in {"reported", "zero", "dash"} or (source.raw_text is not None and source.bbox is not None),
             "Reported, zero and dash cells require source text and geometry.")
    _require(status != "empty" or source.raw_text in (None, ""), "An empty cell has a nonempty source token.")
    if eligibility is not None:
        _require(role == "value" and type(eligibility.eligible) is bool
                 and (not eligibility.eligible or (
                     status in {"reported", "zero"} and not eligibility.exclusion_reasons
                 )), "Cell eligibility disagrees with the source role or classification.")
    return TableCell(
        raw_text=source.raw_text, bbox=_rectangle(source.bbox) if source.bbox is not None else None,
        status=status, eligible=eligibility.eligible if eligibility is not None else None,
        exclusion_reasons=list(eligibility.exclusion_reasons) if eligibility is not None else [],
        review_indicators=list(eligibility.review_indicators) if eligibility is not None else [],
    )


@dataclass
class _BlockRows:
    block: TableBlock
    rows: dict[str, TableRow]
    columns: dict[str, TableColumn]
    cells: dict[CellIdentity, TableCell]


def _table_rows(result: IngestionResult, identities: IngestionIdentityMap) -> dict[BlockKey, _BlockRows]:
    tables = {}
    seen_statements = set()
    for source in result.financial_statements:
        set_key = source.statement_set_key
        statement_key = (set_key, source.statement_id)
        statement = identities.statements.get(statement_key)
        _require(statement is not None and statement_key not in seen_statements
                 and source.document_id == result.document_id and statement.run_id == identities.run_id
                 and statement.set_id == identities.statement_sets.get(set_key)
                 and statement.source_pages == source.source_pages,
                 "Table evidence has a missing, duplicate or inconsistent statement parent.")
        seen_statements.add(statement_key)
        for ordinal, block in enumerate(source.blocks, start=1):
            key = (*statement_key, block.block_id)
            _require(_text(block.block_id) and key not in tables, "Table block source key is invalid or duplicated.")
            _require(type(block.source_page) is int and block.source_page in statement.source_pages
                     and identities.pages.get(block.source_page) == RunPageRef(identities.run_id, block.source_page),
                     "Table block must belong to a source page of its statement and run.")
            _require(block.method in {"coordinates", "ruled", "failed"} and block.rotation_applied in (0, 90, 180, 270),
                     "Unsupported table extraction method or rotation.")
            table = TableBlock(
                run_id=identities.run_id, statement_id=statement.statement_id, page_number=block.source_page,
                block_ordinal=ordinal, source_block_key=block.block_id, method=block.method,
                rotation_applied=block.rotation_applied,
                bbox=_rectangle(block.bbox) if block.bbox is not None else None,
                header_fragments=[_source_text(item) for item in block.header_fragments],
                currency_unit_evidence=[_source_text(item) for item in block.currency_unit_evidence],
                raw_words=[_source_text(item) for item in block.raw_words],
                excluded_lines=[{"source": _source_text(item.source), "reason": item.reason}
                                for item in block.excluded_lines],
                warnings=list(block.warnings),
            )
            columns = {}
            for column_ordinal, column in enumerate(block.columns, start=1):
                _require(_text(column.column_id) and column.column_id not in columns
                         and column.role in {"label", "note", "value"}, "Invalid or duplicate table column.")
                header = column.period_header
                columns[column.column_id] = TableColumn(
                    column_ordinal=column_ordinal, source_column_key=column.column_id, role=column.role,
                    period_header_text=header.raw_text if header is not None else None,
                    period_header_bbox=_rectangle(header.bbox) if header is not None else None,
                )
            rows, cells = {}, {}
            for row_ordinal, row in enumerate(block.rows, start=1):
                _require(_text(row.row_id) and row.row_id not in rows, "Invalid or duplicate table row.")
                _require(row.kind in {"account", "category", "fragment", "unresolved"}
                         and (row.indentation is None or math.isfinite(row.indentation)),
                         "Invalid table row classification or indentation.")
                rows[row.row_id] = TableRow(
                    row_ordinal=row_ordinal, source_row_key=row.row_id, kind=row.kind, raw_text=row.raw_text,
                    bbox=_rectangle(row.bbox), label_fragments=[_source_text(item) for item in row.label_fragments],
                    indentation=row.indentation, note_reference=row.note_reference, warnings=list(row.warnings),
                )
                previous_column = 0
                for cell in row.cells:
                    column = columns.get(cell.column_id)
                    _require(column is not None and column.column_ordinal > previous_column,
                             "Source cell columns must be unique, ordered and local to their block.")
                    previous_column = column.column_ordinal
                    identity = CellIdentity(source.document_id, set_key, source.statement_id, source.statement_type,
                                            block.block_id, row.row_id, cell.column_id, block.source_page)
                    cells[identity] = _cell(cell, column.role)
            tables[key] = _BlockRows(table, rows, columns, cells)
    _require(seen_statements == identities.statements.keys(),
             "The table source does not cover the statement identities for this run.")
    return tables


class IngestionEvidenceRepository:
    """Insert ingestion evidence. The caller owns the complete graph and transaction."""

    def __init__(self, session: Session) -> None:
        self._session = session

    def _require_transaction(self) -> None:
        _require(self._session.in_transaction(), "Ingestion writes require an explicit caller-owned transaction.")
        connection = self._session.connection()
        _require(connection.dialect.name == "postgresql" and not connection.connection.driver_connection.autocommit,
                 "Ingestion writes require PostgreSQL with autocommit disabled.")

    def insert_managed(self, managed: ManagedIngestionResult, request: IngestionRequest) -> IngestionIdentityMap:
        self._require_transaction()
        run, rows = self.prepare_managed(managed, request)
        return self._insert(run, rows)

    def prepare_managed(self, managed: ManagedIngestionResult, request: IngestionRequest) -> tuple[IngestionRun, _SourceRows]:
        """Validate the registered source and build rows for a caller-owned write."""
        registered = managed.registered_document
        result = managed.ingestion
        pdf = result.document
        source = registered.managed
        _require(pdf is not None and result.status in _MANAGED_STATUSES
                 and request.submitted_identity == source.identity and pdf.file_id == source.identity.sha256_hex
                 and source.backend == "local" and source.key == storage_key(source.identity.sha256_hex)
                 and pdf.source_path == result.source_path == Path(source.key),
                 "Managed evidence does not match the requested verified document identity.")
        _require(managed.submitted_locator is None or managed.submitted_locator == request.source_locator,
                 "The request locator disagrees with the managed ingestion provenance.")
        _require(pdf.pages and len(pdf.pages) == result.page_count
                 and all(type(page.page_number) is int and page.page_number == number
                         for number, page in enumerate(pdf.pages, start=1)),
                 "The loaded pages must cover the run exactly once in one-based order.")
        try:
            current = DocumentRepository(self._session).get_by_id(registered.id)
        except (DocumentIdentityError, ValueError):
            raise IngestionMappingError("The registered document metadata is invalid.") from None
        _require(current == registered, "Registered document is absent or differs from the managed evidence.")

        rows = _source_rows(result, [RunPage(page_number=page.page_number, page_text=page.text,
                                             needs_ocr=page.needs_ocr) for page in pdf.pages])
        run = _run(request, document_id=registered.id, status=result.status, page_count=len(pdf.pages),
                   pdf_metadata=dict(pdf.metadata), **_process_evidence(result))
        return run, rows

    def insert_failed(self, failure: ManagedIngestionError, request: IngestionRequest) -> IngestionIdentityMap:
        """Record a managed-source failure with no accepted document or child evidence."""
        self._require_transaction()
        run, rows = self.prepare_failed(failure, request)
        return self._insert(run, rows)

    def prepare_failed(self, failure: ManagedIngestionError, request: IngestionRequest) -> tuple[IngestionRun, _SourceRows]:
        _require(isinstance(failure, ManagedIngestionError), "A typed managed source failure is required.")
        _require(isinstance(failure.code, str) and re.fullmatch(r"[a-z][a-z0-9_]{0,63}", failure.code) is not None,
                 "A safe managed-source failure code is required.")
        run = _run(
            request, document_id=None, status="failed", page_count=None, pdf_metadata=None, metrics={},
            stages=[{"stage": name, "status": status, "elapsed_seconds": None, "reason": reason}
                    for name, status, reason in (
                        ("pdf_loading", "failed", "managed_source_failed"),
                        ("statement_detection", "skipped", "upstream_stage_failed"),
                        ("table_extraction", "skipped", "upstream_stage_failed"),
                    )],
            errors=[{"stage": "pdf_loading", "code": failure.code, "message": "Managed source ingestion failed.",
                     "exception_type": type(failure).__name__, "page_number": None, "block_id": None}],
        )
        return run, _SourceRows([], {}, {}, {})

    def insert_tables(
        self, managed: ManagedIngestionResult, identities: IngestionIdentityMap,
    ) -> IngestionTableIdentityMap:
        """Insert blocks and original cell slots for this run within the caller's transaction."""
        self._require_transaction()
        result = managed.ingestion
        run = self._session.get(IngestionRun, identities.run_id)
        _require(run is not None and run.document_id == managed.registered_document.id
                 and result.document_id == managed.registered_document.managed.identity.sha256_hex
                 and result.status in _MANAGED_STATUSES and run.status == result.status
                 and run.page_count == result.page_count, "Table evidence does not belong to the supplied ingestion run.")

        pages = self._session.scalars(select(RunPage.page_number).where(RunPage.run_id == run.id))
        _require({number: RunPageRef(run.id, number) for number in pages} == identities.pages,
                 "Table page identities differ from persisted pages in the run.")
        persisted_sets = self._session.execute(
            select(StatementSet.source_set_key, StatementSet.id).where(StatementSet.run_id == run.id)
        )
        _require({key: id_ for key, id_ in persisted_sets} == identities.statement_sets,
                 "Table set identities differ from persisted run sets.")
        persisted = self._session.execute(
            select(StatementSet.source_set_key, Statement.source_statement_key, Statement.id, Statement.set_id,
                   Statement.source_pages, Statement.statement_type, Statement.reporting_scope)
            .join(StatementSet, and_(StatementSet.run_id == Statement.run_id, StatementSet.id == Statement.set_id))
            .where(Statement.run_id == run.id)
        ).all()
        statements = {(set_key, key): StatementRef(run.id, set_id, id_, tuple(pages))
                      for set_key, key, id_, set_id, pages, _, _ in persisted}
        _require(statements == identities.statements, "Table statement identities differ from persisted run statements.")
        _require({(set_key, key): (kind, scope) for set_key, key, _, _, _, kind, scope in persisted} == {
            (source.statement_set_key, source.statement_id): (source.statement_type, source.reporting_scope)
            for source in result.financial_statements
        }, "Table statement type or scope differs from persisted evidence.")
        tables = _table_rows(result, identities)
        if tables:
            self._session.add_all([entry.block for entry in tables.values()])
            self._session.flush()
        dependents = []
        for entry in tables.values():
            for row in (*entry.rows.values(), *entry.columns.values()):
                row.block_id = entry.block.id
                dependents.append(row)
        if dependents:
            self._session.add_all(dependents)
            self._session.flush()
        cells = []
        for entry in tables.values():
            for identity, cell in entry.cells.items():
                cell.block_id = entry.block.id
                cell.row_id = entry.rows[identity.row_id].id
                cell.column_id = entry.columns[identity.column_id].id
                cells.append(cell)
        if cells:
            self._session.add_all(cells)
            self._session.flush()
        return IngestionTableIdentityMap(
            run.id,
            MappingProxyType({key: entry.block.id for key, entry in tables.items()}),
            MappingProxyType({(key, row_id): row.id for key, entry in tables.items() for row_id, row in entry.rows.items()}),
            MappingProxyType({(key, column_id): column.id for key, entry in tables.items()
                              for column_id, column in entry.columns.items()}),
            MappingProxyType({identity: cell.id for entry in tables.values() for identity, cell in entry.cells.items()}),
        )

    def _insert(self, run: IngestionRun, rows: _SourceRows, *, claimed_id: int | None = None) -> IngestionIdentityMap:
        if claimed_id is None:
            self._session.add(run)
            self._session.flush()
        else:
            run.id = claimed_id
        for row in (*rows.pages, *rows.sets.values()):
            row.run_id = run.id
            self._session.add(row)
        if rows.pages or rows.sets:
            self._session.flush()
        for (key, _), row in rows.statements.items():
            row.run_id, row.set_id = run.id, rows.sets[key].id
            self._session.add(row)
        if rows.statements:
            self._session.flush()
        for (key, _), (row, owner) in rows.detections.items():
            row.run_id, row.set_id = run.id, rows.sets[key].id
            row.statement_id = rows.statements[owner].id if owner is not None else None
            self._session.add(row)
        if rows.detections:
            self._session.flush()
        return IngestionIdentityMap(
            run.id, MappingProxyType({row.page_number: RunPageRef(run.id, row.page_number) for row in rows.pages}),
            MappingProxyType({key: row.id for key, row in rows.sets.items()}),
            MappingProxyType({key: StatementRef(run.id, row.set_id, row.id, tuple(row.source_pages))
                              for key, row in rows.statements.items()}),
            MappingProxyType({key: row.id for key, (row, _) in rows.detections.items()}),
        )
