from pathlib import Path

import pytest

from src.ingestion.pdf_loader import PDFDocument, PDFPage
from src.ingestion.statement_detector import detect_statement_sets, detect_statements


def document(*pages: tuple[int, str]) -> PDFDocument:
    return PDFDocument(Path("sample.pdf"), "test-id", {}, tuple(PDFPage(*page) for page in pages))


@pytest.mark.parametrize(("heading", "body", "kind"), [
    ("BALANCE SHEET AS AT 31 MARCH, 2025", "Total assets", "balance_sheet"),
    ("Statement of Profit and Loss\nfor the year ended 31 March 2025", "Revenue from operations", "profit_and_loss"),
    ("Statement of Cash Flows (Contd.)", "Cash flow from financing activities", "cash_flow"),
    ("Statement of Changes in\nEquity", "Balance as at", "changes_in_equity"),
    ("Notes to the Financial Statements", "4.1. Property, plant and equipment", "notes"),
])
def test_statement_types_and_evidence(heading, body, kind):
    # A heading can appear after the body in PDF extraction order.
    (hit,) = detect_statements(document((17, f"{body}\n1,234\n{heading}")))
    assert (hit.page_number, hit.statement_type, hit.body_evidence) == (17, kind, body)
    assert hit.heading.split()[0] == heading.split()[0]
    assert hit.scope == "unknown"
    assert hit.ambiguity == ("scope_not_stated",)


@pytest.mark.parametrize("text", [
    "Table of Contents\nBalance Sheet\nTotal assets\n120",
    "Balance Sheet .... 20\nCash Flow Statement .... 22\nNotes to Financial Statements .... 25",
    "Balance Sheet\n20\nStatement of Cash Flows\n22\nNotes to Financial Statements\n25",
    "The audit covers the balance sheet as at 31 March 2025.\nTotal assets\n120",
    "Balance Sheet\nSummary of our annual report\n120",
    "",
])
def test_contents_incidental_and_unsupported_headings_are_ignored(text):
    assert detect_statements(document((3, text))) == ()


def test_scope_follows_explicit_section_and_resets_at_unscoped_section():
    hits = detect_statements(document(
        (4, "Standalone Financial Statements"),
        (8, "Balance Sheet\nTotal assets\n120"),
        (11, "Consolidated Balance Sheet\nTotal assets\n220"),
        (13, "Cash Flow Statement\nNet cash from operating activities\n14"),
        (20, "Financial Statements"),
        (21, "Balance Sheet\nTotal assets\n320"),
    ))
    assert [(hit.page_number, hit.scope) for hit in hits] == [
        (8, "standalone"), (11, "consolidated"), (13, "consolidated"), (21, "unknown"),
    ]
    assert hits[0].scope_evidence == ("Standalone Financial Statements",)
    assert hits[0].ambiguity == ("scope_inferred_from_section",)
    assert hits[1].ambiguity == ()


def test_conflicting_same_page_scope_is_reported():
    (hit,) = detect_statements(document((
        9, "Consolidated Financial Statements\nStandalone Balance Sheet\nTotal assets\n120",
    )))
    assert hit.scope == "unknown"
    assert hit.ambiguity == ("conflicting_scope",)
    assert hit.scope_evidence == ("Standalone Balance Sheet", "Consolidated Financial Statements")


def test_notes_scope_and_duplicate_heading():
    heading = "Notes to the Consolidated Financial Statements"
    (hit,) = detect_statements(document((29, f"{heading}\nNote 3 Accounting policies\n{heading}")))
    assert hit.scope == "consolidated"
    assert hit.heading == heading


BALANCE = "Balance Sheet as at 31 March 2025\nTotal assets\n120"
CASH_FLOW = "Statement of Cash Flows (Contd.)\nNet cash from financing activities\n14"


@pytest.mark.parametrize("scope", ["standalone", "consolidated"])
def test_direct_statement_heading_scopes_the_set(scope):
    (group,) = detect_statement_sets(document(
        (12, f"Sample Limited\n{scope.title()} {BALANCE}"),
        (13, CASH_FLOW),
    ))
    assert group.scope == scope
    assert group.reporting_entity == "Sample Limited"
    assert group.period_end == "2025-03-31"
    assert [(hit.page_number, hit.statement_type) for hit in group.detections] == [
        (12, "balance_sheet"), (13, "cash_flow"),
    ]
    (claim,) = group.evidence
    assert (claim.page_number, claim.kind, claim.strength) == (12, "statement_heading", "direct")
    assert all(hit.scope == scope for hit in group.detections)


@pytest.mark.parametrize("disclosure", [
    "The standalone financial statements of the Company, forming part of the Annual Report",
    "The standalone\nfinancial statements of the Company, forming part of\nthe Annual Report",
    "This annual report includes the standalone financial statements",
])
def test_document_scope_preserves_original_evidence(disclosure):
    source = document((4, disclosure + "."), (21, BALANCE), (22, CASH_FLOW))
    (group,) = detect_statement_sets(source)
    assert group.scope == "standalone"
    (claim,) = group.evidence
    assert (claim.page_number, claim.text) == (4, disclosure[4:] if disclosure.startswith("The ") else disclosure)
    assert claim.kind == "annual_report_disclosure"
    assert detect_statements(source) == group.detections


def test_auditor_headings_scope_only_their_own_sets():
    groups = detect_statement_sets(document(
        (1, "This annual report includes consolidated financial statements."),
        (3, "Report on the Audit of the Standalone\nFinancial Statements"),
        (5, BALANCE),
        (6, CASH_FLOW),
        (8, "Independent Auditor's Report on the Consolidated Financial Statements"),
        (10, BALANCE),
        (11, CASH_FLOW),
    ))
    assert [group.scope for group in groups] == ["standalone", "consolidated"]
    assert [[page.page_number for page in group.detections] for group in groups] == [[5, 6], [10, 11]]
    assert [[(claim.page_number, claim.kind) for claim in group.evidence] for group in groups] == [
        [(3, "auditor_heading")], [(8, "auditor_heading")],
    ]
    assert "\n" in groups[0].evidence[0].text


def test_entity_and_period_disambiguate_an_external_disclosure():
    groups = detect_statement_sets(document(
        (1, "The standalone financial statements of Sample Limited, forming part of the Annual Report "
            "for the year ended March 31, 2025."),
        (10, f"Sample Limited\n{BALANCE.replace('2025', '2024')}"),
        (11, CASH_FLOW),
        (20, f"Other Limited\n{BALANCE}"),
        (21, CASH_FLOW),
        (30, f"Sample Limited\n{BALANCE}"),
        (31, CASH_FLOW),
    ))
    assert [group.scope for group in groups] == ["unknown", "unknown", "standalone"]
    assert groups[2].evidence[0].period_end == "2025-03-31"


def test_conflicting_explicit_claims_leave_scope_unknown():
    (group,) = detect_statement_sets(document(
        (2, "The annual report includes the consolidated financial statements."),
        (8, f"Standalone {BALANCE}"),
    ))
    assert group.scope == group.detections[0].scope == "unknown"
    assert group.statement_set_key == group.detections[0].statement_set_key == "set-0001"
    assert group.ambiguity == ("conflicting_scope",)
    assert {claim.scope for claim in group.evidence} == {"standalone", "consolidated"}


@pytest.mark.parametrize("context", [
    "",
    "Standalone sustainability disclosures. The consolidated turnover was higher.",
    "The annual report includes the consolidated sustainability disclosures.",
])
def test_insufficient_or_unrelated_scope_evidence(context):
    (group,) = detect_statement_sets(document((1, context), (5, BALANCE)))
    assert group.scope == "unknown"
    assert group.evidence == ()


def test_corporate_structure_corroborates_without_independently_assigning_scope():
    (group,) = detect_statement_sets(document(
        (2, "The Company does not have any subsidiaries."), (5, BALANCE),
    ))
    assert group.scope == "unknown"
    (claim,) = group.evidence
    assert (claim.scope, claim.strength, claim.page_number) == ("unknown", "corroborating", 2)


def test_accounting_policy_resolves_scope_and_retains_subsidiary_inconsistency():
    (group,) = detect_statement_sets(document(
        (2, "The Company has no subsidiary."),
        (5, BALANCE),
        (8, "Notes to the Financial Statements\nNote 2 Basis of preparation\n"
            "These standalone financial statements were\nprepared under applicable standards.\n"
            "Credit risk includes loans to wholly owned subsidiary."),
    ))
    assert group.scope == "standalone"
    assert group.ambiguity == ("conflicting_subsidiary_disclosures",)
    assert [(claim.kind, claim.page_number) for claim in group.evidence] == [
        ("no_subsidiaries", 2), ("accounting_policy", 8), ("subsidiary_lending", 8),
    ]


def test_scope_pass_preserves_page_detection_and_continuations():
    source = document(
        (1, "Table of Contents\nStandalone Financial Statements\nBalance Sheet"),
        (2, "The annual report includes the standalone financial statements."),
        (5, BALANCE),
        (6, CASH_FLOW),
        (7, "See the statement of cash flows for details."),
        (8, "Notes to the Financial Statements\nNote 3 Significant accounting policies"),
    )
    assert [(hit.page_number, hit.statement_type) for hit in detect_statements(source)] == [
        (5, "balance_sheet"), (6, "cash_flow"), (8, "notes"),
    ]
