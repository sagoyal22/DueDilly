"""Offline tests of the integrated financial transaction and its durable receipt."""

from contextlib import contextmanager
from dataclasses import replace
from decimal import Decimal
from unittest.mock import MagicMock

import pytest

from src.database import financial_graph as graph
from src.database.connection import DatabaseSessionError
from src.database.ingestion_runs import _values
from src.database.models import FinancialRecord, ValidationResult, ValidationRun, ValidationRunInput
from src.database.models.validation import ValidationResultRecord
from src.database.validation_persistence import ValidationPersistenceError, _GRAPH_SEAL, _prepare
from test_validation_persistence import batch
from test_financial_persistence import draft
from test_financial_pipeline import pdf


@pytest.fixture
def integrated(monkeypatch, batch):
    session, request, result, _ = batch
    snapshots = _prepare(session, request, result)
    intents = tuple(graph.MaterializationIntent(item.input_ordinal, item.cell_id, None)
                    for item in reversed(snapshots.producers))
    capture = graph.ValidationCapture(request, result, intents, "test-method", "test-actor", "test-reason")
    state = {ValidationRun: [], ValidationRunInput: [], ValidationResult: [],
             FinancialRecord: [], ValidationResultRecord: []}

    def execute(statement):
        compiled = statement.compile()
        if statement.is_insert:
            params = dict(compiled.params)
            if state[ValidationRun]:
                return MagicMock(**{"scalar_one_or_none.return_value": None})
            state[ValidationRun].append(ValidationRun(id=50, **params))
            return MagicMock(**{"scalar_one_or_none.return_value": 50})
        return MagicMock()

    def add(row):
        if isinstance(row, FinancialRecord):
            row.id = 100 + len(state[FinancialRecord])
        state[type(row)].append(row)

    def scalars(statement):
        model = statement.column_descriptions[0]["entity"]
        if model is FinancialRecord:
            cell_id = next(iter(statement.compile().params.values()))
            return [row for row in state[model] if row.cell_id == cell_id]
        return state[model]

    def load_rows(_session, model, statement):
        rows = state[model]
        if model is FinancialRecord:
            ids = next(iter(statement.compile().params.values()))
            rows = [row for row in rows if (row.id in ids if isinstance(ids, list) else row.validation_run_id == ids)]
        if model is ValidationResultRecord:
            rows = sorted(rows, key=lambda row: (row.result_no, row.role, row.ordinal))
        return tuple(model(**_values(row)) for row in rows)

    original_get = session.get.side_effect
    session.get.side_effect = lambda model, key: state[model][0] if model is ValidationRun else original_get(model, key)
    session.execute.side_effect = execute
    session.add.side_effect = add
    session.add_all.side_effect = lambda rows: [add(row) for row in rows]
    session.scalar.side_effect = lambda _: state[ValidationRun][0]
    session.scalars.side_effect = scalars
    monkeypatch.setattr(graph, "_load_rows", load_rows)
    return session, capture, state


def test_integrated_write_and_historical_replay(integrated):
    session, capture, state = integrated
    written = graph.write_financial_graph(session, capture)
    locks = [next(iter(call.args[0].compile().params.values())) for call in session.execute.call_args_list
             if not call.args[0].is_insert]
    assert locks == sorted(locks) and len(locks) == 4
    assert written.disposition == "created"
    assert len(written.materializations) == 4
    assert written.participants and all(row.financial_record_id is None for row in written.participants)
    assert {item.record.version_no for item in written.materializations} == {1}
    assert all(item.record.producing_result_no == item.producer.result_no
               and item.record.review_status == "needs_review" and item.record.reporting_company_id is None
               for item in written.materializations)
    assert any(item.record.reported_amount.as_tuple() == Decimal("12.3400").as_tuple()
               for item in written.materializations)
    first = written.materializations[0].record
    state[FinancialRecord].append(FinancialRecord(**{**_values(first), "id": 999, "version_no": 2,
                                                     "supersedes_id": first.id, "validation_run_id": 61}))
    replayed = graph.write_financial_graph(session, capture)
    assert replayed.disposition == "reused" and replayed.identity == written.identity
    assert [item.record.id for item in replayed.materializations] == [item.record.id for item in written.materializations]
    assert len(state[FinancialRecord]) == 5
    session.commit.assert_not_called()
    with pytest.raises(ValidationPersistenceError):
        graph.write_financial_graph(session, replace(capture, change_reason="conflicting request"))
    state[ValidationResultRecord].pop()
    with pytest.raises(ValidationPersistenceError, match="participants"):
        graph.write_financial_graph(session, capture)


def test_cross_input_intent_stops_before_inserting(integrated):
    session, capture, _ = integrated
    intent = replace(capture.intents[0], input_ordinal=2)
    with pytest.raises(ValidationPersistenceError, match="no exact observation producer"):
        graph.write_financial_graph(session, replace(capture, intents=(intent,)))
    session.execute.assert_not_called()


def test_validation_only_seals_participants_without_creating_versions(integrated):
    session, capture, state = integrated
    evidence_only = graph.ValidationCapture(capture.request, capture.result, ())
    result = graph.write_financial_graph(session, evidence_only)
    assert result.producers and result.participants
    assert not result.materializations
    assert not state[FinancialRecord]
    assert graph.write_financial_graph(session, evidence_only).identity == result.identity


def test_append_policy_checks_expected_head_and_preserves_predecessor(integrated):
    session, capture, _ = integrated
    request, intents = graph._intent_request(capture)
    prepared = _prepare(session, request, capture.result)
    intent, basis, projection = graph._candidates(prepared, intents)[0]
    original = graph._materialize(session, capture, 50, [(intent, basis, projection)])[0]
    with pytest.raises(ValidationPersistenceError, match="stale"):
        graph._materialize(session, capture, 51, [(intent, basis, projection)])
    successor = replace(intent, expected_head_id=original["record_id"])
    assert graph._materialize(session, capture, 51, [(successor, basis, projection)])[0]["disposition"] == "reused"
    changed = {**projection, "scope": "consolidated"}
    with pytest.raises(ValidationPersistenceError, match="explicit append"):
        graph._materialize(session, capture, 51, [(successor, basis, changed)])
    appended = graph._materialize(session, capture, 51, [(replace(successor, allow_append=True), basis, changed)])[0]
    assert appended["record_id"] != original["record_id"]
    first, second = graph.FinancialRecordRepository(session).history_for_cell(intent.cell_id)
    assert first.scope == projection["scope"]
    assert second.version_no == 2 and second.supersedes_id == first.id


@pytest.mark.parametrize("failed_stage", ["result", "record", "participant", "graph"])
def test_failure_rolls_back_staged_graph(integrated, failed_stage):
    from sqlalchemy.exc import OperationalError

    session, capture, state = integrated
    original_add_all = session.add_all.side_effect
    original_add = session.add.side_effect

    def fail():
        raise OperationalError(None, None, RuntimeError("private details"))

    def add_all(rows):
        if failed_stage == "participant" and rows and isinstance(rows[0], ValidationResultRecord):
            fail()
        return original_add_all(rows)

    def add(row):
        if (failed_stage == "record" and isinstance(row, FinancialRecord)
                or failed_stage == "result" and isinstance(row, ValidationResult)):
            fail()
        return original_add(row)

    def flush():
        if failed_stage == "graph" and state[ValidationResultRecord]:
            state[ValidationResultRecord].pop()

    def exit_transaction(error_type, *_):
        if error_type is not None:
            for rows in state.values():
                rows.clear()

    session.add_all.side_effect = add_all
    session.add.side_effect = add
    session.flush.side_effect = flush
    session.__enter__.return_value = session
    session.begin.return_value.__exit__.side_effect = exit_transaction
    pattern = "participants" if failed_stage == "graph" else "before finalization"
    with pytest.raises(ValidationPersistenceError, match=pattern) as error:
        graph.persist_financial_graph(capture, session_factory=lambda: session)
    assert "private details" not in str(error.value)
    assert not any(state.values())
    session.begin.return_value.__exit__.assert_called_once()


def test_commit_uncertainty_and_fresh_reconciliation(monkeypatch, integrated):
    session, capture, state = integrated

    @contextmanager
    def uncertain(_):
        yield session
        raise DatabaseSessionError("commit acknowledgement unavailable")

    monkeypatch.setattr(graph, "transaction", uncertain)
    with pytest.raises(graph.FinancialCommitUncertain) as error:
        graph.persist_financial_graph(capture, session_factory=lambda: session)
    session.__enter__.return_value = session
    recovered = graph.reconcile_financial_graph(error.value.identity, session_factory=lambda: session)
    assert recovered.identity == error.value.identity and len(recovered.materializations) == 4
    stored = state[ValidationRun][0]
    stored.effective_evidence[_GRAPH_SEAL]["graph_sha256"] = "invalid"
    with pytest.raises(ValidationPersistenceError, match="seal verification"):
        graph.reconcile_financial_graph(error.value.identity, session_factory=lambda: session)
