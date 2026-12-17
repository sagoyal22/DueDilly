"""Audit exact normalization against both original reports and prior assessments."""

import argparse
import json
from collections import Counter
from dataclasses import asdict, replace
from fractions import Fraction
from pathlib import Path

import pymupdf

from notebooks.evaluate_currency_units import OUTCOMES, locate_policy, read, without_timings
from notebooks.evaluate_entity_scope import json_value, locate_evidence
from notebooks.evaluate_fiscal_periods import locate_declaration
from src.financial.pipeline import extract_financial_document
from src.financial.validation import assess_observation
from src.financial.validation.currency_units import collect_unit_declarations, observation_target, resolve_currency_units
from src.financial.validation.entity_scope import collect_entity_scope_evidence, resolve_entity_scope
from src.financial.validation.fiscal_periods import (
    collect_fiscal_columns, collect_fiscal_declarations, verify_fiscal_period,
)
from src.financial.validation.models import ValidationEvidence, ValidationTarget
from src.financial.validation.normalizer import normalize_financial_value

SAMPLE = {
    "property_plant_equipment", "revenue", "net_income", "basic_eps", "diluted_eps",
    "cf_cash_generated_from_operations", "cf_foreign_exchange_adjustment",
    "cf_debt_reconciliation_opening", "cf_debt_reconciliation_repayments",
}


def verify_pdf_samples(rows, pdf):
    """Locate original glyphs and recompute selected results using rational arithmetic."""
    samples = []
    for observation, decision, fiscal in rows:
        source = observation.source
        page = pdf[source.page_number - 1]
        bounds = pymupdf.Rect(source.cell.bbox)
        tokens = tuple(word[4] for word in page.get_text("words")
                       if ((word[0] + word[2]) / 2, (word[1] + word[3]) / 2) in bounds)
        assert tokens == (source.cell.raw_text,)
        printed = tokens[0].replace(",", "")
        if printed.startswith("(") and printed.endswith(")"):
            printed = "-" + printed[1:-1]
        amount = Fraction(printed)
        value, trace = decision.value, decision.trace
        assert amount == Fraction(value.reported_amount)
        assert amount * Fraction(trace.factor) == Fraction(value.normalized_amount)
        assert Fraction(trace.displayed_increment) == Fraction(trace.factor) / 10 ** value.reported_scale
        if observation.canonical_account_code in {"basic_eps", "diluted_eps"}:
            assert trace.factor == 1 and value.normalized_unit.endswith("/share")
        samples.append({"account": observation.canonical_account_code, "page": source.page_number,
                        "column": fiscal.period.column_context, "period_status": fiscal.status,
                        "source_token": tokens[0], "decision": asdict(decision)})
    assert len(samples) == 2 * len(SAMPLE)
    return samples


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--processed", type=Path, default=Path("data/processed"))
    root = parser.parse_args().processed
    baseline = read(root / "fiscal-period-assessment.json")
    prior_fiscal = {report["report"]: report for report in baseline["reports"]}
    prior_units = {report["report"]: report for report in read(root / "currency-unit-assessment.json")["reports"]}
    prior_identity = {report["report"]: report for report in read(root / "entity-scope-assessment.json")["reports"]}
    outcomes = Counter(dict.fromkeys(OUTCOMES, 0))
    blocked, methods, units_count, factors, decisions, periods = (Counter() for _ in range(6))
    groups, reports = {}, []
    excluded = approved = approval_blocked = 0

    for path in sorted((root / "financial").glob("*.json")):
        saved = read(path)
        run = extract_financial_document(saved["source_path"])
        payload = run.to_dict()
        assert payload["financial"] == saved["financial"]
        for previous in (saved["ingestion"], read(root / "ingestion" / path.name)):
            assert without_timings(payload["ingestion"]) == without_timings(previous)
        excluded += run.financial.summary.excluded

        columns = collect_fiscal_columns(run.ingestion)
        with pymupdf.open(run.source_path) as pdf:
            currencies = locate_policy(collect_unit_declarations(run.ingestion), pdf)
            issuer = tuple(locate_evidence(item, pdf[item.source.page_number - 1])
                           for item in collect_entity_scope_evidence(run.ingestion))
            declarations = tuple(locate_declaration(item, pdf) for item in collect_fiscal_declarations(run.ingestion))

        identity = {}
        previous_sets = {item["decision"]["target"]["statement_set_key"]: item["decision"]
                         for item in prior_identity[path.name]["sets"]}
        for group in run.ingestion.statement_sets:
            members = tuple(o for o in run.observations if o.source.statement_set_key == group.statement_set_key)
            result = resolve_entity_scope(run.document_id, group, issuer, members)
            assert json_value(asdict(result)) == previous_sets[group.statement_set_key]
            identity[group.statement_set_key] = result

        results, sample_rows = [], []
        rows = zip(run.financial.records, prior_fiscal[path.name]["results"],
                   prior_units[path.name]["assessments"], strict=True)
        for record, old_fiscal, old_unit in rows:
            observation = record.observation
            currency = resolve_currency_units(observation, currencies)
            assert json_value(asdict(currency)) == old_unit["resolution"]
            target = observation_target(observation)
            fiscal = verify_fiscal_period(observation, columns.get(replace(target, row_id=None)), declarations)
            assert json_value(asdict(fiscal)) == old_fiscal["decision"]
            scope_target = ValidationTarget(target.document_id, target.statement_set_key)
            scope = tuple(ValidationEvidence(
                scope_target, "scope", "explicit_source" if item.strength == "direct" else "source_context",
                item.kind, item.text, item.page_number, claim=item.scope,
            ) for item in record.scope_evidence)
            decision = normalize_financial_value(observation, currency)
            result = assess_observation(observation, evidence=scope, currency_units=currency,
                                        entity_scope=identity[target.statement_set_key], fiscal_period=fiscal,
                                        normalization=decision)
            approval_blocked += bool(result.blockers_for("calculation_approval"))
            for check, old in zip(result.checks, old_fiscal["checks"], strict=True):
                rule = check.policy.rule_id
                assert rule == old["policy"]["rule_id"]
                if check.policy.dimension != "normalization":
                    assert json_value(asdict(check)) == old
                outcomes[check.outcome] += 1
                if check.severity == "blocking":
                    blocked[rule] += 1
            metric = observation.value.metric_kind
            groups.setdefault((path.name, observation.statement_type, metric), Counter())[decision.status] += 1
            decisions[decision.status] += 1
            periods[f"{decision.status}:{fiscal.status}"] += 1
            if decision.status == "normalized":
                trace = decision.trace
                assert trace.unit_evidence and trace.convention_evidence
                assert decision.value.reported_amount.as_tuple() == observation.value.reported_amount.as_tuple()
                assert decision.value.reported_scale == observation.value.reported_scale
                units_count[decision.value.normalized_unit] += 1
                methods[trace.method] += 1
                factors[str(trace.factor)] += 1
            if observation.canonical_account_code in SAMPLE:
                sample_rows.append((observation, decision, fiscal))
            results.append({"account": observation.canonical_account_code, "page": observation.source.page_number,
                            "period_status": fiscal.status, "decision": asdict(decision),
                            "checks": asdict(result)["checks"]})
        with pymupdf.open(run.source_path) as pdf:
            samples = verify_pdf_samples(sample_rows, pdf)
        assert run.to_dict()["financial"] == saved["financial"]
        approved += run.financial.summary.approved
        reports.append({"report": path.name, "payload_parity": True, "previous_enrichment_parity": True,
                        "results": results, "source_samples": samples})

    assert len(reports) == 2 and approval_blocked == sum(decisions.values()) == 404
    assert excluded == 614 and approved == 0
    old_blocked = baseline["summary"]["blocking_occurrences"]
    summary = {
        "observations": sum(decisions.values()), "decisions": decisions, "approved": approved, "excluded": excluded,
        "trace_count": sum(methods.values()), "methods": methods, "units": units_count, "factors": factors,
        "by_fiscal_status": periods, "outcomes": outcomes, "blocking_occurrences": blocked,
        "blocking_total": sum(blocked.values()),
        "normalization_blockers_resolved": sum(old_blocked.get(rule, 0) - blocked[rule]
                                               for rule in ("normalization.recorded", "normalization.trace")),
        "groups": [{"report": report, "statement": statement, "metric": metric, **counts}
                   for (report, statement, metric), counts in groups.items()],
    }
    (root / "normalization-assessment.json").write_text(
        json.dumps({"summary": summary, "reports": reports}, indent=2, ensure_ascii=False, default=str),
        encoding="utf-8",
    )
    print(json.dumps(summary, indent=2))


if __name__ == "__main__":
    main()
