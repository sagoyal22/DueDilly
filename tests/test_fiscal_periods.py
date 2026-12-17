"""Source-scoped fiscal enrichment and safeguards."""

from dataclasses import replace
from datetime import date
from decimal import Decimal
from pathlib import Path

import pytest

from src.financial.models import FinancialObservation, FinancialSource, FinancialValue, ReportingPeriod
from src.financial.taxonomy import ACCOUNTS_BY_CODE, MetricKind, PeriodKind, PeriodSemantics
from src.financial.validation import assess_observation
from src.financial.validation.currency_units import UnitDeclaration, observation_target, resolve_currency_units
from src.financial.validation.entity_scope import EntityScopeEvidence, resolve_entity_scope
from src.financial.validation.fiscal_periods import (
    FiscalColumn, FiscalDeclaration, collect_fiscal_columns, collect_fiscal_declarations, verify_fiscal_period,
)
from src.financial.validation.models import ValidationEvidence, ValidationTarget
from src.ingestion.pdf_loader import PDFDocument, PDFPage
from src.ingestion.pipeline import IngestionResult
from src.ingestion.statement_detector import FinancialStatementSet
from src.ingestion.table_extractor import (
    FinancialCell, FinancialColumn, FinancialStatement, SourceText, TableBlock, ValueEligibility,
)

END = date(2024, 3, 31)
START = date(2023, 4, 1)
BOX = (1, 10, 40, 14)


def draft(code="revenue", *, end=END, column_context="current", label="Example row"):
    account = ACCOUNTS_BY_CODE[code]
    role = account.period_semantics
    cell = FinancialCell("v1", "15.00", BOX, "reported", ValueEligibility(True, (), ()))
    source = FinancialSource("hash", "s1", "stmt", "b1", "r1", 4, cell,
                             evidence=(SourceText(label, BOX),))
    return FinancialObservation(
        source, account.statement_type, original_account_label=label, canonical_account_code=code,
        mapping_status="mapped", value=FinancialValue(Decimal("15.00"), 2, MetricKind.MONETARY),
        period=ReportingPeriod(role.kind, end=end if role != PeriodSemantics.OPENING else None,
                               column_context=column_context, instant_role=role if role.kind == PeriodKind.INSTANT else None),
    )


def source(text, *, key="s1", page=4, column=False, method="published"):
    target = ValidationTarget("hash", key, "stmt" if column else None, "b1" if column else None,
                              column_id="v1" if column else None)
    return ValidationEvidence(target, "fiscal_period", "explicit_source", method, text, page, BOX)


def column(raw="31 March 2024", *, mode="annual", anchor=END, page=4, key="s1"):
    qualifier = source("Year ended" if mode == "annual" else "As at", key=key, page=page, column=True)
    return FiscalColumn(source(raw, key=key, page=page, column=True), SourceText(raw, BOX),
                        mode, qualifier if mode != "unknown" else None, anchor)


def calendar(start=(4, 1), end=(3, 31), key="s1"):
    return FiscalDeclaration(source("The financial year is described here.", key=key), "calendar",
                             annual_start=start, annual_end=end)


def interval(start=START, end=END, key="s1"):
    return FiscalDeclaration(source("Reported start and end dates", key=key), "interval", start, end)


@pytest.mark.parametrize(("end", "fiscal", "start"), [
    (END, calendar(), START),
    (date(2024, 12, 31), calendar((1, 1), (12, 31)), date(2024, 1, 1)),
    (date(2024, 2, 29), calendar((3, 1), (2, 29)), date(2023, 3, 1)),
    (date(2024, 2, 28), calendar((3, 1), (2, 28)), None),
])
def test_annual_calendars_and_leap_boundary(end, fiscal, start):
    decision = verify_fiscal_period(draft(end=end), column(end.isoformat(), anchor=end), (fiscal,))
    assert decision.period.start == start
    assert decision.status == ("verified" if start else "partial")


@pytest.mark.parametrize("raw", [
    "from 1 January 2024 to 31 March 2024",
    "from 1 July 2023 to 31 March 2024",
    "from 1 January 2023 to 31 March 2024",
    "from 26 March 2023 to 31 March 2024",
])
def test_explicit_interim_short_extended_or_week_based_interval(raw):
    result = verify_fiscal_period(draft(), column(raw, mode="unknown"), (calendar(),))
    assert result.status == "verified" and result.method == "explicit_interval"
    assert result.period.start and result.period.end == END


@pytest.mark.parametrize("raw", ["52 weeks ended 31 March 2024", "53 weeks ended 31 March 2024"])
def test_no_inferred_week_based_dates(raw):
    assert verify_fiscal_period(draft(), column(raw, mode="unknown"), (calendar(),)).status == "partial"


def test_intervals_require_local_annual_context_and_scoped_evidence():
    assert verify_fiscal_period(draft(), column()).status == "partial"
    assert verify_fiscal_period(draft(), column(), (calendar(key="s2"),)).status == "partial"
    assert verify_fiscal_period(draft(), column(key="s2"), (calendar(),)).method == "local_column_evidence_missing"
    assert verify_fiscal_period(draft(), column(page=3), (calendar(),)).method == "local_column_evidence_missing"
    assert verify_fiscal_period(draft(), column(mode="instant"), (calendar(),)).status == "partial"
    exception = FiscalDeclaration(source("shortened financial year"), "exception")
    assert verify_fiscal_period(draft(), column(), (exception, calendar())).status == "partial"
    amended = interval(date(2023, 10, 1))
    result = verify_fiscal_period(draft(), column(), (amended, calendar(), exception))
    assert result.period.start == amended.start and result.method == "explicit_interval"


def test_explicit_conflicts_and_comparative_assignment():
    prior = date(2023, 3, 31)
    observation = draft(end=prior, column_context="comparative")
    header = column("31 March 2023")
    verified = verify_fiscal_period(observation, header, (interval(), calendar()))
    assert verified.period.start == date(2022, 4, 1) and verified.period.column_context == "comparative"
    assert verify_fiscal_period(observation, column(), (calendar(),)).status == "conflicting"
    conflict = verify_fiscal_period(draft(), column(), (interval(), interval(date(2023, 7, 1))))
    assert conflict.status == "conflicting" and conflict.period.start is None and conflict.conflicts
    assert verify_fiscal_period(draft(), column(), (calendar(), calendar((7, 1), (6, 30)))).status == "conflicting"


@pytest.mark.parametrize(("code", "mode"), [
    ("property_plant_equipment", "instant"), ("cf_closing_cash", "annual"),
    ("cf_debt_reconciliation_closing", "instant"),
])
def test_instant_evidence_and_original_end(code, mode):
    observation = draft(code)
    absent = verify_fiscal_period(observation, None)
    assert absent.status == "unverified" and absent.period == observation.period
    result = verify_fiscal_period(observation, column(mode=mode))
    assert result.status == "verified" and result.period.end == END
    assert not result.period.start
    wrong = replace(observation, period=replace(observation.period, end=date(2024, 3, 30)))
    assert verify_fiscal_period(wrong, column(mode=mode)).status == "conflicting"


def test_opening_cash_and_borrowings_have_separate_conventions():
    cash = draft("cf_opening_cash", label="Cash at the beginning of the year")
    debt = draft("cf_debt_reconciliation_opening", label="Opening balance of borrowings")
    decision = verify_fiscal_period(cash, column(), (calendar(),))
    assert decision.period.end == START and decision.original.end is None
    assert decision.period.instant_role == PeriodSemantics.OPENING
    assert verify_fiscal_period(debt, column(mode="instant"), (calendar(),)).status == "unresolved"
    previous = FiscalDeclaration(source("Opening is the previous closing snapshot."),
                                 "previous_close", end=END)
    result = verify_fiscal_period(debt, column(), (calendar(), previous))
    assert result.period.end == date(2023, 3, 31)
    assert result.method == "derived_previous_closing_date"
    explicit = FiscalDeclaration(source("Opening borrowing as at 31 March 2023."),
                                 "opening_date", date(2023, 3, 31), END)
    assert verify_fiscal_period(debt, column(mode="instant"), (explicit,)).period.end == explicit.start
    assert verify_fiscal_period(cash, column(), (calendar(), previous)).status == "conflicting"


def group(key="s1"):
    return FinancialStatementSet("Example Limited", END.isoformat(), "unknown", (), (), (), key)


def ingestion(groups, blocks=()):
    text = ("The financial year of the Company is April 01 to March 31.\n"
            "Financial year for which reporting is being done\n1st April, 2023 to 31st March, 2024")
    document = PDFDocument(Path("sample.pdf"), "hash", {}, (PDFPage(3, text),))
    statement = FinancialStatement("hash", "stmt", "profit_and_loss", "unknown", None, END.isoformat(),
                                   (4, 5), ((4, 5),), blocks, (), "s1")
    return IngestionResult(document.source_path, document, groups, (statement,), (), "completed", (), None)


def test_collects_precise_source_and_does_not_inherit_unrelated_columns():
    header = SourceText("31 March 2024", BOX)
    qualifier = SourceText("Year ended", (1, 7, 40, 10))
    first = TableBlock("b1", 4, "coordinates", 0, (1, 7, 50, 24),
                       (FinancialColumn("v1", "value", header),), (qualifier, header), (), (), (), ())
    continued = replace(first, block_id="b2", source_page=5, header_fragments=())
    source_ingestion = ingestion((group(),), (first, continued))
    declarations = collect_fiscal_declarations(source_ingestion)
    assert {item.kind for item in declarations} == {"interval", "calendar"}
    assert {item.source.page_number for item in declarations} == {3}
    assert collect_fiscal_declarations(ingestion((group(), group("s2")))) == ()
    columns = collect_fiscal_columns(source_ingestion)
    assert len(columns) == 1 and next(iter(columns.values())).mode == "annual"


def test_validation_changes_only_temporal_checks_and_keeps_approval_blocked():
    observation = draft()
    currency = resolve_currency_units(observation, (UnitDeclaration(
        source("INR lakhs", key=None), "document",
    ),))
    company = EntityScopeEvidence(source("Example Limited", key=None, method="issuer"), legal_name="Example Limited")
    audit = EntityScopeEvidence(source("Example Limited standalone", method="audit"),
                                legal_name="Example Limited", scope="standalone")
    identity = resolve_entity_scope("hash", group(), (company, audit), (observation,))
    fiscal = verify_fiscal_period(observation, column(), (calendar(),))
    assert fiscal == verify_fiscal_period(observation, column(), (calendar(),))
    prior = assess_observation(observation, currency_units=currency, entity_scope=identity)
    updated = assess_observation(observation, currency_units=currency, entity_scope=identity, fiscal_period=fiscal)
    assert [check.outcome for check in updated.checks if check.policy.dimension == "period"] == ["passed", "passed"]
    assert [c for c in prior.checks if c.policy.dimension != "period"] == [
        c for c in updated.checks if c.policy.dimension != "period"]
    assert fiscal.target == observation_target(observation) and observation.period.start is None
    assert str(observation.value.reported_amount) == "15.00" and updated.blockers_for("calculation_approval")
    with pytest.raises(ValueError, match="Cannot approve"):
        replace(observation, review_status="approved")
    with pytest.raises(ValueError, match="original source and period"):
        assess_observation(draft(end=date(2023, 3, 31)), fiscal_period=fiscal)
