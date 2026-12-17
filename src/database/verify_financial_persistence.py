"""Exercise financial evidence and version lineage in the existing rollback-only sandbox."""

from collections import Counter
from contextlib import ExitStack
from dataclasses import replace
from io import BytesIO
from pathlib import Path
import json
import sys
from uuid import uuid4

from sqlalchemy import event, update
from sqlalchemy.orm import sessionmaker

from notebooks.evaluate_validation_pipeline import benchmark_inputs
from src.database.financial_graph import (
    MaterializationIntent, capture_extraction, capture_validation, persist_extraction, persist_financial_graph,
    reconcile_financial_graph, retrieve_extraction, retrieve_financial_graph,
)
from src.database.financial_persistence import FinancialExtractionRequest
from src.database.financial_records import FinancialRecordRepository
from src.database.document_registration import register_document
from src.database.ingestion_runs import _values
from src.database.integrity_fixtures import Rejection
from src.database.migration_sandbox import SandboxError, load_migration_sandbox
from src.database.models import FinancialRecord
from src.database.models.validation import ValidationResultRecord
from src.database.validation_persistence import ValidationPersistenceError, ValidationRequest, ValidationSubmission
from src.database.verify_document_lifecycle import _run_rollback
from src.database.verify_document_registration import (
    VerificationError, _AuthorizationParser, _check_target, _fixture_storage, _require,
)
from src.database.verify_ingestion_persistence import (
    _capture, _compare_baseline, _compare_graph, _read_report_inputs, _roundtrip, _synthetic_pdf, _table_counts,
    _verify_baseline_counts,
)
from src.database.verify_integrity import verify_rejection
from src.database.verify_storage_integrity import _verify_artifacts
from src.financial.record_extractor import CellIdentity
from src.financial.validation.currency_units import observation_target
from src.financial.validation.pipeline import DocumentEvidence, ValidationInputs

_ROOT = Path(__file__).resolve().parents[2]
_BUILD = "task-7.7.5-fixture"
_MODE = {"validation_runs": 1, "validation_run_inputs": 2, "validation_results": 875,
         "validation_result_records": 1779}
_SYNTHETIC_INVENTORY = {
    "documents": 1, "ingestion_runs": 1, "run_pages": 1, "statement_sets": 1, "statements": 1,
    "statement_detections": 1, "table_blocks": 1, "table_rows": 2, "table_columns": 3, "table_cells": 6,
    "financial_extraction_runs": 2, "validation_runs": 3, "validation_run_inputs": 3,
    "validation_results": 57, "validation_result_records": 54, "financial_records": 2,
}


def _saved(path):
    _require(path.is_file(), "An expected saved financial or validation baseline is unavailable.")
    return json.loads(path.read_text(encoding="utf-8"))


def _source(submitted, locator, options, retained, *, baseline=None):
    document = register_document(submitted, **options).document
    retained[document.managed.key] = document.managed.identity
    ingestion = _capture(document.id, options, locator=locator)
    _require(ingestion._managed is not None, "Protected fixture ingestion could not read its managed PDF.")
    if baseline is not None:
        _require(document.managed.identity.sha256_hex == baseline["document_id"],
                 "Managed report content differs from the approved baseline.")
        _compare_baseline(ingestion, baseline)
    _, stored = _roundtrip(ingestion, options, cross_check=False)
    _compare_graph(ingestion, stored)
    assembled = capture_extraction(ingestion._managed.ingestion, stored)
    factory = options["session_factory"]
    request = FinancialExtractionRequest(uuid4(), stored.run.id, locator, _BUILD, _BUILD, {})
    receipt = persist_extraction(request, assembled, session_factory=factory)
    extraction = retrieve_extraction(receipt.id, session_factory=factory)
    _require(receipt.disposition == "created" and extraction is not None
             and extraction.ingestion_run_id == stored.run.id and extraction.financial_snapshot is not None,
             "The immutable extraction snapshot did not round-trip.")
    with factory() as session:
        drafts = FinancialRecordRepository(session).project_initial(extraction.id)
    _require({item.cell_id for item in drafts.values()} == set(receipt.draft_cells.values()),
             "Verified draft projection differs from the extraction receipt.")
    return document, stored, assembled, extraction, drafts


def _validation(sources, mode, evidence=None):
    request = ValidationRequest(uuid4(), tuple(
        ValidationSubmission(extraction.source_locator, extraction.id, "accepted")
        for _, _, _, extraction, _ in sources
    ), {"verification_mode": mode}, build_id=_BUILD)
    return capture_validation(request, tuple(item[2] for item in sources), evidence=evidence)


def _with_intents(capture, intents):
    return replace(capture, intents=tuple(intents), method_version=_BUILD,
                   actor_ref="fixture-operator", change_reason="Explicit disposable verification fixture")


def _assign_all(capture, sources, heads):
    return _with_intents(capture, (
        MaterializationIntent(ordinal, item.cell_id, heads.get(item.cell_id))
        for ordinal, source in enumerate(sources, 1) for item in source[4].values()
    ))


def _verify_graph(graph, factory):
    read = {"session_factory": factory}
    for item in (retrieve_financial_graph(graph.run.id, **read),
                 reconcile_financial_graph(graph.identity, **read)):
        _require(item is not None and item.identity == graph.identity and
                 [(m.producer, m.record.id, m.disposition) for m in item.materializations]
                 == [(m.producer, m.record.id, m.disposition) for m in graph.materializations],
                 "Complete graph retrieval did not preserve sealed identities.")
    _require(all(row.financial_record_id is None for row in graph.participants),
             "A draft participant unexpectedly references a materialized version.")
    for item in graph.materializations:
        record = item.record
        _require(record.review_status == "needs_review" and record.reporting_company_id is None,
                 "A financial fixture received unintended review or company authority.")
        if item.disposition == "created":
            producer = item.producer
            _require((record.validation_run_id, record.validation_input_ordinal, record.extraction_run_id,
                      record.cell_id, record.producing_result_no) ==
                     (graph.run.id, producer.input_ordinal, producer.extraction_run_id,
                      producer.cell_id, producer.result_no), "Materialized record cites the wrong producer.")


def _replay(capture, graph, connection, factory):
    counts = _table_counts(connection)
    repeated = persist_financial_graph(capture, session_factory=factory)
    _require(repeated.disposition == "reused" and repeated.identity == graph.identity
             and [(item.record.id, item.disposition) for item in repeated.materializations]
             == [(item.record.id, item.disposition) for item in graph.materializations]
             and _table_counts(connection) == counts, "Exact replay changed the sealed operation or fixture counts.")


def _reject_producers(connection, record, other_cell, other_extraction):
    table = FinancialRecord.__table__
    cases = (
        ("different extraction", {"extraction_run_id": other_extraction}, "fk_financial_records_producer_input"),
        ("different input ordinal", {"validation_input_ordinal": 999},
         ("fk_financial_records_producer_input", "fk_financial_records_producer_result")),
        ("different result", {"producing_result_no": 999}, "fk_financial_records_producer_result"),
        ("different source cell", {"cell_id": other_cell}, "fk_financial_records_producer_result"),
    )
    for label, values, constraints in cases:
        statement = update(table).where(table.c.id == record.id).values(**values)
        verify_rejection(connection, Rejection(label, statement, "23503", constraints))


def _expect_failure(capture, factory, *, message):
    try:
        persist_financial_graph(capture, session_factory=factory)
    except ValidationPersistenceError as error:
        _require(str(error) == message, "The attempted financial write failed at an unexpected boundary.")
    else:
        raise VerificationError("The attempted financial write unexpectedly succeeded.")


def _late_failure(connection, factory, capture, earlier):
    injected = False

    def invalidate(session, _context, _instances):
        nonlocal injected
        for row in session.new:
            if isinstance(row, ValidationResultRecord):
                row.ordinal = 0
                injected = True
                return

    before = _table_counts(connection)
    event.listen(factory, "before_flush", invalidate)
    try:
        _expect_failure(capture, factory, message="The financial graph transaction failed before finalization.")
    finally:
        event.remove(factory, "before_flush", invalidate)
    _require(injected and _table_counts(connection) == before
             and retrieve_financial_graph(capture.request.persistence_key, session_factory=factory) is None
             and reconcile_financial_graph(earlier.identity, session_factory=factory) is not None,
             "The late participant failure did not preserve the prior graph and roll back all new rows.")


def _synthetic_cells(capture, drafts):
    by_target = {}
    for record in capture.result.documents[0].financial.records:
        observation = record.observation
        source = observation.source
        identity = CellIdentity(source.document_id, source.statement_set_key, source.statement_id,
                                observation.statement_type, source.block_id, source.row_id,
                                source.cell.column_id, source.page_number)
        by_target[observation_target(observation)] = drafts[identity].cell_id
    candidates = [by_target[row.target] for row in capture.result.observations
                  if row.review is not None and row.review.interpretation.value.normalized_amount is not None]
    _require(bool(candidates) and len(by_target) == 4, "Synthetic fixture lacks the intended normalized source cell.")
    cell = min(candidates)
    return cell, min(set(by_target.values()) - {cell})


def _synthetic(connection, storage, retained):
    factory = sessionmaker(bind=connection, join_transaction_mode="create_savepoint")
    options = {"session_factory": factory, "storage": storage}
    source = _source(BytesIO(_synthetic_pdf()), "synthetic/financial.pdf", options, retained)
    alternate = persist_extraction(
        FinancialExtractionRequest(uuid4(), source[1].run.id, "synthetic/financial.pdf", _BUILD, _BUILD, {}),
        source[2], session_factory=factory,
    )
    evaluation = _validation((source,), "synthetic-runtime")
    cell, other = _synthetic_cells(evaluation, source[4])
    initial = MaterializationIntent(1, cell, None)
    first = _with_intents(evaluation, (initial,))
    original = persist_financial_graph(first, session_factory=factory)
    _verify_graph(original, factory)
    _require(len(original.materializations) == 1, "Synthetic initial version is missing.")
    head = original.materializations[0].record
    _require(head.version_no == 1 and head.supersedes_id is None and head.normalized_amount is not None,
             "Synthetic initial version lacks source-supported normalization.")
    _reject_producers(connection, head, other, alternate.id)
    _replay(first, original, connection, factory)
    expected = replace(initial, expected_head_id=head.id)
    matched = replace(first, request=replace(first.request, persistence_key=uuid4()), intents=(expected,))
    reused = persist_financial_graph(matched, session_factory=factory)
    _verify_graph(reused, factory)
    _require(reused.run.id != original.run.id and [(item.record.id, item.disposition)
                                                  for item in reused.materializations] == [(head.id, "reused")],
             "A separate matching validation did not reuse the existing version.")
    # Deliberately make the automatic unit declarations unavailable in a new real evaluation.
    evidence = ValidationInputs(documents={source[2].document_id: DocumentEvidence(currency_units=())})
    changed = _with_intents(_validation((source,), "synthetic-empty-unit-override", evidence),
                            (replace(expected, allow_append=True),))
    appended = persist_financial_graph(changed, session_factory=factory)
    _verify_graph(appended, factory)
    _require(len(appended.materializations) == 1, "Changed validation did not return one version.")
    successor = appended.materializations[0].record
    _require(successor.version_no == 2 and successor.supersedes_id == head.id
             and successor.reported_amount == head.reported_amount and successor.normalized_amount is None,
             "The explicit change did not append the intended unresolved interpretation.")
    stale = replace(changed, request=replace(changed.request, persistence_key=uuid4()))
    _expect_failure(stale, factory, message="The expected financial head is stale.")
    _require(retrieve_financial_graph(stale.request.persistence_key, session_factory=factory) is None,
             "The stale predecessor attempt left validation evidence.")
    _replay(first, original, connection, factory)
    failure = replace(first, request=replace(first.request, persistence_key=uuid4()),
                      intents=(MaterializationIntent(1, other, None),))
    _late_failure(connection, factory, failure, original)
    _require(_values(retrieve_extraction(source[3].id, session_factory=factory)) == _values(source[3]),
             "A late financial failure changed the immutable extraction snapshot.")
    with factory() as session:
        records = FinancialRecordRepository(session)
        history = records.history_for_cell(cell)
        _require([_values(row) for row in history] == [_values(head), _values(successor)]
                 and _values(records.get_by_id(head.id)) == _values(head),
                 "Synthetic financial history was changed or reordered.")
    _require(_table_counts(connection) == _SYNTHETIC_INVENTORY,
             "Synthetic financial table inventory differs from the verified graphs.")
    return factory, original, appended


def _without_run_ids(value, findings):
    if isinstance(value, dict):
        return {key: _without_run_ids(item, findings) for key, item in value.items()
                if key not in {"ingestion_run_id", "run_id"}}
    if isinstance(value, list):
        return [_without_run_ids(item, findings) for item in value]
    return findings.get(value, value) if isinstance(value, str) else value


def _saved_validation(graph, saved):
    by_family = {}
    for row in graph.results:
        by_family.setdefault(row.family, []).append(row.payload)
    expected = saved["comparatives"]
    pairs = [pair for group in expected["groups"] for pair in group["comparisons"]]
    def context(row):
        return row["rule_id"], json.dumps(_without_run_ids(row["context"], {}), sort_keys=True)

    stored_equations = sorted(by_family["reconciliation"], key=context)
    equations = sorted(saved["reconciliations"], key=context)
    expected_reclasses = {tuple(item["groups"]): item for item in expected["reclassifications"]}
    reclasses = sorted(by_family["reclassification"], key=lambda item: item["groups"])
    ordered_reclasses = [expected_reclasses[tuple(item["groups"])] for item in reclasses]
    match = dict(
        (current["finding_id"], prior["finding_id"])
        for actual, archived in ((by_family["comparative_pair"], pairs), (stored_equations, equations),
                                 (reclasses, ordered_reclasses))
        for current, prior in zip(actual, archived, strict=True)
    )
    reclasses = [{**row, "comparisons": sorted(match[pair] for pair in row["comparisons"])} for row in reclasses]
    observations = [{key: value for key, value in item.items() if key != "comparative_input"}
                    for item in by_family["observation"]]
    for actual, archived in (
        (observations, saved["observations"]), (by_family["entity"], saved["entities"]),
        (by_family["comparative_group"], [{k: v for k, v in row.items() if k != "comparisons"}
                                          for row in expected["groups"]]),
        (by_family["comparative_pair"], pairs), (reclasses, ordered_reclasses),
        (by_family["comparative_withheld"], expected["withheld"]), (stored_equations, equations),
    ):
        _require(_without_run_ids(actual, match) == _without_run_ids(archived, {}),
                 "A stored validation result family differs from saved evidence.")
    roles = Counter(row.role for row in graph.participants)
    _require((roles["participant"], roles["operand"], roles["reported"]) == (180, 138, 39)
             and len(stored_equations) == 60, "Reconciliation coverage differs from its saved participant inventory.")


def _mode_counts(graph):
    _require((len(graph.inputs), len(graph.results), len(graph.producers), len(graph.participants),
              len(graph.materializations)) == (2, 875, 404, 1779, 404),
             "A Mold-Tek validation mode differs from its expected graph inventory.")
    metrics = graph.run.metrics
    _require((metrics["observations"], metrics["normalized"], metrics["verified_periods"],
              metrics["comparative_discrepancies"], metrics["approved"]) == (404, 404, 385, 4, 0)
             and sum(row.family == "reclassification" for row in graph.results) == 2,
             "A Mold-Tek validation mode differs from its expected metric baseline.")
    projections = [item.record for item in graph.materializations]
    _require(Counter((row.normalized_unit, row.unit_multiplier) for row in projections)
             == {("INR", 100000): 396, ("INR/share", 1): 8}
             and sum(row.fiscal_status != "verified" for row in projections) == 19
             and all(row.version_no == 1 and row.supersedes_id is None for row in projections),
             "A Mold-Tek financial projection differs from the expected interpretation inventory.")


def _moldtek_inventory(totals):
    return {
        "documents": 2, "ingestion_runs": 2, "run_pages": totals.pages, "statement_sets": totals.sets,
        "statements": totals.statements, "statement_detections": totals.detections, "table_blocks": totals.blocks,
        "table_rows": totals.rows, "table_columns": totals.columns, "table_cells": totals.cells,
        "financial_extraction_runs": 2, "financial_records": 404,
        **{table: 2 * count for table, count in _MODE.items()},
    }


def _eligibility_summary(totals):
    _require(totals.eligible + totals.ineligible == totals.value_slots
             and totals.value_slots + totals.label_and_note == totals.cells,
             "Mold-Tek eligibility categories do not add up to the total cells.")
    return (f"{totals.cells} cells ({totals.value_slots} value slots: {totals.eligible} eligible, "
            f"{totals.ineligible} ineligible; {totals.label_and_note} label and note cells)")


def _moldtek(connection, storage, reports, retained):
    factory = sessionmaker(bind=connection, join_transaction_mode="create_savepoint")
    options = {"session_factory": factory, "storage": storage}
    sources = []
    for ordinal, (path, baseline) in enumerate(reports, 1):
        with path.open("rb") as submitted:
            source = _source(submitted, f"public-report/{ordinal}", options, retained, baseline=baseline)
        identifier = baseline["document_id"][:12]
        archived = _saved(_ROOT / "data/processed/financial" / f"{path.stem}-{identifier}.json")
        _require(_without_run_ids(source[2].to_dict()["financial"], {}) ==
                 _without_run_ids(archived["financial"], {}), "Financial snapshot differs from the saved drafts.")
        sources.append(source)
    totals = _verify_baseline_counts([source[1] for source in sources], [baseline for _, baseline in reports])
    summary = [source[3].financial_snapshot["summary"] for source in sources]
    _require(tuple(sum(row[key] for row in summary) for key in ("assembled", "excluded", "assembly_failures"))
             == (404, 614, 0), "Mold-Tek immutable extraction coverage differs from baseline.")
    runtime = _assign_all(_validation(sources, "runtime"), sources, {})
    first = persist_financial_graph(runtime, session_factory=factory)
    _verify_graph(first, factory)
    _mode_counts(first)
    _saved_validation(first, _saved(_ROOT / "data/processed/validation/runtime.json"))
    _replay(runtime, first, connection, factory)
    heads = {item.record.cell_id: item.record.id for item in first.materializations}
    _require(len(heads) == 404 and all(item.disposition == "created" for item in first.materializations),
             "Runtime failed to create one initial interpretation per source cell.")
    annotations = _saved(_ROOT / "data/processed/financial-ground-truth.json")["annotations"]
    with ExitStack() as protected:
        documents = tuple(replace(source[2], source_path=protected.enter_context(storage.resolve(source[0].managed)))
                          for source in sources)
        evidence = benchmark_inputs(replace(runtime.result, documents=documents), annotations)
    benchmark = _assign_all(_validation(sources, "benchmark", evidence), sources, heads)
    second = persist_financial_graph(benchmark, session_factory=factory)
    _verify_graph(second, factory)
    _mode_counts(second)
    _saved_validation(second, _saved(_ROOT / "data/processed/validation/benchmark.json"))
    _require(first.run.id != second.run.id and len(second.materializations) == len(heads)
             and all(item.disposition == "reused" and heads[item.record.cell_id] == item.record.id
                     for item in second.materializations), "Benchmark did not reuse the exact runtime record IDs.")
    _replay(benchmark, second, connection, factory)
    _require(_table_counts(connection) == _moldtek_inventory(totals),
             "Combined financial fixture table inventory differs from the expected two-mode inventory.")
    print(f"Mold-Tek source inventory: {totals.pages} pages, {totals.statements} statements, "
          f"{totals.blocks} blocks and {_eligibility_summary(totals)}.")
    print("Mold-Tek financial inventory: 404 drafts, 614 exclusions, zero assembly failures; "
          "875 results and 1779 participant rows per mode; 404 version-1 records created and reused.")
    return factory, sources, first, second


def main(argv=None):
    parser = _AuthorizationParser(description=__doc__, allow_abbrev=False)
    parser.add_argument("--allow-rollback-fixture-writes", action="store_true", required=True)
    parser.add_argument("--allow-moldtek-report-registration", action="store_true")
    parser.add_argument("--verify-queries", action="store_true",
                        help="Check public financial reads and capture representative PostgreSQL plans.")
    args = parser.parse_args(argv)
    try:
        sandbox = load_migration_sandbox()
        _check_target(sandbox, committed=False)
        reports = _read_report_inputs() if args.allow_moldtek_report_registration else None
        root, storage = _fixture_storage()
        failure = None

        def exercise(connection, adapter):
            nonlocal failure
            retained = {}
            try:
                if args.verify_queries:
                    from src.database.verify_financial_queries import exercise_queries

                    exercise_queries(connection, adapter, retained, reports)
                elif reports is None:
                    _synthetic(connection, adapter, retained)
                else:
                    _moldtek(connection, adapter, reports, retained)
            except Exception as error:
                failure = error
            return retained

        _run_rollback(sandbox, root, storage, exercise,
                      lambda path, adapter, expected: _verify_artifacts(path, adapter, expected, empty_staging=True))
        if failure is not None:
            raise failure
    except (VerificationError, SandboxError) as error:
        print(f"Financial verification failed. {error}", file=sys.stderr)
        return 1
    except Exception:
        print("Financial verification stopped during source, sandbox or database work.", file=sys.stderr)
        return 1
    mode = "Mold-Tek runtime and benchmark" if reports is not None else "synthetic lineage, replay, append and late rollback"
    print(f"Verified {mode}. Fixtures rolled back. Revision 003 is unchanged and all 18 application tables are empty. "
          "Retained managed PDFs verified.")
    if args.verify_queries:
        print("Public financial query verification and representative query-plan capture passed.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
