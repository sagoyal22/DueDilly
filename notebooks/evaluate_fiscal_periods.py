"""Compare Task 6.4 with the saved extraction and Task 6.3 baselines."""

import argparse
import json
import re
from collections import Counter
from dataclasses import asdict, replace
from pathlib import Path

import pymupdf

from notebooks.evaluate_currency_units import OUTCOMES, locate_policy, read, without_timings
from notebooks.evaluate_entity_scope import json_value, locate_evidence
from src.financial.pipeline import extract_financial_document
from src.financial.taxonomy import ACCOUNTS_BY_CODE
from src.financial.validation import assess_observation
from src.financial.validation.currency_units import collect_unit_declarations, observation_target, resolve_currency_units
from src.financial.validation.entity_scope import collect_entity_scope_evidence, resolve_entity_scope
from src.financial.validation.fiscal_periods import (
    collect_fiscal_columns, collect_fiscal_declarations, verify_fiscal_period,
)
from src.financial.validation.models import ValidationEvidence, ValidationTarget

SAMPLE = (
    "property_plant_equipment", "revenue", "net_income", "basic_eps", "cf_cash_generated_from_operations",
    "cf_opening_cash", "cf_closing_cash", "cf_debt_reconciliation_opening", "cf_debt_reconciliation_repayments",
)


def locate_declaration(item, pdf):
    source = item.source
    page = pdf[source.page_number - 1]
    query = " ".join(source.excerpt.split())
    assert query in " ".join(page.get_text().split())
    matches = [block[:4] for block in page.get_text("blocks") if query in " ".join(block[4].split())]
    if len(matches) == 1:
        return replace(item, source=replace(source, bbox=matches[0]))
    boxes = page.search_for(query)
    if len(boxes) == 1:
        return replace(item, source=replace(source, bbox=tuple(boxes[0])))
    return item


def verify_sample(observations, columns, decisions, pdf):
    samples = []
    for code in SAMPLE:
        for designation in ("current", "comparative"):
            observation = next(o for o in observations if o.canonical_account_code == code
                               and o.period.column_context == designation)
            target = observation_target(observation)
            column = columns[replace(target, row_id=None)]
            decision = decisions[target]
            page = pdf[observation.source.page_number - 1]
            box = pymupdf.Rect(column.header.bbox) + (-2, -3, 2, 3)
            date_rects = page.search_for(" ".join(column.header.raw_text.split()))
            assert any(rect.intersects(box) for rect in date_rects), (code, designation, column.header)
            assert column.qualifier is not None
            query = "Year ended" if column.mode == "annual" else "As at"
            bounds = pymupdf.Rect(column.qualifier.bbox) + (-2, -3, 2, 3)
            assert len([rect for rect in page.search_for(query) if rect.intersects(bounds)]) >= 2
            label = observation.original_account_label
            if "opening" in code or code == "cf_debt_reconciliation_repayments":
                assert re.sub(r"\s+", " ", label).lower() in " ".join(page.get_text().lower().split()), code
            samples.append({"account": code, "column": designation, "page": page.number + 1,
                            "label": label, "raw_amount": observation.source.cell.raw_text,
                            "column_header": asdict(column.header), "decision": asdict(decision)})
    return samples


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--processed", type=Path, default=Path("data/processed"))
    root = parser.parse_args().processed
    prior = read(root / "entity-scope-assessment.json")
    prior_by_name = {report["report"]: report for report in prior["reports"]}
    units_by_name = {report["report"]: report for report in read(root / "currency-unit-assessment.json")["reports"]}
    outcomes = Counter(dict.fromkeys(OUTCOMES, 0))
    blocked, methods, assignments = Counter(), Counter(), Counter()
    groups, reports = {}, []
    approved = approval_blocked = 0
    for path in sorted((root / "financial").glob("*.json")):
        saved = read(path)
        run = extract_financial_document(saved["source_path"])
        payload = run.to_dict()
        for baseline in (saved["ingestion"], read(root / "ingestion" / path.name)):
            assert without_timings(payload["ingestion"]) == without_timings(baseline)
        assert payload["financial"] == saved["financial"]

        columns = collect_fiscal_columns(run.ingestion)
        with pymupdf.open(run.source_path) as pdf:
            units = locate_policy(collect_unit_declarations(run.ingestion), pdf)
            evidence = tuple(locate_evidence(item, pdf[item.source.page_number - 1])
                             for item in collect_entity_scope_evidence(run.ingestion))
            fiscal = tuple(locate_declaration(item, pdf) for item in collect_fiscal_declarations(run.ingestion))
            decisions = {}
            for observation in run.observations:
                target = observation_target(observation)
                decisions[target] = verify_fiscal_period(observation, columns.get(replace(target, row_id=None)), fiscal)
            samples = verify_sample(run.observations, columns, decisions, pdf)

        report_prior = prior_by_name[path.name]
        old_sets = {item["decision"]["target"]["statement_set_key"]: item["decision"] for item in report_prior["sets"]}
        identity = {}
        for group in run.ingestion.statement_sets:
            members = tuple(o for o in run.observations if o.source.statement_set_key == group.statement_set_key)
            result = resolve_entity_scope(run.document_id, group, evidence, members)
            assert json_value(asdict(result)) == old_sets[group.statement_set_key]
            identity[group.statement_set_key] = result

        results = []
        rows = zip(run.financial.records, report_prior["checks"], units_by_name[path.name]["assessments"], strict=True)
        for record, old, old_unit in rows:
            observation = record.observation
            resolution = resolve_currency_units(observation, units)
            assert json_value(asdict(resolution)) == old_unit["resolution"]
            target = ValidationTarget(resolution.target.document_id, resolution.target.statement_set_key)
            scope = tuple(ValidationEvidence(
                target, "scope", "explicit_source" if item.strength == "direct" else "source_context",
                item.kind, item.text, item.page_number, claim=item.scope,
            ) for item in record.scope_evidence)
            decision = decisions[resolution.target]
            result = assess_observation(observation, evidence=scope, currency_units=resolution,
                                        entity_scope=identity[observation.source.statement_set_key], fiscal_period=decision)
            approval_blocked += bool(result.blockers_for("calculation_approval"))
            for check, old_check in zip(result.checks, old["checks"], strict=True):
                assert check.policy.rule_id == old_check["policy"]["rule_id"]
                if check.policy.dimension != "period":
                    assert json_value(asdict(check)) == old_check
                outcomes[check.outcome] += 1
                if check.severity == "blocking":
                    blocked[check.policy.rule_id] += 1

            semantics = ACCOUNTS_BY_CODE[observation.canonical_account_code].period_semantics
            key = path.name, observation.statement_type, semantics
            groups.setdefault(key, Counter())[decision.status] += 1
            methods[decision.method] += 1
            assignments[f"{decision.status}:{decision.period.column_context}"] += 1
            results.append({"account": observation.canonical_account_code, "raw_value": observation.source.cell.raw_text,
                            "decision": asdict(decision), "checks": asdict(result)["checks"]})
        assert run.to_dict()["financial"] == saved["financial"]
        approved += run.financial.summary.approved
        reports.append({"report": path.name, "payload_parity": True, "previous_enrichment_parity": True,
                        "declarations": [asdict(item) for item in fiscal], "samples": samples, "results": results})

    assert len(reports) == 2 and approval_blocked == sum(map(len, (r["results"] for r in reports))) == 404
    assert approved == 0
    counts = prior["summary"]["blocking_occurrences"]
    summary = {
        "outcomes": outcomes, "blocking_occurrences": blocked, "blocking_total": sum(blocked.values()),
        "period_blockers_resolved": sum(counts.get(rule, 0) - blocked[rule]
                                       for rule in ("period.boundaries", "period.verification")),
        "approved": approved, "observations": approval_blocked, "methods": methods,
        "assignments": assignments, "groups": [
            {"report": name, "statement": stmt, "semantics": semantics, **counts}
            for (name, stmt, semantics), counts in groups.items()],
    }
    (root / "fiscal-period-assessment.json").write_text(
        json.dumps({"summary": summary, "reports": reports}, ensure_ascii=False, indent=2, default=str),
        encoding="utf-8",
    )
    print(json.dumps(summary, indent=2))


if __name__ == "__main__":
    main()
