"""Evaluate the production validation workflow with and without explicit benchmark evidence."""

import json
from collections import Counter
from dataclasses import asdict
from pathlib import Path

import pymupdf

from notebooks.evaluate_approval import finding_restrictions, independent_evidence
from notebooks.evaluate_comparatives import get_reports
from notebooks.evaluate_currency_units import locate_policy, read, without_timings
from notebooks.evaluate_entity_scope import json_value, locate_evidence
from notebooks.evaluate_fiscal_periods import locate_declaration
from notebooks.evaluate_reconciliation import review_layouts
from src.financial.validation.comparative_analysis import ComparativeInput
from src.financial.validation.currency_units import collect_unit_declarations, observation_target
from src.financial.validation.entity_scope import collect_entity_scope_evidence, resolve_entity_scope
from src.financial.validation.fiscal_periods import collect_fiscal_declarations
from src.financial.validation.pipeline import DocumentEvidence, ValidationInputs, validate_financial_results, validate_pdfs
from src.financial.validation.reconciliation import reconcile

ROOT = Path("data/processed")


def benchmark_inputs(runtime, annotations):
    documents, contexts, batch, layouts = {}, {}, [], []
    runtime_rows = {row.target: row for row in runtime.observations}
    for doc in runtime.documents:
        key, ingestion = doc.document_id, doc.ingestion
        report_items = []
        with pymupdf.open(doc.source_path) as pdf:
            units = locate_policy(collect_unit_declarations(ingestion), pdf)
            entity = tuple(locate_evidence(item, pdf[item.source.page_number - 1])
                           for item in collect_entity_scope_evidence(ingestion))
            periods = tuple(locate_declaration(item, pdf) for item in collect_fiscal_declarations(ingestion))
            for record in doc.financial.records:
                contexts[observation_target(record.observation)] = independent_evidence(record, annotations, pdf)
            documents[key] = DocumentEvidence(units, entity, periods)
            for group in ingestion.statement_sets:
                members = tuple(obs for obs in doc.observations if obs.source.statement_set_key == group.statement_set_key)
                identity = resolve_entity_scope(key, group, entity, members)
                for obs in members:
                    row = runtime_rows[observation_target(obs)]
                    report_items.append(ComparativeInput(obs, identity, row.fiscal_period, row.normalization))
            layouts.extend(review_layouts(report_items, pdf))
        batch.extend(report_items)
    # Prepare the historical finding IDs using the same source-backed layout evidence.
    accounting = reconcile(tuple(batch), layouts=tuple(layouts))
    curated = finding_restrictions(runtime.comparatives, tuple(batch), accounting)
    labels = {}
    for group in runtime.comparatives.groups:
        for pair in group.comparisons:
            if pair.relationship == "cross_report_discrepancy":
                matching = [item.finding_id for item in curated[pair.left.target] if "comparison" in item.uses]
                if len(matching) == 1:
                    labels[pair.finding_id] = matching[0]
    return ValidationInputs(documents=documents, account_context=contexts, comparison_labels=labels, layouts=tuple(layouts),
                            use_restrictions=tuple(item for items in curated.values() for item in items))


def assert_parity(result, baselines):
    for doc in result.documents:
        saved = baselines[doc.document_id]
        payload = doc.to_dict()
        assert payload["financial"] == saved["financial"]
        assert without_timings(payload["ingestion"]) == without_timings(saved["ingestion"])
    expected_approval = read(ROOT / "approval-assessment.json")
    expected = {tuple(item["target"].values()): item for item in expected_approval["results"]}
    for row in result.observations:
        assert json_value(asdict(row.review)) == expected[tuple(asdict(row.target).values())]
    currencies = get_reports(ROOT, "currency-unit-assessment.json")
    fiscal = get_reports(ROOT, "fiscal-period-assessment.json")
    units_by_target = {}
    periods_by_target = {}
    for file_name, report in currencies.items():
        units_by_target.update((tuple(item["resolution"]["target"].values()), item["resolution"])
                               for item in report["assessments"])
        periods_by_target.update((tuple(item["decision"]["target"].values()), item["decision"])
                                 for item in fiscal[file_name]["results"])
    for row in result.observations:
        key = tuple(asdict(row.target).values())
        assert json_value(asdict(row.currency_units)) == units_by_target[key]
        assert json_value(asdict(row.fiscal_period)) == periods_by_target[key]
    identities = get_reports(ROOT, "entity-scope-assessment.json")
    expected_identity = {(row["decision"]["target"]["document_id"], row["decision"]["target"]["statement_set_key"]):
                         row["decision"] for report in identities.values() for row in report["sets"]}
    assert all(json_value(asdict(identity)) == expected_identity[identity.target.document_id, identity.target.statement_set_key]
               for identity in result.entities)
    normalization = get_reports(ROOT, "normalization-assessment.json")
    traces = {tuple(row["decision"]["target"].values()): row["decision"]
              for report in normalization.values() for row in report["results"]}
    assert all(json_value(asdict(row.normalization)) == traces[tuple(asdict(row.target).values())]
               for row in result.observations)
    assert json_value(asdict(result.comparatives)) == read(ROOT / "comparative-assessment.json")["analysis"]
    assert [json_value(asdict(item)) for item in result.reconciliations] == [
        {key: val for key, val in row.items() if key not in {"severity", "participant_count", "source_report"}}
        for row in read(ROOT / "reconciliation-assessment.json")["results"]
    ]
    assert result.metrics.validation_outcomes == expected_approval["summary"]["validation_outcomes"]


def without_runtime(result):
    payload = result.to_dict()
    for doc in payload["documents"]:
        doc["ingestion"] = without_timings(doc["ingestion"])
        doc["metrics"] = {key: value for key, value in doc["metrics"].items() if not key.endswith("_seconds")}
        doc["financial_stage"].pop("elapsed_seconds")
    for stage in payload["stages"]:
        stage.pop("seconds")
    payload["metrics"] = {key: value for key, value in payload["metrics"].items() if not key.endswith("_seconds")}
    return payload


def measure(result):
    restrictions = Counter(use for row in result.observations for finding in row.review.use_restrictions
                           for use in finding.uses)
    return {
        "status": result.status, "metrics": asdict(result.metrics), "stages": [asdict(item) for item in result.stages],
        "validation_blocking_occurrences": sum(result.metrics.validation_blockers.values()),
        "readiness_blocking_occurrences": sum(result.metrics.readiness_blockers.values()),
        "review_restrictions": restrictions, "withheld_source_slots": result.metrics.exclusions,
        "reclassification_candidates": len(result.comparatives.reclassifications),
        "transformation_traces": sum(bool(row.normalization.trace) for row in result.observations),
        "warnings": result.warnings, "errors": [asdict(item) for item in result.errors],
    }


def main():
    baselines = {}
    for path in sorted((ROOT / "financial").glob("*.json")):
        saved = read(path)
        assert without_timings(saved["ingestion"]) == without_timings(read(ROOT / "ingestion" / path.name))
        baselines[saved["document_id"]] = saved
    paths = tuple(saved["source_path"] for saved in baselines.values())
    runtime = validate_pdfs(paths)
    assert runtime.status == "completed_with_unresolved" and not runtime.errors
    repeated_runtime = validate_pdfs(paths)
    assert without_runtime(runtime) == without_runtime(repeated_runtime)
    evidence = benchmark_inputs(runtime, read(ROOT / "financial-ground-truth.json")["annotations"])
    benchmark = validate_financial_results(runtime.documents, evidence=evidence)
    repeated_benchmark = validate_financial_results(runtime.documents, evidence=evidence)
    assert benchmark.status == "completed_with_unresolved" and not benchmark.errors
    assert without_runtime(benchmark) == without_runtime(repeated_benchmark)
    assert_parity(benchmark, baselines)
    output = ROOT / "validation"
    output.mkdir(parents=True, exist_ok=True)
    report = {"schema_version": 1, "equivalent_input_parity": True, "reproducible_without_timings": True,
              "runtime": [measure(runtime), measure(repeated_runtime)],
              "benchmark_assisted": [measure(benchmark), measure(repeated_benchmark)]}
    for name, data in (("runtime", runtime.to_dict()), ("benchmark", benchmark.to_dict()), ("evaluation", report)):
        (output / f"{name}.json").write_text(json.dumps(data, indent=2, ensure_ascii=True, allow_nan=False), encoding="utf-8")
    print(json.dumps(report, indent=2))


if __name__ == "__main__":
    main()
