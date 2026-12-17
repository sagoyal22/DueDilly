"""Offline SQL and result-mapping coverage for the financial query interfaces."""

from datetime import date, datetime
from decimal import Decimal
from unittest.mock import MagicMock

import pytest
from sqlalchemy.dialects import postgresql

from src.database.financial_queries import (
    FinancialFilters, PeriodFilter, get_current_financial_record, get_financial_record,
    query_financial_history, query_financial_records,
)
from src.database.models import FinancialRecord
from src.financial.taxonomy import MetricKind, PeriodKind


@pytest.fixture
def database():
    factory = MagicMock()
    session = factory.return_value.__enter__.return_value
    session.execute.return_value.all.return_value = []
    session.execute.return_value.one_or_none.return_value = None
    return factory, session


def fixture_row(record_id, *, document_id=19, version=1):
    record = FinancialRecord(
        id=record_id, cell_id=22, version_no=version, extraction_run_id=31, validation_run_id=35,
        validation_input_ordinal=2, producing_result_no=401, reporting_company_id=None,
        account_code="total_assets", reported_amount=Decimal("1234567890123456789.012300"),
        reported_scale=6, normalized_amount=Decimal("123456789012345678901230.000000"),
        unit_multiplier=Decimal("100000"), currency_code="INR", review_status="needs_review",
        fiscal_status="unresolved", interpretation={"reporting_entity": "Reported Issuer", "unresolved_fields": ["period"]},
    )
    return (record, document_id, 23, 25, "balance_sheet", "Source Issuer", "standalone",
            "withheld", ["review.company_binding:unverified"],
            [{"finding_id": "fixture-discrepancy", "uses": ["comparison"]}], "local_column_evidence_missing")


def compiled(session):
    statement = session.execute.call_args.args[0]
    return statement.compile(dialect=postgresql.dialect())


def test_company_and_source_filters_use_exact_joins_after_head_selection(database):
    factory, session = database
    session.execute.return_value.all.return_value = [fixture_row(30)]
    result = query_financial_records(session_factory=factory, filters=FinancialFilters(
        company_id=7, document_id=19, ingestion_run_id=23, extraction_run_id=31,
        account_code="total_assets", statement_type="balance_sheet", scope="consolidated",
        metric_kind=MetricKind.MONETARY, normalized=True, currency_code="INR", units_verified=True,
        period=PeriodFilter(kind=PeriodKind.INSTANT, end=date(2025, 3, 31), status="verified"),
    ))
    statement = compiled(session)
    sql = str(statement)
    head = sql.split("WHERE NOT (EXISTS", 1)[1].split("))", 1)[0]
    assert "newer_version.cell_id = financial_records.cell_id" in head
    assert "newer_version.version_no > financial_records.version_no" in head
    assert all(field not in head for field in ("account_code", "extraction_run_id", "review_status",
                                               "period_end", "currency_code", "normalized_amount"))
    assert "company_documents.document_id = ingestion_runs.document_id" in sql
    assert "company_documents.company_id =" in sql
    assert "validation_results.cell_id = financial_records.cell_id" in sql
    assert "validation_results.input_ordinal = financial_records.validation_input_ordinal" in sql
    assert "financial_extraction_runs.financial_snapshot" not in sql
    assert {7, 19, 23, 31, "total_assets", "consolidated", MetricKind.MONETARY, "INR", date(2025, 3, 31)} <= {
        value for value in statement.params.values()
    }
    assert result.items[0].matched_company_id == 7
    assert result.items[0].record.reporting_company_id is None
    session.execute.assert_called_once()
    session.commit.assert_not_called()
    session.flush.assert_not_called()


def test_return_values_keep_exact_decimals_and_detached_producer_identity(database):
    factory, session = database
    row = fixture_row(30)
    session.execute.return_value.one_or_none.return_value = row
    result = get_financial_record(30, session_factory=factory)
    record = result.record
    assert record is not row[0]
    assert record.reported_amount.as_tuple() == Decimal("1234567890123456789.012300").as_tuple()
    assert record.reported_scale == 6 and record.normalized_amount == Decimal("123456789012345678901230.000000")
    assert (result.document_id, result.ingestion_run_id, record.cell_id, record.extraction_run_id,
            record.id, record.version_no, record.validation_run_id, record.validation_input_ordinal,
            record.producing_result_no) == (19, 23, 22, 31, 30, 1, 35, 2, 401)
    assert result.readiness_outcome == "withheld"
    assert (result.source_reported_entity, result.source_scope) == ("Source Issuer", "standalone")
    assert result.readiness_blockers == ("review.company_binding:unverified",)
    assert result.use_restrictions[0]["uses"] == ["comparison"]
    assert record.fiscal_status == "unresolved"
    assert result.fiscal_method == "local_column_evidence_missing"
    record.interpretation["reporting_entity"] = "Changed detached result"
    assert row[0].interpretation["reporting_entity"] == "Reported Issuer"
    assert "newer_version" not in str(compiled(session))
    assert "financial_records.id =" in str(compiled(session))


def test_current_and_explicit_historical_queries_do_not_conflate_versions(database):
    factory, session = database
    old, new = fixture_row(30), fixture_row(34, version=2)
    session.execute.return_value.one_or_none.return_value = new
    assert get_current_financial_record(22, session_factory=factory).record.id == 34
    assert "newer_version" in str(compiled(session))
    session.execute.return_value.all.return_value = [old, new]
    history = query_financial_history(22, session_factory=factory)
    assert [item.record.version_no for item in history.items] == [1, 2]
    assert "newer_version" not in str(compiled(session))
    assert "financial_records.cell_id =" in str(compiled(session))


def test_keyset_lookahead_reports_more_without_collapsing_distinct_documents(database):
    factory, session = database
    rows = [fixture_row(30), fixture_row(38, document_id=21), fixture_row(41)]
    for row in rows:
        row[0].period_end = date(2025, 3, 31)
    session.execute.return_value.all.return_value = rows
    filters = FinancialFilters(period=PeriodFilter(end=date(2025, 3, 31)))
    page = query_financial_records(session_factory=factory, filters=filters, limit=2)
    assert [item.document_id for item in page.items] == [19, 21]
    assert page.next_after_id == 38
    statement = compiled(session)
    assert "ORDER BY financial_records.id" in str(statement)
    assert 3 in statement.params.values()
    session.execute.return_value.all.return_value = rows[2:]
    next_page = query_financial_records(session_factory=factory, filters=filters, limit=2, after_id=page.next_after_id)
    assert next_page.items[0].record.id == 41 and next_page.next_after_id is None
    assert "financial_records.id >" in str(compiled(session))


def test_period_dimension_and_review_filters_remain_explicit(database):
    factory, session = database
    empty = query_financial_records(session_factory=factory, filters=FinancialFilters(
        scope="standalone", metric_kind=MetricKind.PER_SHARE, normalized=False, review_status="approved",
        period=PeriodFilter(status="partial", column_context="comparative"),
    ))
    assert empty.items == () and empty.next_after_id is None
    statement = compiled(session)
    assert "financial_records.normalized_amount IS NULL" in str(statement)
    assert {"standalone", "per_share", "approved", "partial", "comparative"} <= set(statement.params.values())
    query_financial_records(session_factory=factory, filters=FinancialFilters(period=PeriodFilter(
        kind=PeriodKind.INTERVAL, start=date(2024, 4, 1), end=date(2025, 3, 31), annual_calendar_only=True,
    )))
    statement = compiled(session)
    assert {"verified", "derived_annual_calendar", date(2024, 4, 1), date(2025, 3, 31)} <= set(statement.params.values())


@pytest.mark.parametrize("invalid", [
    lambda: FinancialFilters(company_id=True), lambda: FinancialFilters(ingestion_run_id=2**63),
    lambda: FinancialFilters(account_code="unknown-account"), lambda: FinancialFilters(scope="combined"),
    lambda: FinancialFilters(currency_code="inr"), lambda: FinancialFilters(period={}),
    lambda: FinancialFilters(normalized=0), lambda: PeriodFilter(end=datetime(2025, 1, 1)),
    lambda: PeriodFilter(start=date(2025, 1, 1), end=date(2024, 1, 1)),
    lambda: PeriodFilter(kind=PeriodKind.INSTANT, annual_calendar_only=True),
])
def test_invalid_filter_values(invalid):
    with pytest.raises(ValueError):
        invalid()


def test_invalid_bounds_and_ids_open_no_session(database):
    factory, _ = database
    for kwargs in ({"limit": 0}, {"limit": 501}, {"after_id": "30"}):
        with pytest.raises(ValueError):
            query_financial_records(session_factory=factory, **kwargs)
    with pytest.raises(ValueError):
        get_financial_record(-1, session_factory=factory)
    factory.assert_not_called()
