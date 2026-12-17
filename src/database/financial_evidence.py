"""Exact financial citations and bounded validation evidence reads."""

from collections import defaultdict
from copy import deepcopy
from dataclasses import dataclass
from decimal import Decimal, InvalidOperation
from typing import Literal, get_args
from uuid import UUID

from sqlalchemy import and_, or_, select, tuple_
from sqlalchemy.orm import Session, aliased, sessionmaker

from src.database.connection import open_session
from src.database.document_registration import _persisted
from src.database.financial_graph import _matches, _projection
from src.database.financial_queries import _id
from src.database.financial_records import _detached, _draft_identity
from src.database.ingestion_runs import _values
from src.database.models import (
    Document, FinancialExtractionRun, FinancialRecord, IngestionRun, RunPage, Statement, StatementSet,
    TableBlock, TableCell, TableColumn, TableRow, ValidationResult, ValidationResultRecord, ValidationRun,
    ValidationRunInput,
)
from src.financial.record_extractor import CellIdentity
from src.financial.validation.models import Outcome

FindingFamily = Literal[
    "observation", "entity", "comparative_group", "comparative_pair", "comparative_withheld",
    "comparative_repeated_reference", "reclassification", "reconciliation",
]
Rectangle = tuple[float, float, float, float]
_COORDINATES = "unrotated PDF MediaBox points"
_MAX_PAGE = 100


class EvidenceLineageError(ValueError):
    """Persisted evidence does not match its exact source or producing identity."""


@dataclass(frozen=True, slots=True)
class FinancialCitation:
    """Path-free citation to the registered original and exact persisted source."""

    document_id: int
    sha256: str
    byte_length: int
    ingestion_run_id: int
    extraction_run_id: int
    financial_record_id: int
    version_no: int
    statement_set_id: int
    statement_id: int
    block_id: int
    row_id: int
    column_id: int
    cell_id: int
    pdf_page_number: int
    cell_bbox: Rectangle | None
    rotation_applied: int
    printed_page_number: str | None = None
    coordinate_frame: str = _COORDINATES


@dataclass(frozen=True, slots=True)
class FinancialSourceEvidence:
    record: FinancialRecord
    citation: FinancialCitation
    cell_identity: CellIdentity
    extraction_key: UUID
    ingestion_key: UUID
    document_title: str | None
    statement_scope: str
    statement_entity: str | None
    block_bbox: Rectangle | None
    block_method: str
    extraction_warnings: tuple[str, ...]
    row: TableRow
    column: TableColumn
    cell: TableCell
    page_needs_ocr: bool
    page_text: str | None


@dataclass(frozen=True, slots=True)
class ValidationProducerEvidence:
    financial_record_id: int
    version_no: int
    validation_key: UUID
    build_id: str | None
    policy_manifest: dict
    input: ValidationRunInput
    observation: ValidationResult
    source_cell: CellIdentity


def _source_statement(include_page_text):
    record = FinancialRecord
    return (
        select(record, FinancialExtractionRun.id.label("extraction_id"),
               FinancialExtractionRun.persistence_key.label("extraction_key"),
               IngestionRun.id.label("ingestion_id"), IngestionRun.persistence_key.label("ingestion_key"),
               IngestionRun.request_manifest["inputs"]["content"].label("content"),
               IngestionRun.pdf_metadata["title"].astext.label("title"), Document, TableCell, TableRow,
               TableColumn, TableBlock.id.label("block_id"), TableBlock.source_block_key.label("block_key"),
               TableBlock.bbox.label("block_bbox"), TableBlock.rotation_applied, TableBlock.method,
               TableBlock.warnings.label("block_warnings"), Statement, StatementSet,
               RunPage.page_number.label("pdf_page"), RunPage.needs_ocr,
               *([RunPage.page_text] if include_page_text else []))
        .select_from(record)
        .outerjoin(FinancialExtractionRun, FinancialExtractionRun.id == record.extraction_run_id)
        .outerjoin(IngestionRun, IngestionRun.id == FinancialExtractionRun.ingestion_run_id)
        .outerjoin(Document, Document.id == IngestionRun.document_id)
        .outerjoin(TableCell, TableCell.id == record.cell_id)
        .outerjoin(TableRow, and_(TableRow.id == TableCell.row_id, TableRow.block_id == TableCell.block_id))
        .outerjoin(TableColumn, and_(TableColumn.id == TableCell.column_id, TableColumn.block_id == TableCell.block_id))
        .outerjoin(TableBlock, and_(TableBlock.id == TableCell.block_id, TableBlock.run_id == IngestionRun.id))
        .outerjoin(Statement, and_(Statement.id == TableBlock.statement_id, Statement.run_id == TableBlock.run_id))
        .outerjoin(StatementSet, and_(StatementSet.id == Statement.set_id, StatementSet.run_id == Statement.run_id))
        .outerjoin(RunPage, and_(RunPage.run_id == TableBlock.run_id, RunPage.page_number == TableBlock.page_number))
    )


def _source_from_row(row):
    try:
        record, document, cell, table_row, column, statement, statement_set = (
            row[model] for model in (FinancialRecord, Document, TableCell, TableRow, TableColumn, Statement, StatementSet)
        )
        if any(item is None for item in (document, cell, table_row, column, statement, statement_set,
                                        row["block_id"], row["pdf_page"], row["extraction_id"], row["ingestion_id"])):
            raise ValueError("missing mandatory source")
        original = _persisted(document).managed.identity
        identity = CellIdentity(original.sha256_hex, statement_set.source_set_key, statement.source_statement_key,
                                statement.statement_type, row["block_key"], table_row.source_row_key,
                                column.source_column_key, row["pdf_page"])
        source = record.interpretation["source"]
        source_cell = source["cell"]
        if (
            row["content"] != {"sha256": original.sha256_hex, "byte_length": original.byte_length}
            or identity != _draft_identity(record.interpretation)
            or source["ingestion_run_id"] != row["ingestion_id"]
            or cell.id != record.cell_id or column.role != "value" or cell.eligible is not True
            or row["pdf_page"] not in statement.source_pages
            or (source_cell["raw_text"], source_cell["bbox"], source_cell["status"])
            != (cell.raw_text, cell.bbox, cell.status)
        ):
            raise ValueError("inconsistent source")
        citation = FinancialCitation(
            document.id, original.sha256_hex, original.byte_length, row["ingestion_id"], row["extraction_id"],
            record.id, record.version_no, statement_set.id, statement.id, row["block_id"], table_row.id,
            column.id, cell.id, row["pdf_page"], tuple(cell.bbox) if cell.bbox is not None else None,
            row["rotation_applied"],
        )
        return FinancialSourceEvidence(
            _detached(record), citation, identity, row["extraction_key"], row["ingestion_key"], row["title"],
            statement.reporting_scope, statement.reported_entity,
            tuple(row["block_bbox"]) if row["block_bbox"] is not None else None,
            row["method"], tuple(statement.warnings) + tuple(row["block_warnings"]) + tuple(table_row.warnings),
            TableRow(**deepcopy(_values(table_row))), TableColumn(**deepcopy(_values(column))),
            TableCell(**deepcopy(_values(cell))), row["needs_ocr"], row.get("page_text"),
        )
    except (AttributeError, KeyError, TypeError, ValueError):
        raise EvidenceLineageError("The financial record has missing or inconsistent source lineage.") from None


def _source(session, record_id, include_page_text=False):
    row = session.execute(_source_statement(include_page_text).where(FinancialRecord.id == record_id)).mappings().one_or_none()
    return _source_from_row(row) if row is not None else None


def get_financial_source(
    record_id: int, *, session_factory: sessionmaker[Session], include_page_text: bool = False,
) -> FinancialSourceEvidence | None:
    _id(record_id, "record_id")
    if type(include_page_text) is not bool:
        raise ValueError("Page text selection requires a boolean.")
    with open_session(session_factory) as session:
        return _source(session, record_id, include_page_text)


def _producer_from_row(source, row):
    record = source.record
    try:
        observation, input_row, validation_key, build_id, policy = row
        if (
            (observation.validation_run_id, observation.result_no, observation.input_ordinal, observation.cell_id)
            != (record.validation_run_id, record.producing_result_no, record.validation_input_ordinal, record.cell_id)
            or (input_row.validation_run_id, input_row.input_ordinal, input_row.extraction_run_id)
            != (record.validation_run_id, record.validation_input_ordinal, record.extraction_run_id)
            or input_row.disposition != "accepted"
            or input_row.accepted_content_sha256 != bytes.fromhex(source.citation.sha256)
            or observation.family != "observation"
            or observation.outcome != observation.payload["review"]["outcome"]
            or not _matches(record, _projection(_values(observation)))
        ):
            raise ValueError("inconsistent producer")
    except (AttributeError, ArithmeticError, KeyError, TypeError, ValueError):
        raise EvidenceLineageError("The financial record has missing or inconsistent producer evidence.") from None
    return ValidationProducerEvidence(
        record.id, record.version_no, validation_key, build_id, deepcopy(policy),
        ValidationRunInput(**deepcopy(_values(input_row))), ValidationResult(**deepcopy(_values(observation))),
        source.cell_identity,
    )


def get_validation_producer(
    record_id: int, *, session_factory: sessionmaker[Session],
) -> ValidationProducerEvidence | None:
    _id(record_id, "record_id")
    result = ValidationResult
    input_row = ValidationRunInput
    with open_session(session_factory) as session:
        source = _source(session, record_id)
        if source is None:
            return None
        record = source.record
        statement = (
            select(result, input_row, ValidationRun.persistence_key, ValidationRun.build_id, ValidationRun.policy_manifest)
            .select_from(result)
            .join(ValidationRun, ValidationRun.id == result.validation_run_id)
            .join(input_row, and_(input_row.validation_run_id == result.validation_run_id,
                                  input_row.input_ordinal == result.input_ordinal))
            .where(result.validation_run_id == record.validation_run_id, result.result_no == record.producing_result_no)
        )
        row = session.execute(statement).one_or_none()
        return _producer_from_row(source, row)


@dataclass(frozen=True, slots=True)
class FindingFilters:
    validation_run_id: int | None = None
    result_no: int | None = None
    extraction_run_id: int | None = None
    document_id: int | None = None
    cell_id: int | None = None
    financial_record_id: int | None = None
    family: FindingFamily | None = None
    outcome: str | None = None
    rule_id: str | None = None
    check_outcome: Outcome | None = None
    blocker: str | None = None

    def __post_init__(self):
        for name in ("validation_run_id", "extraction_run_id", "document_id", "cell_id", "financial_record_id"):
            if (value := getattr(self, name)) is not None:
                _id(value, name)
        if self.result_no is not None:
            FindingCursor(self.validation_run_id, self.result_no)
        if self.family is not None and self.family not in get_args(FindingFamily):
            raise ValueError("Unsupported validation finding family.")
        if self.check_outcome is not None and self.check_outcome not in get_args(Outcome):
            raise ValueError("Unsupported observation check outcome.")
        for value in (self.outcome, self.rule_id, self.blocker):
            if value is not None and (not isinstance(value, str) or not value.strip() or "\x00" in value):
                raise ValueError("Finding filters require nonblank text.")


@dataclass(frozen=True, slots=True)
class FindingCursor:
    validation_run_id: int
    result_no: int

    def __post_init__(self):
        _id(self.validation_run_id, "validation_run_id")
        _id(self.result_no, "result_no")
        if self.result_no >= 2**31:
            raise ValueError("result_no exceeds the stored result ordinal range.")


@dataclass(frozen=True, slots=True)
class FindingParticipant:
    role: str
    ordinal: int
    input_ordinal: int
    extraction_run_id: int
    cell_id: int
    basis_result_no: int
    financial_record_id: int | None


@dataclass(frozen=True, slots=True)
class ValidationFinding:
    result: ValidationResult
    participants: tuple[FindingParticipant, ...]
    arithmetic: dict


@dataclass(frozen=True, slots=True)
class FindingPage:
    items: tuple[ValidationFinding, ...]
    next_cursor: FindingCursor | None


def _finding_statement(filters):
    result, link, input_row = ValidationResult, ValidationResultRecord, ValidationRunInput
    review = result.payload["review"]
    query = select(result)
    for column, value in ((result.validation_run_id, filters.validation_run_id), (result.result_no, filters.result_no),
                          (result.family, filters.family),
                          (result.outcome, filters.outcome)):
        if value is not None:
            query = query.where(column == value)
    check = {}
    if filters.rule_id is not None:
        check["policy"] = {"rule_id": filters.rule_id}
    if filters.check_outcome is not None:
        check["outcome"] = filters.check_outcome
    if check:
        nested = review["validation"]["checks"].contains([check])
        query = query.where(nested if filters.check_outcome is not None else or_(result.rule_id == filters.rule_id, nested))
    if filters.blocker is not None:
        query = query.where(review["blockers"].contains([filters.blocker]))
    if any(value is not None for value in (filters.extraction_run_id, filters.document_id, filters.cell_id,
                                           filters.financial_record_id)):
        associated = select(1).select_from(input_row)
        if filters.extraction_run_id is not None:
            associated = associated.where(input_row.extraction_run_id == filters.extraction_run_id)
        if filters.document_id is not None:
            associated = associated.join(FinancialExtractionRun,
                                         FinancialExtractionRun.id == input_row.extraction_run_id).join(
                IngestionRun, IngestionRun.id == FinancialExtractionRun.ingestion_run_id,
            ).where(IngestionRun.document_id == filters.document_id)
        associated = associated.where(input_row.validation_run_id == result.validation_run_id)
        anchor = associated.where(input_row.input_ordinal == result.input_ordinal)
        participant = associated.join(link, and_(link.validation_run_id == input_row.validation_run_id,
                                                 link.input_ordinal == input_row.input_ordinal)).where(
            link.result_no == result.result_no,
        )
        if filters.cell_id is not None:
            anchor = anchor.where(result.cell_id == filters.cell_id)
            participant = participant.where(link.cell_id == filters.cell_id)
        if filters.financial_record_id is not None:
            query = query.where(participant.where(link.financial_record_id == filters.financial_record_id).exists())
        else:
            query = query.where(or_(anchor.exists(), participant.exists()))
    return query


def _participant_statement(keys):
    link = ValidationResultRecord
    input_row = ValidationRunInput
    basis = aliased(ValidationResult)
    return (
        select(link, input_row.extraction_run_id, input_row.disposition, basis.family, basis.payload["target"],
               FinancialRecord.extraction_run_id, TableBlock.run_id, Document.content_sha256)
        .select_from(link)
        .outerjoin(input_row, and_(input_row.validation_run_id == link.validation_run_id,
                                  input_row.input_ordinal == link.input_ordinal))
        .outerjoin(basis, and_(basis.validation_run_id == link.validation_run_id, basis.result_no == link.basis_result_no,
                              basis.input_ordinal == link.input_ordinal, basis.cell_id == link.cell_id))
        .outerjoin(FinancialRecord, and_(FinancialRecord.id == link.financial_record_id,
                                        FinancialRecord.cell_id == link.cell_id))
        .outerjoin(FinancialExtractionRun, FinancialExtractionRun.id == input_row.extraction_run_id)
        .outerjoin(TableCell, TableCell.id == link.cell_id)
        .outerjoin(TableBlock, and_(TableBlock.id == TableCell.block_id,
                                   TableBlock.run_id == FinancialExtractionRun.ingestion_run_id))
        .outerjoin(IngestionRun, IngestionRun.id == TableBlock.run_id)
        .outerjoin(Document, and_(Document.id == IngestionRun.document_id,
                                  Document.content_sha256 == input_row.accepted_content_sha256))
        .where(tuple_(link.validation_run_id, link.result_no).in_(keys))
        .order_by(link.validation_run_id, link.result_no, link.role, link.ordinal)
    )


def _expected_targets(result):
    payload = result.payload
    if result.family == "observation":
        return {"evaluated": [payload["target"]]}
    if result.family == "entity":
        return {"affected": payload["affected_observations"]}
    if result.family == "comparative_group":
        return {"member": [item["target"] for item in payload["members"]]}
    if result.family == "comparative_pair":
        return {role: [payload[role]["target"]] for role in ("left", "right")}
    if result.family in {"comparative_withheld", "comparative_repeated_reference"}:
        return {"referenced": [payload["target"]]}
    if result.family == "reclassification":
        return {"referenced": payload["targets"]}
    if result.family == "reconciliation":
        operands = [item["target"] for item in payload["inputs"]]
        return {"participant": payload["participants"], "operand": operands, "reported": operands[-1:]}
    raise ValueError("unsupported finding family")


def _arithmetic(result):
    def exact(value):
        if value is None:
            return None
        if not isinstance(value, str):
            raise ValueError("arithmetic values require exact Decimal strings")
        amount = Decimal(value)
        if not amount.is_finite():
            raise ValueError("arithmetic values must be finite")
        return amount

    def amounts(payload, fields):
        return {key: exact(payload[key]) for key in fields if key in payload}

    payload = result.payload
    if result.family == "reconciliation":
        return {
            **amounts(payload, ("expected", "reported", "residual", "absolute_residual", "relative_residual", "tolerance")),
            "inputs": tuple(amounts(item, ("reported", "amount", "increment", "factor")) for item in payload["inputs"]),
        }
    if result.family == "comparative_pair":
        return {
            **amounts(payload, ("absolute_difference", "relative_difference")),
            **{role: amounts(payload[role], ("reported", "amount", "displayed_increment", "factor"))
               for role in ("left", "right")},
        }
    return {}


def _findings(results, links):
    by_finding = defaultdict(list)
    for link, extraction_id, disposition, family, target, record_extraction_id, ingestion_id, digest in links:
        if (extraction_id is None or disposition != "accepted" or family != "observation"
                or not isinstance(target, dict) or ingestion_id is None or digest is None
                or target.get("ingestion_run_id") != ingestion_id or target.get("document_id") != digest.hex()
                or link.role == "evaluated" and link.basis_result_no != link.result_no
                or link.financial_record_id is not None and record_extraction_id != extraction_id):
            raise EvidenceLineageError("A validation participant has inconsistent observation lineage.")
        participant = FindingParticipant(link.role, link.ordinal, link.input_ordinal, extraction_id, link.cell_id,
                                         link.basis_result_no, link.financial_record_id)
        by_finding[link.validation_run_id, link.result_no].append((participant, target))
    findings = []
    for result in results:
        linked = by_finding[result.validation_run_id, result.result_no]
        try:
            roles = _expected_targets(result)
            expected = [(role, ordinal, target) for role, targets in sorted(roles.items())
                        for ordinal, target in enumerate(targets, 1)]
            actual = [(participant.role, participant.ordinal, target) for participant, target in linked]
            if expected != actual:
                raise ValueError("inconsistent participant targets")
            arithmetic = _arithmetic(result)
        except (KeyError, TypeError, ValueError, InvalidOperation):
            raise EvidenceLineageError("A validation finding has missing or inconsistent participant evidence.") from None
        findings.append(ValidationFinding(ValidationResult(**deepcopy(_values(result))),
                                          tuple(participant for participant, _ in linked), arithmetic))
    return tuple(findings)


def query_validation_findings(
    *, session_factory: sessionmaker[Session], filters: FindingFilters = FindingFilters(),
    limit: int = 50, after: FindingCursor | None = None,
) -> FindingPage:
    """Page findings by ascending validation run ID and result number."""
    if not isinstance(filters, FindingFilters) or (after is not None and not isinstance(after, FindingCursor)):
        raise ValueError("Use a FindingFilters object and optional FindingCursor.")
    if type(limit) is not int or not 1 <= limit <= _MAX_PAGE:
        raise ValueError(f"limit must be between 1 and {_MAX_PAGE}.")
    order = (ValidationResult.validation_run_id, ValidationResult.result_no)
    query = _finding_statement(filters)
    if after is not None:
        query = query.where(tuple_(*order) > tuple_(after.validation_run_id, after.result_no))
    with open_session(session_factory) as session:
        rows = session.scalars(query.order_by(*order).limit(limit + 1)).all()
        selected = rows[:limit]
        keys = [(row.validation_run_id, row.result_no) for row in selected]
        links = session.execute(_participant_statement(keys)).all() if keys else ()
        items = _findings(selected, links)
    return FindingPage(items, FindingCursor(*keys[-1]) if len(rows) > limit else None)
