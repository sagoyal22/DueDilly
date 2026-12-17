"""Offline verification of draft projection, producer prerequisites and history reads."""

from copy import deepcopy
from datetime import date
from decimal import Decimal
from unittest.mock import MagicMock, Mock

import pytest
from sqlalchemy.dialects import postgresql
from sqlalchemy.exc import OperationalError

from src.database import financial_records as records
from src.database.connection import DatabaseSessionError, open_session
from src.database.financial_persistence import FinancialSnapshotError, _prepare
from src.database.models import FinancialExtractionRun, FinancialRecord
from test_financial_persistence import draft
from test_financial_pipeline import pdf


@pytest.fixture
def stored(draft):
    result, request, graph = draft
    values, _, _ = _prepare(request, result, graph)
    return FinancialExtractionRun(id=88, **values), graph


def test_producer_foreign_keys_apply_even_to_version_one():
    table = FinancialRecord.__table__
    required = {"validation_run_id", "validation_input_ordinal", "producing_result_no"}
    assert all(not table.c[name].nullable for name in required)
    producers = {fk.name: tuple((element.parent.name, element.target_fullname) for element in fk.elements)
                 for fk in table.foreign_key_constraints if "producer" in fk.name}
    assert set(producers.values()) == {
        (("validation_run_id", "validation_run_inputs.validation_run_id"),
         ("validation_input_ordinal", "validation_run_inputs.input_ordinal"),
         ("extraction_run_id", "validation_run_inputs.extraction_run_id")),
        (("validation_run_id", "validation_results.validation_run_id"),
         ("producing_result_no", "validation_results.result_no"),
         ("validation_input_ordinal", "validation_results.input_ordinal"), ("cell_id", "validation_results.cell_id")),
    }


def test_projects_only_drafts_and_preserves_reported_evidence(stored, monkeypatch):
    extraction, graph = stored
    session = MagicMock()
    session.get.side_effect = [extraction, graph.run]
    verified = Mock(return_value=graph)
    monkeypatch.setattr(records, "_verified_graph", verified)
    drafts = records.FinancialRecordRepository(session).project_initial(extraction.id)
    verified.assert_called_once_with(session, graph.run)
    assert len(drafts) == 4
    first = next(iter(drafts.values()))
    assert first.cell_id == graph.table_ids.cells[first.identity] and first.extraction_run_id == 88
    assert first.ingestion_run_id == graph.run.id and first.metric_kind == "monetary"
    assert first.account_code == "cash_and_cash_equivalents" and first.scope == "unknown"
    assert first.reported_amount.as_tuple() == Decimal("12.3400").as_tuple() and first.reported_scale == 4
    assert first.period_end == date(2025, 3, 31) and first.currency_code is first.reported_unit is None
    assert first.review_status == "needs_review"
    assert first.draft_evidence == extraction.financial_snapshot["records"][0]["value"]
    first.draft_evidence["observation"]["review_status"] = "damaged local copy"
    assert extraction.financial_snapshot["records"][0]["value"]["observation"]["review_status"] == "needs_review"
    assert {projection.cell_id for projection in drafts.values()}.isdisjoint(
        item["cell_id"] for item in extraction.financial_snapshot["exclusions"]
    )
    session.add.assert_not_called()
    session.flush.assert_not_called()
    session.commit.assert_not_called()


@pytest.mark.parametrize("problem", ["wrong run", "wrong cell", "missing cell", "token", "duplicate", "normalize", "approval"])
def test_rejects_inconsistent_stored_draft_source(stored, problem):
    extraction, graph = stored
    entries = extraction.financial_snapshot["records"]
    first = entries[0]
    obs = first["value"]["observation"]
    if problem == "wrong run":
        obs["source"]["ingestion_run_id"] += 1
    elif problem == "wrong cell":
        first["cell_id"] = extraction.financial_snapshot["exclusions"][0]["cell_id"]
    elif problem == "missing cell":
        graph.table_ids.cells.clear()
    elif problem == "token":
        obs["source"]["cell"]["raw_text"] = "forged"
    elif problem == "duplicate":
        entries[1] = deepcopy(first)
    elif problem == "normalize":
        obs["value"]["normalized_amount"] = "1.00"
    else:
        obs["review_status"] = "approved"
    with pytest.raises(FinancialSnapshotError):
        records._project_drafts(extraction, graph)


def test_projects_explicit_zero_with_precision_and_distinguishes_nonmonetary(stored):
    extraction, graph = stored
    record = extraction.financial_snapshot["records"][0]
    value = record["value"]
    observation = value["observation"]
    cell = next(cell for cell in graph.cells if cell.id == record["cell_id"])
    cell.raw_text, cell.status = "0.0000", "zero"
    observation["source"]["cell"].update(raw_text="0.0000", status="zero")
    observation["value"].update(reported_amount="0.0000", reported_scale=4, metric_kind="share_count")
    observation["period"].update(kind=None, start=None, end=None, instant_role=None)
    value["period"]["period"] = observation["period"]
    value["parsing"].update(amount="0.0000", reported_scale=4)
    first = next(iter(records._project_drafts(extraction, graph).values()))
    assert first.reported_amount.as_tuple() == Decimal("0.0000").as_tuple()
    assert first.metric_kind == "share_count" and first.reported_scale == 4
    assert first.period_start is first.period_end is first.period_kind is None


def test_failed_assembly_remains_outside_projections(stored):
    extraction, graph = stored
    snapshot = extraction.financial_snapshot
    original = snapshot["records"].pop(0)
    obs = original["value"]["observation"]
    source = obs["source"]
    identity = {field: source[field] for field in
                ("document_id", "statement_set_key", "statement_id", "block_id", "row_id", "page_number")}
    identity.update(statement_type=obs["statement_type"], column_id=source["cell"]["column_id"])
    snapshot["failures"].append({"cell_id": original["cell_id"], "value": {
        "identity": identity, "cell": source["cell"], "reason": "synthetic_failure",
    }})
    snapshot["summary"].update(assembled=3, assembly_failures=1)
    extraction.status = "partial"
    assert original["cell_id"] not in {draft.cell_id for draft in records._project_drafts(extraction, graph).values()}


def _versions():
    fields = dict(cell_id=4, extraction_run_id=88, validation_run_id=19, validation_input_ordinal=2,
                  producing_result_no=20, review_status="needs_review", interpretation={"value": "12.3400"})
    return [
        FinancialRecord(id=11, version_no=1, supersedes_id=None, **fields),
        FinancialRecord(id=17, version_no=2, supersedes_id=11, **fields),
    ]


def test_version_history_head_and_detached_reads():
    first, latest = _versions()
    session = MagicMock()
    repo = records.FinancialRecordRepository(session)
    session.scalars.return_value = [first, latest]
    assert [row.id for row in repo.history_for_cell(4)] == [11, 17]
    assert [row.id for row in repo.list_for_extraction(88)] == [11, 17]
    session.scalars.return_value = Mock(**{"one_or_none.return_value": latest})
    head = repo.current_for_cell(4)
    assert head.id == 17 and head.validation_run_id == 19
    compiled = str(session.scalars.call_args.args[0].compile(dialect=postgresql.dialect()))
    assert "ORDER BY financial_records.version_no DESC" in compiled
    assert "WHERE financial_records.cell_id" in compiled and "WHERE financial_records.review_status" not in compiled
    session.get.return_value = first
    loaded = repo.get_by_id(11)
    loaded.interpretation["value"] = "changed local copy"
    assert first.interpretation["value"] == "12.3400"
    latest.supersedes_id = 12
    session.scalars.return_value = [first, latest]
    with pytest.raises(FinancialSnapshotError, match="invalid predecessor"):
        repo.history_for_cell(4)
    session.commit.assert_not_called()


def test_resolves_only_exact_draft_cell_extraction_and_version(stored, monkeypatch):
    extraction, graph = stored
    draft = next(iter(records._project_drafts(extraction, graph).values()))
    session = MagicMock()
    session.get.side_effect = [extraction, graph.run]
    monkeypatch.setattr(records, "_verified_graph", Mock(return_value=graph))
    existing = FinancialRecord(id=30, cell_id=draft.cell_id, extraction_run_id=88, version_no=2)
    session.scalars.return_value.one_or_none.return_value = existing
    resolved = records.FinancialRecordRepository(session).resolve_draft_version(88, draft.identity, version_no=2)
    assert resolved.id == existing.id
    compiled = session.scalars.call_args.args[0].compile(dialect=postgresql.dialect())
    assert compiled.params == {"cell_id_1": draft.cell_id, "version_no_1": 2, "extraction_run_id_1": 88}


def test_read_failure_uses_existing_safe_session_boundary():
    factory = MagicMock()
    session = factory.return_value.__enter__.return_value
    session.scalars.side_effect = OperationalError("select", {}, RuntimeError("private-password"))
    with pytest.raises(DatabaseSessionError) as error:
        with open_session(factory) as active:
            records.FinancialRecordRepository(active).history_for_cell(4)
    assert "private-password" not in str(error.value)
    session.commit.assert_not_called()
