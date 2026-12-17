"""Evidence reads use exact relational keys and preserve captured participant roles."""

from dataclasses import asdict
from decimal import Decimal
import hashlib
import json
from unittest.mock import MagicMock
from uuid import UUID

import pytest
from sqlalchemy.dialects import postgresql

from src.database import financial_evidence as evidence
from src.database.financial_graph import _projection
from src.database.models import (
    Document, FinancialRecord, Statement, StatementSet, TableCell, TableColumn, TableRow, ValidationResult,
    ValidationResultRecord, ValidationRunInput,
)
from src.storage.identity import storage_key
from test_financial_persistence import draft
from test_financial_pipeline import pdf
from test_validation_persistence import batch

DIGEST = hashlib.sha256(b"financial fixture").digest()


@pytest.fixture
def source_row(batch):
    from src.database.validation_persistence import _prepare

    session, request, result, _ = batch
    prepared = _prepare(session, request, result)
    stored = prepared.results[0]
    projected = _projection(stored)
    source = projected["interpretation"]["source"]
    raw = source["cell"]
    digest = source["document_id"]
    number = source["page_number"]
    record = FinancialRecord(id=80, version_no=2, cell_id=stored["cell_id"], extraction_run_id=61,
                             validation_run_id=91, validation_input_ordinal=1, producing_result_no=1, **projected)
    row = {
        FinancialRecord: record,
        Document: Document(id=16, byte_length=200, content_sha256=bytes.fromhex(digest), storage_backend="local",
                           storage_key=storage_key(digest)),
        TableCell: TableCell(id=record.cell_id, block_id=6, row_id=7, column_id=8, raw_text=raw["raw_text"],
                             bbox=raw["bbox"], status=raw["status"], eligible=True, exclusion_reasons=[],
                             review_indicators=["unresolved_currency_or_units"]),
        TableRow: TableRow(id=7, source_row_key=source["row_id"], bbox=[0, 0, 25, 25], warnings=["row evidence"]),
        TableColumn: TableColumn(id=8, source_column_key=raw["column_id"], role="value"),
        Statement: Statement(id=4, statement_type=projected["interpretation"]["statement_type"], source_pages=[number],
                             source_statement_key=source["statement_id"], reporting_scope="standalone", warnings=[]),
        StatementSet: StatementSet(id=3, source_set_key=source["statement_set_key"]),
        "extraction_id": 61, "extraction_key": UUID(int=61), "ingestion_id": source["ingestion_run_id"],
        "ingestion_key": UUID(int=7), "title": None, "content": {"sha256": digest, "byte_length": 200},
        "block_id": 6, "block_key": source["block_id"], "block_bbox": [0, 0, 30, 30], "rotation_applied": 90,
        "method": "coordinates", "block_warnings": ["source warning"], "pdf_page": number, "needs_ocr": False,
    }
    return row, ValidationResult(validation_run_id=91, **stored)


def test_exact_source_geometry_and_path_free_citation(source_row):
    row, _ = source_row
    factory = MagicMock()
    session = factory.return_value.__enter__.return_value
    session.execute.return_value.mappings.return_value.one_or_none.return_value = row
    result = evidence.get_financial_source(80, session_factory=factory)
    citation = result.citation
    assert citation.sha256 == row[Document].content_sha256.hex()
    assert (citation.document_id, citation.financial_record_id, citation.version_no) == (16, 80, 2)
    assert citation.pdf_page_number == row["pdf_page"] and citation.printed_page_number is None
    assert citation.cell_bbox == tuple(row[TableCell].bbox)
    assert citation.rotation_applied == 90
    assert result.page_text is result.row.note_reference is result.document_title is None
    assert result.extraction_warnings == ("source warning", "row evidence")
    assert result.record.reported_amount.as_tuple() == Decimal("12.3400").as_tuple()
    assert result.record.reporting_company_id is None and result.record.review_status == "needs_review"
    serialized = json.dumps(asdict(citation))
    assert "storage_key" not in serialized and "path" not in serialized
    statement = session.execute.call_args.args[0]
    assert "run_pages.page_text" not in str(statement)
    assert "financial_extraction_runs.financial_snapshot" not in str(statement)
    assert "table_rows.block_id = table_cells.block_id" in str(statement)
    row["page_text"] = "Only this page"
    assert evidence.get_financial_source(80, session_factory=factory, include_page_text=True).page_text == "Only this page"
    assert "run_pages.page_text" in str(session.execute.call_args.args[0])
    session.commit.assert_not_called()
    session.flush.assert_not_called()


def test_missing_record_distinct_from_inconsistent_source(source_row):
    row, _ = source_row
    factory = MagicMock()
    session = factory.return_value.__enter__.return_value
    session.execute.return_value.mappings.return_value.one_or_none.side_effect = [
        None, {**row, "pdf_page": None}, {**row, "content": {"sha256": DIGEST.hex(), "byte_length": 200}},
    ]
    assert evidence.get_financial_source(80, session_factory=factory) is None
    for _ in range(2):
        with pytest.raises(evidence.EvidenceLineageError, match="source lineage"):
            evidence.get_financial_source(80, session_factory=factory)


def test_producer_uses_original_validation_ids_and_exact_draft(source_row):
    row, observation = source_row
    factory = MagicMock()
    session = factory.return_value.__enter__.return_value
    session.execute.return_value.mappings.return_value.one_or_none.return_value = row
    input_row = ValidationRunInput(validation_run_id=91, input_ordinal=1, extraction_run_id=61, disposition="accepted",
                                   accepted_content_sha256=row[Document].content_sha256)
    producer_row = (observation, input_row, UUID(int=91), "build", {"version": 1})
    session.execute.return_value.one_or_none.return_value = producer_row
    resolved = evidence.get_validation_producer(80, session_factory=factory)
    assert resolved.validation_key == UUID(int=91) and resolved.version_no == 2
    assert resolved.observation.payload["review"]["blockers"]
    assert resolved.observation.payload["normalization"] == observation.payload["normalization"]
    assert resolved.observation.payload["fiscal_period"] == observation.payload["fiscal_period"]
    assert resolved.policy_manifest == {"version": 1}
    compiled = session.execute.call_args.args[0].compile(dialect=postgresql.dialect())
    assert sorted(compiled.params.values()) == [1, 91]
    assert "ORDER BY" not in str(compiled)
    input_row.input_ordinal = 2
    with pytest.raises(evidence.EvidenceLineageError, match="producer"):
        evidence.get_validation_producer(80, session_factory=factory)
    session.execute.return_value.one_or_none.return_value = None
    with pytest.raises(evidence.EvidenceLineageError, match="producer"):
        evidence.get_validation_producer(80, session_factory=factory)


def finding_rows():
    first = {"document_id": DIGEST.hex(), "ingestion_run_id": 10, "row_id": "first"}
    second = {**first, "row_id": "second"}
    pair = ValidationResult(
        validation_run_id=23, result_no=8, family="comparative_pair", outcome="cross_report_discrepancy",
        payload={"left": {"target": first, "amount": "12.340000"}, "right": {"target": second, "amount": "12.350000"},
                 "absolute_difference": "0.010000", "relative_difference": None},
    )
    reconciliation = ValidationResult(
        validation_run_id=23, result_no=9, family="reconciliation", outcome="missing", rule_id="fixture.rule",
        payload={"participants": [first, second], "inputs": [{"target": second, "amount": "12.350000", "coefficient": -1}],
                 "expected": None, "residual": None},
    )

    def link(result, role, ordinal, target, exact_record=None):
        source_no = 1 if target == first else 2
        return (ValidationResultRecord(validation_run_id=23, result_no=result, role=role, ordinal=ordinal,
                                       input_ordinal=1, cell_id=30 + source_no, basis_result_no=source_no,
                                       financial_record_id=exact_record), 15, "accepted", "observation", target,
                15 if exact_record else None, 10, DIGEST)

    pair_links = [link(8, "left", 1, first), link(8, "right", 1, second)]
    recon_links = [link(9, "operand", 1, second), link(9, "participant", 1, first),
                   link(9, "participant", 2, second, 90), link(9, "reported", 1, second)]
    return pair, reconciliation, pair_links, recon_links


def test_findings_page_keeps_roles_exact_version_and_decimal_evidence():
    pair, reconciliation, pair_links, recon_links = finding_rows()
    factory = MagicMock()
    session = factory.return_value.__enter__.return_value
    session.scalars.return_value.all.side_effect = [[pair, reconciliation], [reconciliation]]
    session.execute.return_value.all.side_effect = [pair_links, recon_links]
    result = evidence.query_validation_findings(session_factory=factory, limit=1)
    assert result.next_cursor == evidence.FindingCursor(23, 8)
    finding = result.items[0]
    assert (finding.result.outcome, tuple(item.role for item in finding.participants)) == (
        "cross_report_discrepancy", ("left", "right"),
    )
    assert finding.arithmetic["absolute_difference"].as_tuple() == Decimal("0.010000").as_tuple()
    assert all(item.financial_record_id is None for item in finding.participants)
    next_page = evidence.query_validation_findings(session_factory=factory, limit=1, after=result.next_cursor)
    finding = next_page.items[0]
    assert next_page.next_cursor is None
    assert tuple(item.role for item in finding.participants) == ("operand", "participant", "participant", "reported")
    assert [item.financial_record_id for item in finding.participants] == [None, None, 90, None]
    assert finding.result.payload["inputs"][0]["coefficient"] == -1
    assert finding.arithmetic["inputs"][0]["amount"].as_tuple() == Decimal("12.350000").as_tuple()
    assert session.execute.call_count == 2
    query = str(session.scalars.call_args.args[0].compile(dialect=postgresql.dialect()))
    assert "(validation_results.validation_run_id, validation_results.result_no) >" in query
    session.commit.assert_not_called()


def test_finding_filters_distinguish_shared_source_and_exact_record_participant():
    shared = str(evidence._finding_statement(evidence.FindingFilters(
        document_id=7, extraction_run_id=15, cell_id=32, validation_run_id=23, result_no=9,
        family="reconciliation", outcome="missing", rule_id="fixture.rule",
    )).compile(dialect=postgresql.dialect()))
    assert "validation_result_records.cell_id =" in shared and "validation_results.cell_id =" in shared
    assert "financial_record_id =" not in shared
    pinned = str(evidence._finding_statement(evidence.FindingFilters(financial_record_id=90)).compile(
        dialect=postgresql.dialect()))
    assert "validation_result_records.financial_record_id =" in pinned and " OR " not in pinned
    query = evidence._finding_statement(evidence.FindingFilters(
        rule_id="fixture.rule", check_outcome="not_evaluated", blocker="fixture.blocker",
    )).compile(dialect=postgresql.dialect())
    assert [{"policy": {"rule_id": "fixture.rule"}, "outcome": "not_evaluated"}] in query.params.values()
    assert " @> " in str(query)


def test_participant_mismatch_and_missing_participant_are_rejected():
    pair, _, links, _ = finding_rows()
    with pytest.raises(evidence.EvidenceLineageError):
        evidence._findings([pair], links[:1])
    wrong = [(*links[0][:-2], 99, DIGEST), links[1]]
    with pytest.raises(evidence.EvidenceLineageError):
        evidence._findings([pair], wrong)


def test_finding_bounds_and_empty_reads():
    factory = MagicMock()
    with pytest.raises(ValueError):
        evidence.query_validation_findings(session_factory=factory, limit=101)
    with pytest.raises(ValueError):
        evidence.FindingFilters(result_no=2)
    with pytest.raises(ValueError):
        evidence.FindingFilters(check_outcome="generic")
    factory.assert_not_called()
    session = factory.return_value.__enter__.return_value
    session.scalars.return_value.all.return_value = []
    page = evidence.query_validation_findings(session_factory=factory)
    assert page == evidence.FindingPage((), None)
    session.execute.assert_not_called()
