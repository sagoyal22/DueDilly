"""Offline safeguards and inventory checks for rollback-only query verification."""

from contextlib import contextmanager
import json
from types import SimpleNamespace
from unittest.mock import MagicMock, Mock
from uuid import UUID

import pytest

from src.database import verify_financial_persistence as command
from src.database import verify_financial_queries as queries
from src.database.models import ValidationResult, ValidationRunInput
from src.database.verify_document_registration import VerificationError


@pytest.mark.parametrize("pages, error", [
    ([([1, 2], 2), ([3], None)], None),
    ([([1, 2], 2), ([2, 3], None)], "duplicate"),
    ([([1, 2], 7)], "continuation"),
    ([([], 1)], "continuation"),
])
def test_page_inventory_detects_duplicate_ids_and_bad_continuations(pages, error):
    fetch = Mock(side_effect=pages)
    if error:
        with pytest.raises(VerificationError, match=error):
            queries._walk(fetch, int, int)
    else:
        assert queries._walk(fetch, int, int) == [1, 2, 3]
        assert [call.args[0] for call in fetch.call_args_list] == [None, 2]


def test_complete_financial_inventory_rejects_omitted_id():
    items = [SimpleNamespace(record=SimpleNamespace(id=1))]
    with pytest.raises(VerificationError, match="identities"):
        queries._assert_inventory(items, {1: object(), 2: object()})


def test_original_producer_inventory_rejects_a_later_validation_identity():
    original_key = UUID(int=1)
    result = ValidationResult(result_no=1, validation_run_id=1, cell_id=7, input_ordinal=1)
    input_row = ValidationRunInput(input_ordinal=1, validation_run_id=1, extraction_run_id=8)
    run = SimpleNamespace(persistence_key=original_key, build_id=None, policy_manifest={})
    graph = SimpleNamespace(run=run, results=(result,), inputs=(input_row,))
    record = SimpleNamespace(id=12, version_no=1, producing_result_no=1, validation_input_ordinal=1)
    citation = SimpleNamespace(cell_identity="exact")
    producer = SimpleNamespace(
        financial_record_id=12, version_no=1, validation_key=original_key, build_id=None,
        policy_manifest={}, input=input_row, observation=result, source_cell="exact",
    )
    queries._check_producer(producer, graph, record, citation)
    producer.validation_key = UUID(int=2)
    with pytest.raises(VerificationError, match="original pinned"):
        queries._check_producer(producer, graph, record, citation)


def test_profiler_explains_real_bound_select_and_only_emits_plan_metrics(monkeypatch, capsys):
    connection = MagicMock()
    listeners = []
    monkeypatch.setattr(queries.event, "listen", lambda conn, name, observer: listeners.append(observer))
    monkeypatch.setattr(queries.event, "remove", lambda conn, name, observer: listeners.remove(observer))
    plan = [{"Planning Time": 0.1, "Execution Time": 0.25, "Planning": {"Shared Hit Blocks": 4},
             "Plan": {"Node Type": "Sort", "Sort Method": "quicksort", "Plan Rows": 1, "Actual Rows": 2,
                      "Plans": [{"Node Type": "Index Scan", "Index Name": "pk_financial_records",
                                 "Actual Loops": 1, "Shared Hit Blocks": 3, "Filter": "private-token"}]}}]
    connection.exec_driver_sql.return_value.scalar_one.return_value = plan
    parameters = {"record_id": 41}

    def public_read():
        context = SimpleNamespace(compiled=SimpleNamespace(statement=SimpleNamespace(is_select=True)))
        listeners[0](connection, None, "SELECT id FROM financial_records WHERE id=%(record_id)s", parameters,
                     context, False)
        return "response"

    assert queries._profile(connection, ("record",), public_read) == "response"
    assert listeners == []
    connection.exec_driver_sql.assert_called_once_with(
        "EXPLAIN (ANALYZE, BUFFERS, FORMAT JSON) SELECT id FROM financial_records WHERE id=%(record_id)s", parameters,
    )
    emitted = capsys.readouterr().out
    assert "private-token" not in emitted and "record_id" not in emitted
    summary = json.loads(emitted.removeprefix("QUERY PLAN "))
    assert summary["planning_ms"] == 0.1 and summary["execution_ms"] == 0.25
    assert summary["plan"]["Sort Method"] == "quicksort"
    assert summary["plan"]["Plans"][0]["Index Name"] == "pk_financial_records"


def test_profiler_unsubscribes_and_refuses_nonselect(monkeypatch):
    connection = MagicMock()
    listen = Mock()
    remove = Mock()
    monkeypatch.setattr(queries.event, "listen", listen)
    monkeypatch.setattr(queries.event, "remove", remove)

    def invalid():
        callback = listen.call_args.args[2]
        context = SimpleNamespace(compiled=SimpleNamespace(statement=SimpleNamespace(is_select=True)))
        callback(connection, None, "UPDATE financial_records SET version_no=1", (), context, False)

    with pytest.raises(VerificationError, match="single SELECT"):
        queries._profile(connection, ("record",), invalid)
    remove.assert_called_once()
    connection.exec_driver_sql.assert_not_called()


@pytest.mark.parametrize("report_mode", [False, True])
def test_query_extension_uses_existing_admission_and_final_files(monkeypatch, report_mode):
    sandbox, storage = object(), object()
    reports = [("approved.pdf", {})]
    monkeypatch.setattr(command, "load_migration_sandbox", lambda: sandbox)
    target = Mock()
    monkeypatch.setattr(command, "_check_target", target)
    monkeypatch.setattr(command, "_fixture_storage", lambda: ("private", storage))
    read_reports = Mock(return_value=reports)
    monkeypatch.setattr(command, "_read_report_inputs", read_reports)
    effects = Mock()
    monkeypatch.setattr(command, "_verify_artifacts", effects)

    def exercise(connection, adapter, retained, actual_reports):
        assert (connection, adapter, actual_reports) == ("admitted", storage, reports if report_mode else None)
        retained["fixture.pdf"] = "digest"
        raise VerificationError("fixture discrepancy")

    monkeypatch.setattr(queries, "exercise_queries", exercise)

    def rollback(actual_sandbox, root, adapter, run, confirm):
        assert actual_sandbox is sandbox
        retained = run("admitted", adapter)
        confirm(root, adapter, retained)

    monkeypatch.setattr(command, "_run_rollback", rollback)
    flags = ["--allow-rollback-fixture-writes", "--verify-queries"]
    if report_mode:
        flags.append("--allow-moldtek-report-registration")
    assert command.main(flags) == 1
    target.assert_called_once_with(sandbox, committed=False)
    effects.assert_called_once_with("private", storage, {"fixture.pdf": "digest"}, empty_staging=True)
    assert read_reports.call_count == int(report_mode)


def test_synthetic_savepoint_rolls_back_before_moldtek(monkeypatch):
    connection = MagicMock()
    retained = {}
    order = []
    connection.begin_nested.return_value.rollback.side_effect = lambda: order.append("rollback")
    monkeypatch.setattr(queries, "_synthetic", lambda *_: ("factory", "original", SimpleNamespace(
        materializations=[SimpleNamespace(record=SimpleNamespace(cell_id=12))],
    )))
    monkeypatch.setattr(queries, "_check_historical", lambda *_: order.append("history"))
    monkeypatch.setattr(queries, "_profile", lambda *_: order.append("plan"))
    monkeypatch.setattr(queries, "_table_counts", lambda _: {})
    monkeypatch.setattr(queries, "_moldtek", lambda *_: ("factory", [], "runtime", "benchmark"))
    monkeypatch.setattr(queries, "_check_moldtek", lambda *_: order.append("reports"))
    queries.exercise_queries(connection, object(), retained, ["report"])
    assert order == ["history", "plan", "rollback", "reports"]
