"""Evaluate review readiness while preserving the original report assessments."""

import argparse
import json
from collections import Counter, defaultdict
from dataclasses import asdict
from pathlib import Path

import pymupdf

from notebooks.evaluate_comparatives import build_inputs, get_reports
from notebooks.evaluate_currency_units import OUTCOMES, read
from notebooks.evaluate_entity_scope import json_value
from notebooks.evaluate_reconciliation import review_layouts
from src.financial.validation import assess_observation
from src.financial.validation.account_context import AccountContextEvidence
from src.financial.validation.approval import UseRestriction, assess_approval
from src.financial.validation.comparative_analysis import analyze_comparatives
from src.financial.validation.currency_units import observation_target
from src.financial.validation.models import ValidationEvidence
from src.financial.validation.reconciliation import index_reconciliations, reconcile


def independent_evidence(record, annotations, pdf):
    observation = record.observation
    source = observation.source
    bounds = pymupdf.Rect(source.cell.bbox)
    anchors = [item for item in annotations if item["expect_observation"]
               and item["document_id"] == source.document_id and item["page"] == source.page_number
               and tuple(item["anchor"]) in bounds]
    if len(anchors) != 1:
        return ()
    annotation, = anchors
    page = pdf[source.page_number - 1]
    original = " ".join(page.get_text().split())
    raw = [word[4] for word in page.get_text("words")
           if ((word[0] + word[2]) / 2, (word[1] + word[3]) / 2) in bounds]
    if raw != [annotation["expected"]["raw_value"]] or raw != [source.cell.raw_text]:
        return ()
    if observation.period.column_context != annotation["source_column"]:
        return ()
    header = observation.period.header
    if header:
        where = pymupdf.Rect(header.bbox) + (-3, -4, 3, 4)
        if not any(rect.intersects(where) for rect in page.search_for(" ".join(header.raw_text.split()))):
            return ()
    target = observation_target(observation)
    label = observation.original_account_label
    row = next((fragment for fragment in record.mapping.evidence.source_evidence
                if fragment.raw_text == label and " ".join(label.split()) in original), None)
    if not row:
        return ()
    code = annotation["expected"]["account"]
    row_evidence = ValidationEvidence(target, "account_context", "explicit_source", "benchmark_source_row",
                                      row.raw_text, source.page_number, row.bbox, claim=code)
    headings = []
    for fragment in source.evidence:
        if fragment == row:
            continue
        excerpt = " ".join(fragment.raw_text.split())
        # Independently bind a heading to its location, with a small allowance
        # for differences between text-engine font bounds.
        where = pymupdf.Rect(fragment.bbox) + (-3, -4, 3, 4)
        if (where.y0 < bounds.y0 and excerpt in original
                and any(rect.intersects(where) for rect in page.search_for(excerpt))):
            headings.append(ValidationEvidence(target, "account_context", "explicit_source",
                                               "pdf_heading_at_source_bounds",
                                               fragment.raw_text, source.page_number, fragment.bbox))
    return (AccountContextEvidence(code, row_evidence, tuple(headings)),)


def finding_restrictions(comparisons, items, reconciliation):
    restrictions = defaultdict(list)
    for group in comparisons.groups:
        for pair in group.comparisons:
            if pair.relationship != "cross_report_discrepancy":
                continue
            if group.key.account in {"cf_foreign_exchange_adjustment", "cf_government_grant_amortisation"}:
                finding = "FF-002"
            elif group.key.account in {"other_current_liabilities", "other_noncurrent_liabilities"}:
                finding = "FF-004"
            else:
                finding = pair.finding_id
            evidence = tuple(ValidationEvidence(
                member.target, "comparative", "explicit_source", "comparative_value",
                f"{member.label} | {member.raw}", member.page, member.bbox,
            ) for member in (pair.left, pair.right))
            for member in (pair.left, pair.right):
                restrictions[member.target].append(UseRestriction(
                    member.target, finding, ("comparison",),
                    "Resolve the cross-report discrepancy before comparing or choosing an authoritative representation.",
                    evidence,
                ))
    for item in items:
        observation = item.observation
        target = observation_target(observation)
        if (observation.canonical_account_code == "current_loans_receivable"
                and "conflicting_subsidiary_disclosures" in item.identity.review_reasons):
            evidence = tuple(entry.source for entry in item.identity.contextual_evidence
                             if entry.source.method in {"no_subsidiaries", "subsidiary_lending"})
            restrictions[target].append(UseRestriction(
                target, "FF-001", ("disclosure_analysis",),
                "Clarify counterparty and subsidiary lending before disclosure-dependent interpretation.", evidence,
            ))
    for finding in reconciliation:
        if finding.rule_id == "cf.net" and finding.outcome == "within_tolerance" and finding.residual:
            for target in finding.participants:
                restrictions[target].append(UseRestriction(
                    target, "FF-003", (), "Keep the reported residual and rounding-compatible outcome visible.",
                    finding.evidence,
                ))
    return restrictions


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--processed", type=Path, default=Path("data/processed"))
    root = parser.parse_args().processed
    prior = {kind: get_reports(root, name) for kind, name in (
        ("normalization", "normalization-assessment.json"), ("currency", "currency-unit-assessment.json"),
        ("entity", "entity-scope-assessment.json"), ("fiscal", "fiscal-period-assessment.json"),
    )}
    annotations = read(root / "financial-ground-truth.json")["annotations"]
    prior_comparison = read(root / "comparative-assessment.json")
    prior_reconciliation = read(root / "reconciliation-assessment.json")
    items, arguments, layouts, attested, mappings, names = [], {}, [], {}, {}, {}
    excluded = 0
    for path in sorted((root / "financial").glob("*.json")):
        batch, _, run = build_inputs(root, path, prior, arguments)
        items.extend(batch)
        excluded += run.financial.summary.excluded
        names[run.document_id] = path.name
        with pymupdf.open(run.source_path) as pdf:
            layouts.extend(review_layouts(batch, pdf))
            for record in run.financial.records:
                target = observation_target(record.observation)
                mappings[target] = record.mapping
                attested[target] = independent_evidence(record, annotations, pdf)

    items = tuple(items)
    assert len(items) == 404 and excluded == 614 and len(names) == 2
    comparisons = analyze_comparatives(items)
    assert json_value(asdict(comparisons)) == prior_comparison["analysis"]
    accounting = reconcile(items, layouts=tuple(layouts))
    assert [json_value(asdict(item)) for item in accounting] == [
        {key: val for key, val in old.items() if key not in {"severity", "participant_count", "source_report"}}
        for old in prior_reconciliation["results"]
    ]
    by_target = index_reconciliations(items, accounting)
    restrictions = finding_restrictions(comparisons, items, accounting)
    results, groups = [], defaultdict(Counter)
    overall = Counter(dict.fromkeys(OUTCOMES, 0))
    statuses, account, applicability, blockers, use_counts, evidence_methods = (Counter() for _ in range(6))
    validation_blockers = Counter()
    source_review_examples = []
    for item in items:
        observation = item.observation
        target = observation_target(observation)
        options = arguments[target]
        decision = assess_approval(observation, mappings[target], attestations=attested[target],
                                   reconciliation=by_target[target], restrictions=tuple(restrictions[target]), **options)
        previous = assess_observation(observation, reconciliation=by_target[target], **options)
        assert all(new == old for new, old in zip(decision.validation.checks, previous.checks, strict=True)
                   if new.policy.rule_id not in {"account.context", "accounting_consistency.reconciliation"})
        account_result = next(check for check in decision.validation.checks if check.policy.rule_id == "account.context")
        reconciliation = decision.validation.checks[-1]
        account[account_result.outcome] += 1
        evidence_methods.update({source.method for source in account_result.evidence})
        applicability[reconciliation.outcome] += 1
        group = groups[(names[target.document_id], observation.statement_type, observation.value.metric_kind)]
        group.update((decision.outcome, f"account_context_{account_result.outcome}"))
        statuses[decision.interpretation.review_status] += 1
        blockers.update(decision.blockers)
        use_counts.update({use for restriction in decision.use_restrictions for use in restriction.uses})
        for check in decision.validation.checks:
            overall[check.outcome] += 1
            if check.blocked_uses:
                validation_blockers[check.policy.rule_id] += 1
        results.append(asdict(decision))
        if attested[target]:
            source_review_examples.append({"target": asdict(target), "account": observation.canonical_account_code,
                                           "status": account_result.outcome, "blockers": decision.blockers})
    summary = {
        "assessed": len(results), "approval_outcomes": Counter(item["outcome"] for item in results),
        "review_statuses": statuses, "excluded": excluded, "account_context": account,
        "reconciliation": applicability, "evidence_methods": evidence_methods, "use_restrictions": use_counts,
        "documented_findings_by_affected_observations": Counter(
            finding.finding_id for findings in restrictions.values() for finding in findings),
        "blockers": blockers, "distinct_readiness_issues": len(blockers), "readiness_blocking_occurrences": sum(blockers.values()),
        "validation_outcomes": overall, "validation_blockers": validation_blockers,
        "validation_blocking_occurrences": sum(validation_blockers.values()), "previous_validation": prior_reconciliation["summary"],
        "source_reviews": len(source_review_examples),
        "groups": [{"report": r, "statement": s, "metric": m, **counts} for (r, s, m), counts in groups.items()],
    }
    assert statuses.get("approved", 0) == 0
    (root / "approval-assessment.json").write_text(json.dumps(
        {"summary": summary, "results": results, "source_review_examples": source_review_examples},
        indent=2, ensure_ascii=False, default=str), encoding="utf-8")
    print(json.dumps({key: val for key, val in summary.items() if key != "previous_validation"}, indent=2))


if __name__ == "__main__":
    main()
