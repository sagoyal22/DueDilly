"""Audit comparative groups against both original PDFs and saved enrichment baselines."""

import argparse
import json
from collections import Counter
from dataclasses import asdict, replace
from pathlib import Path

import pymupdf

from notebooks.evaluate_currency_units import locate_policy, read, without_timings
from notebooks.evaluate_entity_scope import json_value, locate_evidence
from notebooks.evaluate_fiscal_periods import locate_declaration
from src.financial.period_resolver import parse_reporting_date
from src.financial.pipeline import extract_financial_document
from src.financial.validation import assess_observation
from src.financial.validation.comparative_analysis import ComparativeInput, analyze_comparatives
from src.financial.validation.currency_units import collect_unit_declarations, observation_target, resolve_currency_units
from src.financial.validation.entity_scope import collect_entity_scope_evidence, resolve_entity_scope
from src.financial.validation.fiscal_periods import collect_fiscal_columns, collect_fiscal_declarations, verify_fiscal_period
from src.financial.validation.models import ValidationEvidence, ValidationTarget
from src.financial.validation.normalizer import normalize_financial_value

SAMPLE_ACCOUNTS = {
    "revenue", "property_plant_equipment", "basic_eps", "diluted_eps", "cf_closing_cash",
    "cf_foreign_exchange_adjustment", "cf_government_grant_amortisation",
}


def get_reports(root, name):
    artifact = read(root / name)
    return {entry["report"]: entry for entry in artifact["reports"]}


def build_inputs(root, path, prior, validation_arguments=None):
    saved = read(path)
    run = extract_financial_document(saved["source_path"])
    payload = run.to_dict()
    assert payload["financial"] == saved["financial"]
    for expected in (saved["ingestion"], read(root / "ingestion" / path.name)):
        assert without_timings(payload["ingestion"]) == without_timings(expected)
    with pymupdf.open(run.source_path) as pdf:
        currency_evidence = locate_policy(collect_unit_declarations(run.ingestion), pdf)
        entity_evidence = tuple(locate_evidence(item, pdf[item.source.page_number - 1])
                                for item in collect_entity_scope_evidence(run.ingestion))
        fiscal_evidence = tuple(locate_declaration(item, pdf) for item in collect_fiscal_declarations(run.ingestion))
    columns = collect_fiscal_columns(run.ingestion)
    old_sets = {item["decision"]["target"]["statement_set_key"]: item["decision"]
                for item in prior["entity"][path.name]["sets"]}
    sets = {}
    for group in run.ingestion.statement_sets:
        key = group.statement_set_key
        members = tuple(member for member in run.observations if member.source.statement_set_key == key)
        identity = resolve_entity_scope(run.document_id, group, entity_evidence, members)
        assert json_value(asdict(identity)) == old_sets[key]
        sets[key] = identity, parse_reporting_date(group.period_end or "")
    rows = zip(run.financial.records, prior["currency"][path.name]["assessments"], prior["fiscal"][path.name]["results"],
               prior["normalization"][path.name]["results"], strict=True)
    inputs, accounts = [], Counter()
    for record, old_currency, old_period, old_normal in rows:
        observation = record.observation
        target = observation_target(observation)
        currency = resolve_currency_units(observation, currency_evidence)
        period = verify_fiscal_period(observation, columns.get(replace(target, row_id=None)), fiscal_evidence)
        normal = normalize_financial_value(observation, currency)
        assert json_value(asdict(currency)) == old_currency["resolution"]
        assert json_value(asdict(period)) == old_period["decision"]
        assert json_value(asdict(normal)) == old_normal["decision"]
        identity, reporting_end = sets[target.statement_set_key]
        set_target = ValidationTarget(target.document_id, target.statement_set_key)
        scope = tuple(ValidationEvidence(
            set_target, "scope", "explicit_source" if item.strength == "direct" else "source_context",
            item.kind, item.text, item.page_number, claim=item.scope,
        ) for item in record.scope_evidence)
        result = assess_observation(observation, evidence=scope, currency_units=currency, entity_scope=identity,
                                    fiscal_period=period, normalization=normal)
        assert json_value(asdict(result)["checks"]) == old_normal["checks"]
        assert result.blockers_for("calculation_approval")
        accounts.update(check.outcome for check in result.checks if check.policy.rule_id == "account.context")
        if validation_arguments is not None:
            validation_arguments[target] = dict(evidence=scope, currency_units=currency, entity_scope=identity,
                                                fiscal_period=period, normalization=normal)
        inputs.append(ComparativeInput(observation, identity, period, normal, reporting_end))
    assert run.to_dict()["financial"] == saved["financial"]
    return inputs, accounts, run


def verify_sources(analysis, paths):
    """Check representative comparison labels and raw tokens in the original PDFs."""
    samples = []
    for document_id, path in paths.items():
        members = {}
        for group in analysis.groups:
            for pair in group.comparisons:
                if group.key.account in SAMPLE_ACCOUNTS or "discrepancy" in pair.relationship:
                    for member in (pair.left, pair.right):
                        if member.target.document_id == document_id:
                            members[member.target] = member
        with pymupdf.open(path) as pdf:
            for member in members.values():
                page = pdf[member.page - 1]
                where = pymupdf.Rect(member.bbox)
                tokens = tuple(word[4] for word in page.get_text("words")
                               if ((word[0] + word[2]) / 2, (word[1] + word[3]) / 2) in where)
                assert tokens == (member.raw,), (member.label, tokens, member.raw)
                if member.source_account in {"cf_foreign_exchange_adjustment", "cf_government_grant_amortisation"}:
                    assert " ".join(member.label.split()) in " ".join(page.get_text().split())
                samples.append({"target": asdict(member.target), "page": member.page, "label": member.label,
                                "raw": member.raw})
    return samples


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--processed", type=Path, default=Path("data/processed"))
    root = parser.parse_args().processed
    prior = {name: get_reports(root, file) for name, file in (
        ("normalization", "normalization-assessment.json"), ("currency", "currency-unit-assessment.json"),
        ("entity", "entity-scope-assessment.json"), ("fiscal", "fiscal-period-assessment.json"),
    )}
    inputs, paths, report_names = [], {}, {}
    old = read(root / "normalization-assessment.json")["summary"]
    checks = Counter()
    excluded = approved = 0
    for path in sorted((root / "financial").glob("*.json")):
        batch, outcomes, run = build_inputs(root, path, prior)
        inputs.extend(batch)
        checks.update(outcomes)
        paths[run.document_id] = run.source_path
        report_names[run.document_id] = path.name
        excluded += run.financial.summary.excluded
        approved += run.financial.summary.approved
    assert len(paths) == 2 and len(inputs) == 404 and excluded == 614 and approved == 0

    analysis = analyze_comparatives(tuple(inputs))
    samples = verify_sources(analysis, paths)
    groups = analysis.groups
    pairs = [pair for group in groups for pair in group.comparisons]
    grouped = Counter()
    for group in groups:
        grouped[(group.key.statement, "candidate_groups")] += 1
        for pair in group.comparisons:
            grouped[(group.key.statement, pair.relationship)] += 1
    reports = {}
    for document_id, name in report_names.items():
        members = [item for group in groups for item in group.members if item.target.document_id == document_id]
        reports[name] = {
            "eligible": len(members),
            "withheld": sum(item.target.document_id == document_id for item in analysis.withheld),
            "within_document_pairs": sum(pair.left.target.document_id == pair.right.target.document_id == document_id
                                         for pair in pairs),
        }
    summary = {
        "observations": len(inputs), "eligible": sum(len(group.members) for group in groups),
        "withheld": len(analysis.withheld), "groups": len(groups),
        "single_groups": sum(len(group.members) == 1 for group in groups),
        "multi_groups": sum(len(group.members) > 1 for group in groups),
        "comparable_groups": sum(any(pair.comparable for pair in group.comparisons) for group in groups),
        "noncomparable_multi_groups": sum(bool(group.comparisons) and not any(p.comparable for p in group.comparisons)
                                          for group in groups),
        "cross_document_groups": sum(len({item.target.document_id for item in group.members}) > 1 for group in groups),
        "within_document_pairs": sum(pair.left.target.document_id == pair.right.target.document_id for pair in pairs),
        "pairs": len(pairs), "comparable_pairs": sum(pair.comparable for pair in pairs),
        "noncomparable_pairs": sum(not pair.comparable for pair in pairs),
        "exact_agreements": sum(pair.absolute_difference == 0 for pair in pairs),
        "numerical_discrepancies": sum(pair.absolute_difference is not None and pair.absolute_difference != 0 for pair in pairs),
        "possible_display_rounding": sum(pair.possible_display_rounding for pair in pairs),
        "reclassification_candidates": len(analysis.reclassifications),
        "source_confirmed_revisions": sum(pair.relationship.startswith("source_confirmed_") for pair in pairs),
        "unresolved_discrepancies": sum("cause_unconfirmed" in pair.review_reasons for pair in pairs),
        "repeated_source_references": len(analysis.repeated_references),
        "relationships": Counter(pair.relationship for pair in pairs),
        "account_context_reassessed": 0, "account_context_blockers_resolved": 0,
        "existing_account_context_outcomes": checks,
        "validation_outcomes": old["outcomes"], "remaining_blockers": old["blocking_total"],
        "approved": approved, "excluded": excluded, "source_sample_size": len(samples),
        "by_statement": [{"statement": statement, "kind": kind, "count": count}
                         for (statement, kind), count in sorted(grouped.items())],
        "reports": reports,
    }
    (root / "comparative-assessment.json").write_text(
        json.dumps({"summary": summary, "analysis": asdict(analysis), "source_samples": samples},
                   ensure_ascii=False, indent=2, default=str), encoding="utf-8",
    )
    print(json.dumps(summary, indent=2))


if __name__ == "__main__":
    main()
