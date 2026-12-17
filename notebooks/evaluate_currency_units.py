"""Compare Task 6.2 to the saved Task 5 and Task 6.1 evidence for local reports."""

import argparse
import json
from collections import Counter
from dataclasses import asdict, replace
from pathlib import Path

import pymupdf

from src.financial.pipeline import extract_financial_document
from src.financial.validation import assess_observation
from src.financial.validation.currency_units import collect_unit_declarations, resolve_currency_units
from src.financial.validation.models import ValidationEvidence, ValidationTarget

SAMPLE_ACCOUNTS = (
    "property_plant_equipment", "revenue", "net_income", "cf_cash_generated_from_operations",
    "cf_cash_breakdown_closing", "basic_eps", "diluted_eps",
)
OUTCOMES = ("passed", "failed", "unresolved", "not_applicable", "not_evaluated")
DECISION_STATES = ("verified", "unresolved", "conflicting", "not_applicable")


def read(path):
    return json.loads(path.read_text(encoding="utf-8"))


def without_timings(ingestion):
    return {
        **ingestion,
        "stages": [{k: v for k, v in stage.items() if k != "elapsed_seconds"} for stage in ingestion["stages"]],
        "metrics": {k: v for k, v in ingestion["metrics"].items() if k != "total_seconds"},
    }


def locate_policy(declarations, pdf):
    """Add bounds to text-only policy evidence when the source match is unique."""
    located = []
    for item in declarations:
        evidence = item.evidence
        if evidence.method == "presentation_currency_policy":
            page = pdf[evidence.page_number - 1]
            query = " ".join(evidence.excerpt.split())
            matches = [block[:4] for block in page.get_text("blocks") if query in " ".join(block[4].split())]
            if len(matches) == 1:
                item = replace(item, evidence=replace(evidence, bbox=matches[0]))
        located.append(item)
    return tuple(located)


def source_sample(observations, pdf):
    """Cross-check exact published tokens using PyMuPDF rather than table extraction."""
    sample = []
    for account in SAMPLE_ACCOUNTS:
        observation = next(item for item in observations if item.canonical_account_code == account)
        source = observation.source
        page = pdf[source.page_number - 1]
        bounds = pymupdf.Rect(source.cell.bbox)
        tokens = tuple(word[4] for word in page.get_text("words")
                       if ((word[0] + word[2]) / 2, (word[1] + word[3]) / 2) in bounds)
        assert tokens == (source.cell.raw_text,)
        if account.endswith("_eps"):
            row = next(text for text in source.evidence
                       if text.raw_text == observation.original_account_label)
            row_tokens = page.get_textbox(pymupdf.Rect(row.bbox) + (-1, -2, 1, 2))
            assert chr(8377) in row_tokens
        sample.append({"account": account, "page": source.page_number, "bbox": source.cell.bbox,
                       "original_label": observation.original_account_label, "source_tokens": tokens})
    return sample


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--processed", type=Path, default=Path("data/processed"))
    root = parser.parse_args().processed
    baseline = read(root / "financial-validation-assessment.json")
    prior_by_name = {item["report"]: item for item in baseline["reports"]}
    reports = []
    outcomes = Counter(dict.fromkeys(OUTCOMES, 0))
    blocked = Counter()
    groups = {}
    methods, multipliers = Counter(), Counter()
    approval_blocked = 0
    for file in sorted((root / "financial").glob("*.json")):
        saved = read(file)
        run = extract_financial_document(saved["source_path"])
        payload = run.to_dict()
        assert without_timings(payload["ingestion"]) == without_timings(saved["ingestion"])
        prior_ingestion = read(root / "ingestion" / file.name)
        assert without_timings(payload["ingestion"]) == without_timings(prior_ingestion)
        assert payload["financial"] == saved["financial"]
        prior = prior_by_name[file.name]
        assert len(run.observations) == len(prior["checks"])
        assessments = []
        with pymupdf.open(run.source_path) as pdf:
            declarations = locate_policy(collect_unit_declarations(run.ingestion), pdf)
            sample = source_sample(run.observations, pdf)
        for record, old in zip(run.financial.records, prior["checks"], strict=True):
            observation = record.observation
            resolution = resolve_currency_units(observation, declarations)
            target = ValidationTarget(resolution.target.document_id, resolution.target.statement_set_key)
            scope = tuple(ValidationEvidence(
                target, "scope", "explicit_source" if item.strength == "direct" else "source_context",
                item.kind, item.text, item.page_number, claim=item.scope,
            ) for item in record.scope_evidence)
            result = assess_observation(observation, evidence=scope, currency_units=resolution)
            approval_blocked += bool(result.blockers_for("calculation_approval"))
            assert asdict(result.target) == old["target"]
            for check, prior_check in zip(result.checks, old["checks"], strict=True):
                rule = check.policy.rule_id
                assert rule == prior_check["policy"]["rule_id"]
                if check.policy.dimension != "currency_units":
                    assert json.loads(json.dumps(asdict(check))) == prior_check
                outcomes[check.outcome] += 1
                if check.severity == "blocking":
                    blocked[rule] += 1
            group = groups.setdefault(
                (file.name, observation.statement_type, resolution.metric_kind),
                Counter({f"{field}_{status}": 0 for field in ("currency", "units", "convention")
                         for status in DECISION_STATES}),
            )
            group["observations"] += 1
            group["currency_applicable"] += resolution.currency.status != "not_applicable"
            for name, decision in (("currency", resolution.currency), ("units", resolution.units),
                                   ("convention", resolution.convention)):
                group[f"{name}_{decision.status}"] += 1
                methods.update((f"{name}:{item.evidence.method}" for item in decision.supporting))
            if resolution.multiplier is not None:
                multipliers[f"{resolution.metric_kind}:{resolution.multiplier}"] += 1
            assessments.append({"account": observation.canonical_account_code,
                                "page": observation.source.page_number,
                                "raw_amount": observation.source.cell.raw_text,
                                "resolution": asdict(resolution),
                                "checks": asdict(result)["checks"]})
        assert run.to_dict()["financial"] == saved["financial"] and not run.financial.summary.approved
        reports.append({"report": file.name, "document_id": run.document_id, "payload_parity": True,
                        "source_sample": sample, "declarations": [asdict(item) for item in declarations],
                        "assessments": assessments})
    assert len(reports) == 2 and approval_blocked == sum(len(report["assessments"]) for report in reports) == 404
    summary = {
        "outcomes": outcomes, "blocking_occurrences": blocked,
        "blocking_total": sum(blocked.values()),
        "blocking_occurrences_resolved": baseline["combined"]["blocking_issue_occurrences"] - sum(blocked.values()),
        "blocked_observations": approval_blocked, "approved": 0,
        "evidence_methods": methods, "multipliers": multipliers,
        "groups": [{"report": report, "statement": statement, "metric": metric, **counts}
                   for (report, statement, metric), counts in groups.items()],
    }
    (root / "currency-unit-assessment.json").write_text(
        json.dumps({"summary": summary, "reports": reports}, ensure_ascii=False, indent=2, default=str),
        encoding="utf-8",
    )
    print(json.dumps(summary, indent=2))


if __name__ == "__main__":
    main()
