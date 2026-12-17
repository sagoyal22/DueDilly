"""Evaluate source-document entity and scope decisions against saved Task 6.2 results."""

import argparse
import json
from collections import Counter
from dataclasses import asdict, replace
from pathlib import Path

import pymupdf

from notebooks.evaluate_currency_units import OUTCOMES, locate_policy, read, without_timings
from src.financial.pipeline import extract_financial_document
from src.financial.validation import assess_observation
from src.financial.validation.currency_units import collect_unit_declarations, resolve_currency_units
from src.financial.validation.entity_scope import collect_entity_scope_evidence, resolve_entity_scope
from src.financial.validation.models import ValidationEvidence, ValidationTarget


def locate_evidence(item, page):
    """Capture unrotated rectangles where the original excerpt has a unique source block."""
    evidence = item.source
    query = " ".join(evidence.excerpt.split())
    assert query in " ".join(page.get_text().split()), (page.number + 1, evidence.method, query)
    matches = [block[:4] for block in page.get_text("blocks") if query in " ".join(block[4].split())]
    if len(matches) == 1:
        return replace(item, source=replace(evidence, bbox=matches[0]))
    boxes = page.search_for(query)
    if len(boxes) == 1:
        return replace(item, source=replace(evidence, bbox=tuple(boxes[0])))
    return item


def json_value(value):
    return json.loads(json.dumps(value, default=str))


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--processed", type=Path, default=Path("data/processed"))
    root = parser.parse_args().processed
    baseline = read(root / "currency-unit-assessment.json")
    prior_by_name = {report["report"]: report for report in baseline["reports"]}
    outcomes = Counter(dict.fromkeys(OUTCOMES, 0))
    blocked, entities, methods = Counter(), set(), Counter()
    report_results = []
    approved = approval_blocked = 0
    for path in sorted((root / "financial").glob("*.json")):
        saved, prior = read(path), prior_by_name[path.name]
        run = extract_financial_document(saved["source_path"])
        payload = run.to_dict()
        for comparison in (saved["ingestion"], read(root / "ingestion" / path.name)):
            assert without_timings(payload["ingestion"]) == without_timings(comparison)
        assert payload["financial"] == saved["financial"]
        with pymupdf.open(run.source_path) as pdf:
            units = locate_policy(collect_unit_declarations(run.ingestion), pdf)
            sources = tuple(locate_evidence(item, pdf[item.source.page_number - 1])
                            for item in collect_entity_scope_evidence(run.ingestion))
        groups = {}
        for group in run.ingestion.statement_sets:
            members = tuple(o for o in run.observations if o.source.statement_set_key == group.statement_set_key)
            decision = resolve_entity_scope(run.document_id, group, sources, members)
            groups[group.statement_set_key] = decision
            if decision.entity_status == "verified":
                entities.add((decision.legal_company_name, decision.corporate_identity_number))
            methods.update(item.source.method for item in (*decision.entity_support, *decision.scope_support))
        assert len(groups) == len(run.ingestion.statement_sets)
        checks, counts = [], {}
        for record, old in zip(run.financial.records, prior["assessments"], strict=True):
            observation = record.observation
            resolution = resolve_currency_units(observation, units)
            assert json_value(asdict(resolution)) == old["resolution"]
            decision = groups[observation.source.statement_set_key]
            target = ValidationTarget(resolution.target.document_id, resolution.target.statement_set_key)
            scope = tuple(ValidationEvidence(
                target, "scope", "explicit_source" if item.strength == "direct" else "source_context",
                item.kind, item.text, item.page_number, claim=item.scope,
            ) for item in record.scope_evidence)
            result = assess_observation(observation, evidence=scope, currency_units=resolution,
                                        entity_scope=decision)
            approval_blocked += bool(result.blockers_for("calculation_approval"))
            for check, prior_check in zip(result.checks, old["checks"], strict=True):
                rule = check.policy.rule_id
                assert rule == prior_check["policy"]["rule_id"]
                if check.policy.dimension != "entity_scope":
                    assert json_value(asdict(check)) == prior_check
                outcomes[check.outcome] += 1
                if check.severity == "blocking":
                    blocked[rule] += 1
            checks.append(asdict(result))
            count = counts.setdefault(observation.source.statement_set_key, Counter())
            count.update(("observations", f"entity_{decision.entity_status}", f"scope_{decision.scope_status}",
                          f"original_{decision.ingestion_scope}", f"resolved_{decision.resolved_scope}"))
        assert run.to_dict()["financial"] == saved["financial"]
        approved += run.financial.summary.approved
        report_results.append({
            "report": path.name, "document_id": run.document_id, "payload_parity": True,
            "currency_unit_parity": True, "sets": [
                {"decision": asdict(decision), "verified_name_variants": decision.verified_name_variants,
                 "counts": counts.get(key, {})} for key, decision in groups.items()
            ], "checks": checks,
        })
    assert len(report_results) == 2 and approval_blocked == 404 and approved == 0
    prior_by_rule = baseline["summary"]["blocking_occurrences"]
    summary = {
        "outcomes": outcomes, "blocking_total": sum(blocked.values()), "blocking_occurrences": blocked,
        "entity_scope_blockers_resolved": sum(count - blocked[rule] for rule, count in prior_by_rule.items()
                                             if rule.startswith("entity_scope.")),
        "blocked_observations": approval_blocked, "approved": approved, "entities": sorted(entities),
        "supporting_evidence_by_method": methods,
    }
    (root / "entity-scope-assessment.json").write_text(
        json.dumps({"summary": summary, "reports": report_results}, indent=2, ensure_ascii=False),
        encoding="utf-8",
    )
    print(json.dumps(summary, indent=2))


if __name__ == "__main__":
    main()
