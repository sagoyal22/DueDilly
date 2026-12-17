"""Tests of source-document identity and statement-set perimeter."""

from dataclasses import replace
from decimal import Decimal
from pathlib import Path

import pytest

from src.financial.models import FinancialObservation, FinancialSource, FinancialValue
from src.financial.taxonomy import MetricKind
from src.financial.validation import assess_observation
from src.financial.validation.currency_units import UnitDeclaration, resolve_currency_units
from src.financial.validation.entity_scope import (
    EntityScopeEvidence, collect_entity_scope_evidence, resolve_entity_scope,
)
from src.financial.validation.models import ValidationEvidence, ValidationTarget
from src.ingestion.pdf_loader import PDFDocument, PDFPage
from src.ingestion.pipeline import IngestionResult
from src.ingestion.statement_detector import FinancialStatementSet, ReportingScopeEvidence, StatementDetection
from src.ingestion.table_extractor import FinancialCell, ValueEligibility

CIN = "L12345XX1999PLC123456"
COMPANY = "Example Packaging Limited"


def group(key="s1", *, scope="unknown", evidence=(), notes=3, ambiguity=()):
    hit = StatementDetection(notes, "notes", scope, "Notes to financial statements", "", (), (), key)
    return FinancialStatementSet(COMPANY, "2025-03-31", scope, (hit,), evidence, ambiguity, key)


def ingestion(groups, *texts):
    document = PDFDocument(Path("sample.pdf"), "hash", {},
                           tuple(PDFPage(n, text) for n, text in enumerate(texts, 1)))
    return IngestionResult(document.source_path, document, groups, (), (), "completed", (), None)


def declaration(text, method, *, key="s1", name=None, scope="unknown", cin=None, period=None,
                basis="explicit_source", page=2):
    target = ValidationTarget("hash", key)
    return EntityScopeEvidence(ValidationEvidence(target, "entity_scope", basis, method, text,
                                                  page, (1, 1, 3, 4)), name, cin, scope, period)


def company_evidence():
    return (
        declaration(COMPANY, "listed_entity_declaration", key=None, name=COMPANY, cin=CIN),
        declaration("Example Packaging Ltd.", "auditor_opinion", name="Example Packaging Ltd."),
    )


@pytest.mark.parametrize("scope", ["standalone", "consolidated"])
def test_collects_paired_company_identity_and_auditor_scope(scope):
    set_ = group()
    opening = (f"{COMPANY.upper()} (EPL)\nCorporate Identity Number (CIN) of the Listed Entity\n"
               f"{CIN}\n2.\nName of the Listed Entity\n{COMPANY}\n")
    opinion = (f"INDEPENDENT AUDITORS’ REPORT\nWe have audited the {scope}\nfinancial statements of "
               f"{COMPANY} (‘the Company’), including the balance sheet as at 31 March, 2025.")
    notes = f"{COMPANY} (‘the Company’) is a public limited company.\nSupplier Co Limited is a vendor."
    sources = collect_entity_scope_evidence(ingestion((set_,), opening, opinion, notes))
    result = resolve_entity_scope("hash", set_, sources)
    assert result.entity_status == result.scope_status == "verified"
    assert result.legal_company_name == COMPANY and result.corporate_identity_number == CIN
    assert result.verified_name_variants == ("EPL",)
    assert result.ingestion_scope == "unknown" and result.resolved_scope == scope
    assert {item.source.method for item in result.entity_support} == {
        "listed_entity_declaration", "auditor_opinion", "notes_company_information",
    }
    evidence = result.scope_support[0].source
    assert evidence.target.document_id == "hash" and evidence.page_number == 2
    assert f"{scope}\nfinancial statements" in evidence.excerpt


def test_empty_single_unrelated_or_similar_company_identity():
    set_ = group()
    unrelated = declaration("Vendor Corp Limited", "vendor_mention", name="Vendor Corp Limited",
                            basis="source_context")
    first, second = company_evidence()
    for evidence in ((), (first,), (unrelated,), (second, unrelated)):
        assert resolve_entity_scope("hash", set_, evidence).entity_status == "unresolved"
    result = resolve_entity_scope("hash", set_, (first, second, unrelated))
    assert result.entity_status == "verified" and result.contextual_evidence == (unrelated,)
    assert result.verified_name_variants == ("Example Packaging Ltd.",)
    similar = replace(second, legal_name="Example Packaging Services Limited")
    assert resolve_entity_scope("hash", set_, (first, similar)).entity_status == "conflicting"
    conflict = replace(second, corporate_identity_number="U54321XX2000PLC654321")
    assert resolve_entity_scope("hash", set_, (first, conflict)).entity_status == "conflicting"


def test_two_sets_isolate_scope_and_reject_unbound_inheritance():
    one, two = group(), group("s2", notes=4)
    direct = (
        declaration("Standalone statements", "statement_heading", scope="standalone"),
        declaration("Consolidated statements", "auditor_heading", key="s2", scope="consolidated"),
    )
    raw = "Related party transactions are included in the Notes to the standalone financial statements within the Annual Report."
    cross = collect_entity_scope_evidence(ingestion((one, two), raw))
    assert cross[0].source.basis == "source_context"
    assert resolve_entity_scope("hash", one, cross).scope_status == "unresolved"
    assert resolve_entity_scope("hash", one, direct + cross).resolved_scope == "standalone"
    assert resolve_entity_scope("hash", two, direct + cross).resolved_scope == "consolidated"
    unbound = declaration("Standalone", "unbound_statement", scope="standalone", key=None)
    result = resolve_entity_scope("hash", two, (unbound,))
    assert result.scope_status == "unresolved" and result.excluded_evidence[0].source.explanation


def test_auditor_scope_with_same_date_and_name_is_not_guessed():
    one, two = group(), group("s2", notes=4)
    opinion = (f"Independent Auditors' Report\nWe have audited the consolidated financial statements of "
               f"{COMPANY}, which comprise the balance sheet as at 31 March, 2025.")
    evidence = collect_entity_scope_evidence(ingestion((one, two), opinion))
    assert evidence[0].source.method == "auditor_opinion"
    assert evidence[0].source.target.statement_set_key is None
    for set_ in (one, two):
        assert resolve_entity_scope("hash", set_, evidence).scope_status == "unresolved"


def test_reuses_original_direct_evidence_and_linked_notes_cross_reference():
    raw = "Related party transactions are included in the Notes to the standalone financial statements within the Annual Report."
    evidence = ReportingScopeEvidence(8, "Annual report includes consolidated statements",
                                     "annual_report_disclosure", "direct", "consolidated")
    set_ = group(scope="consolidated", evidence=(evidence,))
    sources = collect_entity_scope_evidence(ingestion((set_,), raw.lower()))
    result = resolve_entity_scope("hash", set_, sources)
    assert result.ingestion_scope == "consolidated"
    assert result.scope_status == "conflicting"
    assert result.resolved_scope == "unknown" and len(result.scope_conflicts) == 2


def test_historical_current_and_undated_subsidiary_disclosures_remain_context():
    set_ = group(ambiguity=("conflicting_subsidiary_disclosures",))
    historical = declaration("Had a subsidiary in 2020", "holdings", period="2020-03-31",
                             basis="source_context")
    current = declaration("Has a subsidiary", "holdings", period="2025-03-31", basis="source_context")
    denial = declaration("No subsidiaries", "no_subsidiaries", basis="source_context")
    evidence = (historical, current, denial)
    unresolved = resolve_entity_scope("hash", set_, evidence)
    assert unresolved.scope_status == "unresolved" and unresolved.contextual_evidence == (current, denial)
    assert unresolved.excluded_evidence[0].source.method == "holdings"
    explicit = declaration("Standalone financial statements", "auditor_heading", scope="standalone")
    result = resolve_entity_scope("hash", set_, evidence + (explicit,))
    assert result.resolved_scope == "standalone" and result.scope_status == "verified"
    assert "conflicting_subsidiary_disclosures" in result.review_reasons
    assert result.scope_support[0].source.bbox == (1, 1, 3, 4)


def test_immutable_assessment_preserves_currency_and_other_checks():
    cell = FinancialCell("v1", "15.00", (1, 2, 3, 4), "reported", ValueEligibility(True, (), ()))
    source = FinancialSource("hash", "s1", "stmt", "block", "row", 4, cell)
    observation = FinancialObservation(
        source, "profit_and_loss", original_account_label="Revenue", canonical_account_code="revenue",
        mapping_status="mapped", review_status="needs_review",
        value=FinancialValue(Decimal("15.00"), 2, MetricKind.MONETARY),
    )
    currency = resolve_currency_units(observation, (UnitDeclaration(
        ValidationEvidence(ValidationTarget("hash"), "currency_units", "explicit_source",
                           "legend", "INR in lakhs", 4), "document",
    ),))
    items = (*company_evidence(), declaration("Separate financial statements", "auditor_heading", scope="standalone"))
    decision = resolve_entity_scope("hash", group(), items, (observation,))
    assert decision == resolve_entity_scope("hash", group(), items, (observation,))
    prior = assess_observation(observation, currency_units=currency)
    result = assess_observation(observation, currency_units=currency, entity_scope=decision)
    assert [c.outcome for c in result.checks if c.policy.dimension == "entity_scope"] == ["passed"] * 3
    assert tuple(c for c in prior.checks if c.policy.dimension != "entity_scope") == tuple(
        c for c in result.checks if c.policy.dimension != "entity_scope"
    )
    assert observation.reporting_scope == "unknown" and observation.reporting_company_id is None
    assert observation.value.normalized_amount is None and result.blockers_for("calculation_approval")
    with pytest.raises(ValueError, match="Cannot approve"):
        replace(observation, review_status="approved")
    with pytest.raises(ValueError, match="assessed source"):
        assess_observation(replace(observation, source=replace(source, row_id="other")), entity_scope=decision)
    with pytest.raises(ValueError, match="belong"):
        resolve_entity_scope("hash", group("s2"), items, (observation,))
