"""Exercise validation persistence with typed outcomes and offline sealed sources."""
from collections import Counter
from dataclasses import replace
from unittest.mock import MagicMock
from uuid import UUID

import pytest
from sqlalchemy.exc import OperationalError

from src.database import financial_persistence as extraction
from src.database import validation_persistence as validation
from src.database.models import FinancialExtractionRun, IngestionRun, ValidationResult, ValidationRun, ValidationRunInput
from src.financial.pipeline import extract_from_ingestion
from src.financial.validation.pipeline import PipelineError, ValidationInputs, validate_financial_results
from test_financial_persistence import draft, sealed_fixture
from test_financial_pipeline import pdf


def prepare_sources(monkeypatch, captures):
    session = MagicMock()
    session.connection().dialect.name = "postgresql"
    session.connection().connection.driver_connection.autocommit = False
    session.connection().get_isolation_level.return_value = "READ COMMITTED"
    graphs = {graph.run.id: graph for _, _, graph in captures}
    monkeypatch.setattr(validation, "_verified_graph", lambda session, parent: graphs[parent.id])
    models = {(IngestionRun, key): graph.run for key, graph in graphs.items()}
    submissions = []
    for number, (document, request, graph) in enumerate(captures, 61):
        values, _, _ = extraction._prepare(request, document, graph)
        models[FinancialExtractionRun, number] = FinancialExtractionRun(id=number, **values)
        submissions.append(validation.ValidationSubmission(graph.run.source_locator, number, "accepted"))
    session.get.side_effect = lambda model, key: models.get((model, key))
    return session, validation.ValidationRequest(UUID(int=90), tuple(submissions), {}), models


@pytest.fixture
def batch(monkeypatch, draft):
    session, request, models = prepare_sources(monkeypatch, (draft,))
    result = validate_financial_results((draft[0],))
    return session, request, result, models


def test_maps_runs_drafts_and_exact_relationships(batch):
    session, request, result, _ = batch
    prepared = validation._prepare(session, request, result)
    assert prepared.run["status"] == result.status
    assert prepared.run["started_at"] is prepared.run["finished_at"] is None
    assert prepared.run["metrics"]["approved"] == 0
    assert prepared.run["stages"][0]["name"] == "source_integrity"
    assert prepared.run["policy_manifest"]["components"]["approval_readiness"]["policy_version"] == "financial-review-v1"
    assert prepared.run["effective_evidence"]["documents"][0]["currency_units"]["selection"] == "automatic"
    observations = [row for row in prepared.results if row["family"] == "observation"]
    assert len(observations) == len(prepared.producers) == 4
    assert observations[0]["payload"]["comparative_input"]["observation"]["value"]["reported_amount"] == "12.3400"
    assert {row["reporting_company_id"] for row in observations} == {None}
    assert [row["result_no"] for row in prepared.results] == list(range(1, len(prepared.results) + 1))
    by_number = {row["result_no"]: row for row in observations}
    for result_no, role, ordinal, basis in prepared.participants:
        assert basis.extraction_run_id == 61 and basis.input_ordinal == 1
        assert basis.cell_id == by_number[basis.result_no]["cell_id"]
        if role == "evaluated":
            assert ordinal == 1 and result_no == basis.result_no
    checks = observations[0]["payload"]["review"]["validation"]["checks"]
    assert {item["outcome"] for item in checks} <= {"passed", "failed", "unresolved", "not_applicable", "not_evaluated"}
    reconciliations = [row for row in prepared.results if row["family"] == "reconciliation"]
    assert [row["outcome"] for row in reconciliations] == [finding.outcome for finding in result.reconciliations]
    for row, original in zip(reconciliations, result.reconciliations, strict=True):
        assert row["payload"]["inputs"] == [validation._payload(term) for term in original.inputs]
        assert Counter(role for number, role, _, _ in prepared.participants if number == row["result_no"])["participant"] == len(original.participants)


@pytest.mark.parametrize("defect", ["missing", "duplicate", "cross-cell", "snapshot", "unordered"])
def test_rejects_bad_producer_or_upstream(batch, defect):
    session, request, result, models = batch
    first, second, *rest = result.observations
    if defect == "missing":
        result = replace(result, observations=(replace(first, review=None), second, *rest))
    elif defect == "duplicate":
        result = replace(result, observations=(first, first, *rest))
    elif defect == "cross-cell":
        result = replace(result, observations=(replace(first, review=second.review), second, *rest))
    elif defect == "snapshot":
        models[FinancialExtractionRun, 61].financial_snapshot = {"records": []}
    else:
        request = replace(request, inputs=())
    with pytest.raises(validation.ValidationPersistenceError):
        validation.ValidationRepository(session).stage(request, result)
    session.execute.assert_not_called()


def test_duplicate_content_rejection_keeps_input_order(monkeypatch, draft, pdf):
    source, graph = sealed_fixture(pdf, run_id=17)
    other = extract_from_ingestion(source, ingestion_run_id=17)
    other_request = replace(draft[1], ingestion_run_id=17, persistence_key=UUID(int=33))
    session, request, _ = prepare_sources(monkeypatch, (draft, (other, other_request, graph)))
    result = validate_financial_results((draft[0], other))
    repository = validation.ValidationRepository(session)
    with pytest.raises(validation.ValidationPersistenceError, match="disposition"):
        repository.stage(request, result)
    request = replace(request, inputs=tuple(replace(item, disposition="integrity_rejected") for item in request.inputs))
    prepared = validation._prepare(session, request, result)
    assert [(row["input_ordinal"], row["extraction_run_id"], row["accepted_content_sha256"])
            for row in prepared.inputs] == [(1, 61, None), (2, 62, None)]
    assert not (prepared.results or prepared.producers or prepared.participants)


def test_distinct_extractions_keep_order_and_cannot_swap(monkeypatch, draft, pdf, tmp_path):
    other_pdf = tmp_path / "second.pdf"
    other_pdf.write_bytes(pdf.read_bytes() + b"\n% second synthetic source\n")
    source, graph = sealed_fixture(other_pdf, run_id=17)
    other = extract_from_ingestion(source, ingestion_run_id=17)
    other_request = replace(draft[1], ingestion_run_id=17, persistence_key=UUID(int=33))
    session, request, _ = prepare_sources(monkeypatch, (draft, (other, other_request, graph)))
    result = validate_financial_results((draft[0], other))
    prepared = validation._prepare(session, request, result)
    assert {(basis.input_ordinal, basis.extraction_run_id) for basis in prepared.producers} == {(1, 61), (2, 62)}
    assert len({row["accepted_content_sha256"] for row in prepared.inputs}) == 2
    with pytest.raises(extraction.FinancialSnapshotError, match="selected verified ingestion source"):
        validation._prepare(session, replace(request, inputs=request.inputs[::-1]), result)


def test_fingerprints_keep_empty_override_and_capture_timing_distinct(batch):
    session, request, result, _ = batch
    prepared = validation._prepare(session, request, result)
    assert prepared == validation._prepare(session, request, result)
    changed_time = replace(result, metrics=replace(result.metrics, total_seconds=result.metrics.total_seconds + 1))
    later = validation._prepare(session, request, changed_time)
    assert later.run["request_fingerprint"] == prepared.run["request_fingerprint"]
    assert later.fingerprint != prepared.fingerprint
    explicit = validate_financial_results(result.documents, evidence=ValidationInputs(layouts=()))
    assert validation._prepare(session, request, explicit).run["request_fingerprint"] != prepared.run["request_fingerprint"]


def test_staging_flushes_in_dependency_order_and_exactly_replays(batch):
    session, request, result, _ = batch
    prepared = validation._prepare(session, request, result)
    session.execute.return_value.scalar_one_or_none.return_value = 50
    repository = validation.ValidationRepository(session)
    receipt = repository.stage(request, result)
    assert receipt.id == 50 and receipt.disposition == "created"
    assert receipt.snapshot_fingerprint == prepared.fingerprint
    assert all(item.validation_run_id == 50 for item in (*receipt.producers, *receipt.participants))
    assert all(item.as_values()["financial_record_id"] is None for item in receipt.participants)
    assert isinstance(session.add_all.call_args.args[0][0], ValidationRunInput)
    assert all(isinstance(call.args[0], ValidationResult) for call in session.add.call_args_list)
    assert session.flush.call_count == 2
    session.commit.assert_not_called()
    session.rollback.assert_not_called()

    session.execute.return_value.scalar_one_or_none.return_value = None
    session.scalar.return_value = ValidationRun(id=50, **prepared.run)
    session.scalars.side_effect = [
        [ValidationRunInput(validation_run_id=50, **row) for row in prepared.inputs],
        [ValidationResult(validation_run_id=50, **row) for row in prepared.results],
    ]
    assert repository.stage(request, result) == replace(receipt, disposition="reused")
    with pytest.raises(validation.ValidationPersistenceConflict):
        repository.stage(replace(request, configuration={"changed": True}), result)
    session.commit.assert_not_called()


def test_transaction_and_diagnostic_boundaries(batch):
    session, request, result, _ = batch
    repository = validation.ValidationRepository(session)
    session.in_transaction.return_value = False
    with pytest.raises(validation.ValidationPersistenceError, match="caller-owned"):
        repository.stage(request, result)
    session.in_transaction.return_value = True
    malicious = replace(request.inputs[0], source_locator="https://user:do-not-echo@example.test/report")
    with pytest.raises(validation.ValidationPersistenceError, match="upstream") as error:
        repository.stage(replace(request, inputs=(malicious,)), result)
    assert "do-not-echo" not in str(error.value)
    session.execute.assert_not_called()

    session.execute.return_value.scalar_one_or_none.return_value = 50
    session.flush.side_effect = OperationalError(None, None, RuntimeError("private driver details"))
    from src.database.connection import DatabaseSessionError, transaction
    session.__enter__.return_value = session
    session.begin.return_value.__exit__.return_value = False
    with pytest.raises(DatabaseSessionError) as error, transaction(lambda: session):
        repository.stage(request, result)
    assert "private driver details" not in str(error.value)
    assert session.begin.return_value.__exit__.call_args.args[0] is OperationalError
    session.commit.assert_not_called()


def test_preserves_check_statuses_and_redacts_upstream_diagnostics(batch):
    session, request, result, _ = batch
    first, *others = result.observations
    outcomes = ("passed", "failed", "unresolved", "not_applicable", "not_evaluated")
    checks = first.review.validation.checks
    altered = tuple(replace(check, outcome=outcome) for check, outcome in zip(checks[:5], outcomes, strict=True))
    review = replace(first.review, validation=replace(first.review.validation, checks=altered + checks[5:]))
    missing = validation.ValidationSubmission("reports/unavailable.pdf", None, "unavailable", ("input_unavailable",))
    request = replace(request, inputs=(missing, *request.inputs))
    result = replace(
        result, observations=(replace(first, review=review), *others),
        errors=(PipelineError("financial_extraction", "OSError", "private driver error", "private locator"),),
        metrics=replace(result.metrics, documents_received=2),
    )
    prepared = validation._prepare(session, request, result)
    payload = prepared.results[0]["payload"]["review"]
    assert tuple(item["outcome"] for item in payload["validation"]["checks"][:5]) == outcomes
    assert prepared.results[0]["input_ordinal"] == 2
    assert prepared.inputs[0]["diagnostics"] == ["input_unavailable"]
    assert prepared.inputs[0]["accepted_content_sha256"] is None
    assert prepared.run["errors"][0]["exception_type"] == "OSError"
    assert "private" not in str(prepared.run["errors"])


def test_partial_pipeline_keeps_observation_without_a_producer(batch):
    session, request, result, _ = batch
    stages = tuple(replace(item, status="failed", reason="execution_error")
                   if item.name == "approval_readiness" else item for item in result.stages)
    result = replace(result, status="partial", stages=stages,
                     metrics=replace(result.metrics, observations_reviewed=0),
                     observations=tuple(replace(item, review=None) for item in result.observations))
    prepared = validation._prepare(session, request, result)
    assert not prepared.producers
    assert all(row["outcome"] is None for row in prepared.results if row["family"] == "observation")
    assert sum(role == "evaluated" for _, role, _, _ in prepared.participants) == len(result.observations)


def test_fiscal_column_evidence_survives_ingestion_run_identity(draft):
    persisted, _, graph = draft
    unlinked = extract_from_ingestion(persisted.ingestion)
    baseline = validate_financial_results((unlinked,))
    scoped = validate_financial_results((persisted,))
    assert baseline.metrics.verified_periods > 0
    assert scoped.metrics.verified_periods == baseline.metrics.verified_periods
    for original, current in zip(baseline.observations, scoped.observations, strict=True):
        assert current.target.ingestion_run_id == graph.run.id
        assert replace(current.fiscal_period, target=original.target) == original.fiscal_period
