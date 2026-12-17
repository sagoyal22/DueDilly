"""Reconcile the two reviewed annual-report layouts and verify Task 6.6 parity."""

import argparse
import json
from collections import Counter, defaultdict
from dataclasses import asdict
from fractions import Fraction
from pathlib import Path

import pymupdf

from notebooks.evaluate_comparatives import build_inputs, get_reports
from notebooks.evaluate_currency_units import OUTCOMES, read
from notebooks.evaluate_entity_scope import json_value
from src.financial.validation import assess_observation
from src.financial.validation.comparative_analysis import analyze_comparatives
from src.financial.validation.currency_units import observation_target
from src.financial.validation.source_layout import collect_source_layouts
from src.financial.validation.reconciliation import (
    RULES, index_reconciliations, reconcile,
)

def review_layouts(items, pdf):
    """Keep the original independent PDF reader for the benchmark."""
    return collect_source_layouts(tuple(items), {page.number + 1: page.get_text() for page in pdf},
                                  evidence_method="reviewed_source_layout")

def audit_source_equations(results, paths):
    """Independently recover original glyphs and recompute representative residuals."""
    picked = {(r.context.document_id, r.context.designation, r.rule_id): r for r in results
              if r.rule_id in {"bs.equation", "pl.after_tax", "cf.net", "cf.rollforward"} and r.inputs}
    for doc, path in paths.items():
        with pymupdf.open(path) as pdf:
            for key, result in picked.items():
                if key[0] != doc:
                    continue
                residual = Fraction(0)
                for operand in result.inputs:
                    page = pdf[operand.page - 1]
                    box = pymupdf.Rect(operand.bbox)
                    matching = [word[4] for word in page.get_text("words")
                                if ((word[0] + word[2]) / 2, (word[1] + word[3]) / 2) in box]
                    assert matching == [operand.raw]
                    raw = operand.raw.replace(",", "").replace("−", "-")
                    if raw.startswith("(") and raw.endswith(")"):
                        raw = "-" + raw[1:-1]
                    residual += Fraction(raw) * Fraction(operand.factor) * operand.coefficient
                assert residual == Fraction(result.residual)
    return len(picked)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--processed", type=Path, default=Path("data/processed"))
    root = parser.parse_args().processed
    prior = {name: get_reports(root, file) for name, file in (
        ("normalization", "normalization-assessment.json"), ("currency", "currency-unit-assessment.json"),
        ("entity", "entity-scope-assessment.json"), ("fiscal", "fiscal-period-assessment.json"),
    )}
    original = read(root / "comparative-assessment.json")
    items, layouts, arguments, paths = [], [], {}, {}
    prior_checks = {}
    excluded = approved = 0
    for path in sorted((root / "financial").glob("*.json")):
        batch, _, run = build_inputs(root, path, prior, arguments)
        with pymupdf.open(run.source_path) as pdf:
            layouts.extend(review_layouts(batch, pdf))
        items.extend(batch)
        paths[run.document_id] = run.source_path
        for item, previous in zip(batch, prior["normalization"][path.name]["results"], strict=True):
            prior_checks[observation_target(item.observation)] = previous["checks"]
        excluded += run.financial.summary.excluded
        approved += run.financial.summary.approved
    items = tuple(items)
    assert len(paths) == 2 and len(items) == 404 and excluded == 614 and approved == 0
    assert json_value(asdict(analyze_comparatives(items))) == original["analysis"]
    results = reconcile(items, layouts=tuple(layouts))
    indexed = index_reconciliations(items, results)
    observations, outcomes = Counter(), Counter(dict.fromkeys(OUTCOMES, 0))
    blockers = Counter()
    for item in items:
        observation = item.observation
        target = observation_target(observation)
        result = assess_observation(observation, **arguments[target], reconciliation=indexed[target])
        assert result.blockers_for("calculation_approval")
        for check, previous in zip(result.checks, prior_checks[target], strict=True):
            outcomes[check.outcome] += 1
            if check.blocked_uses:
                blockers[check.policy.rule_id] += 1
            if check.policy.dimension != "accounting_consistency":
                assert json_value(asdict(check)) == previous
            else:
                observations[check.outcome] += 1

    grouped = defaultdict(Counter)
    for finding in results:
        key = (paths[finding.context.document_id].name, finding.context.statement, finding.context.designation)
        grouped[key][finding.outcome] += 1
    withheld_periods = {observation_target(item.observation) for item in items if item.fiscal.status != "verified"}
    addressed_by_incomplete_rules = {target for finding in results if finding.outcome == "unresolved_period"
                                     for target in finding.participants}
    summary = {
        "observations": len(items), "rules": len(RULES), "instances": len(results),
        "instance_outcomes": Counter(r.outcome for r in results),
        "reconciliation_checks": observations, "validation_outcomes": outcomes,
        "blockers": blockers, "blocking_total": sum(blockers.values()), "approved": approved, "excluded": excluded,
        "distinct_participants": len({target for r in results for target in r.participants}),
        "independently_checked_instances": audit_source_equations(results, paths),
        "incomplete_periods_in_unresolved_instances": len(withheld_periods & addressed_by_incomplete_rules),
        "by_report_statement_column": [
            {"report": report, "statement": statement, "column": designation, "outcomes": counts}
            for (report, statement, designation), counts in sorted(grouped.items())
        ],
    }
    (root / "reconciliation-assessment.json").write_text(json.dumps({
        "summary": summary, "rules": [asdict(rule) | {"description": rule.description} for rule in RULES],
        "results": [asdict(r) | {"severity": r.severity, "participant_count": len(r.participants),
                                 "source_report": paths[r.context.document_id].name} for r in results],
    }, ensure_ascii=False, indent=2, default=str), encoding="utf-8")
    print(json.dumps(summary, indent=2))


if __name__ == "__main__":
    main()
