"""Exercise public financial reads and capture plans inside admitted rollback fixtures."""

from collections import Counter
from dataclasses import asdict
from decimal import Decimal
import json

from sqlalchemy import event

from src.database.financial_evidence import (
    FindingCursor, FindingFilters, get_financial_source, get_validation_producer, query_validation_findings,
)
from src.database.financial_queries import (
    FinancialFilters, PeriodFilter, get_current_financial_record, get_financial_record,
    query_financial_history, query_financial_records,
)
from src.database.ingestion_runs import _values
from src.database.verify_document_registration import _require
from src.database.verify_financial_persistence import _moldtek, _synthetic, _table_counts

_EXPLAIN = "EXPLAIN (ANALYZE, BUFFERS, FORMAT JSON) "


def _walk(fetch, key, cursor_for):
    """Check each continuation and reject duplicate, out-of-order or stalled pages."""
    result = []
    cursor = None
    previous = None
    while True:
        items, continuation = fetch(cursor)
        for item in items:
            current = key(item)
            _require(previous is None or current > previous, "Pagination returned duplicate or out-of-order identities.")
            previous = current
            result.append(item)
        if continuation is None:
            return result
        _require(bool(items) and continuation == cursor_for(items[-1]) and continuation != cursor,
                 "Pagination returned an invalid continuation.")
        cursor = continuation


def _financial_pages(factory, filters=FinancialFilters(), *, limit=73):
    def fetch(cursor):
        page = query_financial_records(session_factory=factory, filters=filters, limit=limit, after_id=cursor)
        return page.items, page.next_after_id

    return _walk(fetch, lambda item: item.record.id, lambda item: item.record.id)


def _finding_pages(factory, run_id):
    def key(item):
        return item.result.validation_run_id, item.result.result_no

    def fetch(cursor):
        page = query_validation_findings(session_factory=factory, filters=FindingFilters(validation_run_id=run_id),
                                         limit=61, after=cursor)
        return page.items, page.next_cursor

    return _walk(fetch, key, lambda item: FindingCursor(*key(item)))


def _assert_record(actual, expected):
    _require(actual is not None and _values(actual.record) == _values(expected),
             "A financial query returned missing or different record evidence.")
    for field in ("reported_amount", "normalized_amount", "unit_multiplier"):
        recorded = getattr(actual.record, field)
        captured = getattr(expected, field)
        _require(recorded is None if captured is None else isinstance(recorded, Decimal)
                 and recorded.as_tuple() == captured.as_tuple(),
                 "A financial query changed stored Decimal precision.")


def _assert_inventory(items, expected):
    _require([item.record.id for item in items] == sorted(expected),
             "Financial query identities differ from the expected inventory.")
    for item in items:
        _assert_record(item, expected[item.record.id])
        _require(item.record.review_status == "needs_review" and item.record.reporting_company_id is None,
                 "Financial retrieval implied approval or reviewed company binding.")


def _profile(connection, labels, run):
    """Explain the exact parameterized SELECTs issued by a representative public read."""
    selected = []

    def observe(_connection, _cursor, sql, parameters, context, executemany):
        compiled = getattr(context, "compiled", None)
        if compiled is not None and getattr(compiled.statement, "is_select", False):
            _require(not executemany and sql.lstrip().upper().startswith("SELECT "),
                     "Query profiling requires a single SELECT statement.")
            selected.append((sql, parameters))

    event.listen(connection, "before_cursor_execute", observe)
    try:
        result = run()
    finally:
        event.remove(connection, "before_cursor_execute", observe)
    _require(len(selected) == len(labels), "A profiled public read issued an unexpected number of SELECTs.")
    for label, (sql, parameters) in zip(labels, selected, strict=True):
        plan = connection.exec_driver_sql(_EXPLAIN + sql, parameters).scalar_one()
        print("QUERY PLAN " + json.dumps(_plan_summary(label, plan), sort_keys=True))
    return result


def _plan_summary(label, value):
    """Retain measurements and operators without SQL text, filters or bound values."""
    if isinstance(value, str):
        value = json.loads(value)
    entry = value[0]
    fields = (
        "Node Type", "Relation Name", "Index Name", "Join Type", "Strategy",
        "Plan Rows", "Actual Rows", "Actual Loops", "Actual Startup Time", "Actual Total Time",
        "Sort Method", "Sort Space Used", "Sort Space Type", "Rows Removed by Filter",
        "Rows Removed by Join Filter",
    )

    def metrics(node):
        return {key: node[key] for key in fields if key in node} | {
            key: item for key, item in node.items() if key.endswith(" Blocks")
        }

    def operator(node):
        summary = metrics(node)
        if "Plans" in node:
            summary["Plans"] = [operator(child) for child in node["Plans"]]
        return summary

    return {
        "label": label, "planning_ms": entry["Planning Time"], "execution_ms": entry["Execution Time"],
        "planning_buffers": metrics(entry.get("Planning", {})), "plan": operator(entry["Plan"]),
    }


def _check_producer(producer, graph, record, citation):
    result = graph.results[record.producing_result_no - 1]
    input_row = graph.inputs[record.validation_input_ordinal - 1]
    _require(producer is not None and citation is not None and producer.financial_record_id == record.id
             and producer.version_no == record.version_no and producer.validation_key == graph.run.persistence_key
             and producer.build_id == graph.run.build_id and producer.policy_manifest == graph.run.policy_manifest
             and _values(producer.input) == _values(input_row)
             and _values(producer.observation) == _values(result)
             and producer.source_cell == citation.cell_identity,
             "The public producer read differs from the original pinned validation evidence.")


def _check_citation(item, source, record):
    registered, graph, _, extraction, _ = source
    _require(item is not None, "A materialized record has no source citation.")
    citation = item.citation
    cell = next(cell for cell in graph.cells if cell.id == record.cell_id)
    _require(_values(item.record) == _values(record)
             and citation.financial_record_id == record.id and citation.version_no == record.version_no
             and citation.document_id == registered.id and citation.sha256 == registered.managed.identity.sha256_hex
             and citation.byte_length == registered.managed.identity.byte_length
             and citation.ingestion_run_id == graph.run.id and citation.extraction_run_id == extraction.id
             and citation.cell_id == record.cell_id and graph.table_ids.cells.get(item.cell_identity) == citation.cell_id
             and citation.pdf_page_number == item.cell_identity.page_number and citation.printed_page_number is None
             and citation.cell_bbox == (tuple(cell.bbox) if cell.bbox is not None else None)
             and _values(item.cell) == _values(cell) and item.page_text is None
             and not ({"path", "storage_key", "url"} & asdict(citation).keys()),
             "A public source citation differs from the captured source evidence.")


def _check_findings(factory, graph):
    findings = _finding_pages(factory, graph.run.id)
    expected = sorted(graph.results, key=lambda row: row.result_no)
    _require(len(findings) == len(expected) == 875 and
             [_values(item.result) for item in findings] == [_values(row) for row in expected],
             "Finding pagination did not preserve the complete validation evidence.")
    inputs = {row.input_ordinal: row.extraction_run_id for row in graph.inputs}
    inventory = Counter(
        (item.result.result_no, participant.role, participant.ordinal, participant.input_ordinal,
         participant.extraction_run_id, participant.cell_id, participant.basis_result_no, participant.financial_record_id)
        for item in findings for participant in item.participants
    )
    known = Counter(
        (row.result_no, row.role, row.ordinal, row.input_ordinal, inputs[row.input_ordinal],
         row.cell_id, row.basis_result_no, row.financial_record_id)
        for row in graph.participants
    )
    _require(inventory == known and inventory.total() == 1779 and all(key[-1] is None for key in inventory),
             "Finding reads did not preserve exact draft participant identities.")
    discrepancies = query_validation_findings(session_factory=factory, filters=FindingFilters(
        validation_run_id=graph.run.id, family="comparative_pair", outcome="cross_report_discrepancy",
    ))
    accounting = query_validation_findings(session_factory=factory, filters=FindingFilters(
        validation_run_id=graph.run.id, family="reconciliation",
    ), limit=100)
    _require(len(discrepancies.items) == 4 and discrepancies.next_cursor is None
             and len(accounting.items) == 60 and accounting.next_cursor is None
             and sum(item.result.family == "reclassification" for item in findings) == 2,
             "Comparative or reconciliation filters differ from the verified inventory.")
    # The full payload matched captured evidence above. Check that its numeric projection stays exact.
    for item in accounting.items:
        for name in ("expected", "reported", "residual", "absolute_residual", "relative_residual", "tolerance"):
            preserved = item.result.payload[name]
            _require(item.arithmetic[name] == (None if preserved is None else Decimal(preserved)),
                     "Reconciliation arithmetic changed during retrieval.")
    for item in discrepancies.items:
        _require(item.arithmetic["absolute_difference"] == Decimal(item.result.payload["absolute_difference"]),
                 "Comparative discrepancy arithmetic changed during retrieval.")


def _check_historical(factory, original, appended):
    earlier = original.materializations[0].record
    head = appended.materializations[0].record
    _assert_record(get_financial_record(earlier.id, session_factory=factory), earlier)
    _assert_record(get_current_financial_record(head.cell_id, session_factory=factory), head)
    history = query_financial_history(head.cell_id, session_factory=factory, limit=1)
    _require(history.next_after_id == earlier.id and len(history.items) == 1, "Historical pagination lost its earlier version.")
    older = history.items[0]
    _assert_record(older, earlier)
    next_page = query_financial_history(head.cell_id, session_factory=factory, after_id=history.next_after_id)
    _require(len(next_page.items) == 1 and next_page.next_after_id is None, "Historical pagination lost its current version.")
    _assert_record(next_page.items[0], head)
    _require(earlier.normalized_amount is not None and head.normalized_amount is None
             and not _financial_pages(factory, FinancialFilters(normalized=True)),
             "Mutable normalization filtering returned a noncurrent version.")
    for record, graph in ((earlier, original), (head, appended)):
        _check_producer(get_validation_producer(record.id, session_factory=factory), graph, record,
                        get_financial_source(record.id, session_factory=factory))


def _check_moldtek(connection, factory, sources, runtime, benchmark):
    expected = {item.record.id: item.record for item in runtime.materializations}
    _require(len(expected) == len({row.cell_id for row in expected.values()}) == 404,
             "The runtime fixture is missing source-linked version-1 records.")
    items = _financial_pages(factory)
    _assert_inventory(items, expected)
    by_extraction = {source[3].id: source for source in sources}
    sample = next(item for item in items if item.record.account_code and item.record.period_end
                  and item.record.fiscal_status == "verified")
    read = {"session_factory": factory}
    _assert_record(get_financial_record(sample.record.id, **read), sample.record)
    _assert_record(get_current_financial_record(sample.record.cell_id, **read), sample.record)
    filters = (
        ("document", FinancialFilters(document_id=sample.document_id), lambda row: row.document_id == sample.document_id),
        ("ingestion", FinancialFilters(ingestion_run_id=sample.ingestion_run_id),
         lambda row: row.ingestion_run_id == sample.ingestion_run_id),
        ("extraction", FinancialFilters(extraction_run_id=sample.record.extraction_run_id),
         lambda row: row.record.extraction_run_id == sample.record.extraction_run_id),
        ("account and period", FinancialFilters(account_code=sample.record.account_code,
                                               period=PeriodFilter(end=sample.record.period_end, status="verified")),
         lambda row: row.record.account_code == sample.record.account_code
         and row.record.period_end == sample.record.period_end and row.record.fiscal_status == "verified"),
        ("statement", FinancialFilters(statement_type=sample.statement_type),
         lambda row: row.statement_type == sample.statement_type),
        ("partial period", FinancialFilters(period=PeriodFilter(status="partial")),
         lambda row: row.record.fiscal_status == "partial"),
        ("unresolved period", FinancialFilters(period=PeriodFilter(status="unresolved")),
         lambda row: row.record.fiscal_status == "unresolved"),
        ("approval", FinancialFilters(review_status="approved"), lambda row: False),
    )
    for _, selection, matches in filters:
        _assert_inventory(_financial_pages(factory, selection), {item.record.id: item.record for item in items if matches(item)})
    fiscal = Counter(item.record.fiscal_status for item in items)
    _require(fiscal == {"verified": 385, "partial": 15, "unresolved": 4}, "Queried period coverage differs from baseline.")
    for item in items:
        record = expected[item.record.id]
        source = get_financial_source(record.id, **read)
        _check_citation(source, by_extraction[record.extraction_run_id], record)
        _require((item.document_id, item.ingestion_run_id, item.statement_id, item.statement_type)
                 == (source.citation.document_id, source.citation.ingestion_run_id, source.citation.statement_id,
                     source.cell_identity.statement_type),
                 "The financial summary and exact source read disagree.")
        _check_producer(get_validation_producer(record.id, **read), runtime, record, source)
    _check_findings(factory, runtime)
    _check_findings(factory, benchmark)
    shared = query_validation_findings(**read, filters=FindingFilters(
        validation_run_id=runtime.run.id, cell_id=sample.record.cell_id, family="observation",
    ))
    pinned = query_validation_findings(**read, filters=FindingFilters(
        validation_run_id=runtime.run.id, financial_record_id=sample.record.id,
    ))
    _require([item.result.result_no for item in shared.items] == [sample.record.producing_result_no]
             and not pinned.items, "A source-associated finding was confused with an exact record participant.")
    _require(runtime.run.id != benchmark.run.id and
             {item.record.id for item in benchmark.materializations} == expected.keys(),
             "Benchmark findings did not stay separate from the original producer identities.")
    read_page = get_financial_source(sample.record.id, include_page_text=True, **read)
    _require(read_page is not None, "The opt-in page text query lost the cited source.")
    source_graph = by_extraction[sample.record.extraction_run_id][1]
    expected_text = next(page.page_text for page in source_graph.pages if page.page_number == read_page.citation.pdf_page_number)
    _require(read_page.page_text == expected_text, "Opt-in page text differs from the persisted cited page.")
    for label, kwargs in (
        ("current financial records", {}),
        ("account and period", {"filters": filters[3][1]}),
        ("document", {"filters": filters[0][1]}),
        ("current record pagination", {"after_id": items[72].record.id, "limit": 73}),
    ):
        _profile(connection, (label,), lambda: query_financial_records(**read, **kwargs))
    _profile(connection, ("source citation",), lambda: get_financial_source(sample.record.id, **read))
    _profile(connection, ("producer source join", "exact validation producer"),
             lambda: get_validation_producer(sample.record.id, **read))
    first_page = query_validation_findings(**read, filters=FindingFilters(validation_run_id=runtime.run.id))
    _profile(connection, ("validation finding pagination", "participant retrieval"),
             lambda: query_validation_findings(**read, filters=FindingFilters(validation_run_id=runtime.run.id),
                                               after=first_page.next_cursor))
    print("Public read inventory: 404 current records, 404 citations and original producers, "
          "875 findings and 1779 draft participant relationships per validation mode.")


def exercise_queries(connection, storage, retained, reports):
    """Run synthetic history checks, then reuse pristine Mold-Tek fixtures if authorized."""
    # Keep synthetic history isolated so it cannot contribute to Mold-Tek read inventories.
    synthetic = connection.begin_nested()
    try:
        factory, original, appended = _synthetic(connection, storage, retained)
        _check_historical(factory, original, appended)
        head = appended.materializations[0].record
        _profile(connection, ("synthetic current cell",),
                 lambda: get_current_financial_record(head.cell_id, session_factory=factory))
    finally:
        synthetic.rollback()
    _require(not _table_counts(connection), "Synthetic query fixture savepoint did not roll back.")
    if reports is not None:
        factory, sources, runtime, benchmark = _moldtek(connection, storage, reports, retained)
        _check_moldtek(connection, factory, sources, runtime, benchmark)
