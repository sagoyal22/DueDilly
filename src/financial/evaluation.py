"""Score explicit source annotations separately from extraction consistency."""

from collections import Counter
from dataclasses import dataclass
from decimal import Decimal, InvalidOperation
from math import isfinite
from typing import Iterable, Mapping

from src.financial.pipeline import FinancialPipelineResult
from src.financial.record_extractor import CellIdentity
from src.ingestion.statement_detector import StatementType
from src.ingestion.table_extractor import FinancialCell

_FIELDS = frozenset({
    "raw_value", "extraction_status", "eligible", "label", "statement_type", "amount", "reported_scale",
    "account", "mapping_status", "period_kind", "period_start", "period_end", "period_status",
    "column_context", "column_header", "instant_role", "scope", "metric_kind", "currency",
    "normalized_unit", "review_status", "note_reference",
})
_SLOT_FIELDS = {"raw_value", "extraction_status", "eligible"}


@dataclass(frozen=True)
class SourceAnnotation:
    """One independently located PDF value slot and the fields actually judged."""

    annotation_id: str
    document_id: str
    page: int
    anchor: tuple[float, float]
    expect_observation: bool
    expected: Mapping[str, object]
    source_excerpt: str
    notes: str = ""
    source_label: str | None = None
    source_column: str | None = None
    source_currency_unit_evidence: str | None = None
    context_required: bool = False

    def __post_init__(self) -> None:
        if (not self.annotation_id or not self.document_id or self.page < 1
                or len(self.anchor) != 2 or not all(map(isfinite, self.anchor))
                or not self.source_excerpt):
            raise ValueError("Annotation needs an ID, document, one-based PDF page, anchor and source excerpt.")
        if unknown := self.expected.keys() - _FIELDS:
            raise ValueError(f"Unknown annotation criteria: {sorted(unknown)}")
        if not self.expect_observation and self.expected.keys() - _SLOT_FIELDS:
            raise ValueError("Excluded annotations can judge source slot fields only.")
        if self.context_required and not self.expected.get("account"):
            raise ValueError("Contextual account annotations require an expected account.")
        if (amount := self.expected.get("amount")) is not None:
            try:
                valid = isinstance(amount, str) and Decimal(amount).is_finite()
            except InvalidOperation:
                valid = False
            if not valid:
                raise ValueError("Expected amounts must be finite Decimal strings.")


@dataclass(frozen=True)
class _Slot:
    identity: CellIdentity
    cell: FinancialCell
    scope: str


def _source_slots(result: FinancialPipelineResult) -> list[_Slot]:
    slots = []
    if result.ingestion:
        for statement in result.ingestion.financial_statements:
            for block in statement.blocks:
                for row in block.rows:
                    for cell in row.cells:
                        if cell.column_id.startswith("value_") or cell.eligibility is not None:
                            slots.append(_Slot(CellIdentity(
                                statement.document_id, statement.statement_set_key, statement.statement_id,
                                statement.statement_type, block.block_id, row.row_id, cell.column_id,
                                block.source_page,
                            ), cell, statement.reporting_scope))
    return slots


def _observation_identity(source, statement_type: StatementType) -> CellIdentity:
    return CellIdentity(source.document_id, source.statement_set_key, source.statement_id, statement_type,
                        source.block_id, source.row_id, source.cell.column_id, source.page_number)


def _at_anchor(annotation: SourceAnnotation, identity: CellIdentity, cell: FinancialCell) -> bool:
    if (annotation.document_id, annotation.page) != (identity.document_id, identity.page_number) or cell.bbox is None:
        return False
    x, y = annotation.anchor
    x0, y0, x1, y1 = cell.bbox
    return x0 <= x <= x1 and y0 <= y <= y1


def _criteria(record) -> dict:
    observation = record.observation
    value, period, source = observation.value, observation.period, observation.source
    return {
        "label": " ".join(observation.original_account_label.split()) if observation.original_account_label else None,
        "statement_type": observation.statement_type,
        "amount": str(value.reported_amount) if value.reported_amount is not None else None,
        "reported_scale": value.reported_scale, "account": observation.canonical_account_code,
        "mapping_status": record.mapping.status, "period_kind": period.kind,
        "period_start": period.start.isoformat() if period.start else None,
        "period_end": period.end.isoformat() if period.end else None, "period_status": record.period.status,
        "column_context": period.column_context, "column_header": period.header.raw_text if period.header else None,
        "instant_role": period.instant_role, "scope": observation.reporting_scope, "metric_kind": value.metric_kind,
        "currency": value.currency_code, "normalized_unit": value.normalized_unit,
        "review_status": observation.review_status, "note_reference": source.note_reference,
    }


def _agrees(field: str, expected, actual) -> bool:
    if field == "amount" and expected is not None and actual is not None:
        return Decimal(expected) == Decimal(actual)
    return expected == actual


def evaluate_financial_result(
    result: FinancialPipelineResult, annotations: Iterable[SourceAnnotation],
) -> dict:
    """Return JSON-ready agreement counts and whole-run consistency invariants."""
    references = tuple(annotations)
    if any(ref.document_id != result.document_id for ref in references):
        raise ValueError("Annotations must belong to the evaluated document.")
    if (len({ref.annotation_id for ref in references}) != len(references)
            or len({(ref.document_id, ref.page, ref.anchor) for ref in references}) != len(references)):
        raise ValueError("Annotation IDs and source anchors must be unique.")
    slots = _source_slots(result)
    financial = result.financial
    records = financial.records if financial else ()
    record_ids = [_observation_identity(r.observation.source, r.observation.statement_type) for r in records]
    metrics: dict[str, Counter] = {}
    findings = []
    coverage = Counter(dict.fromkeys((
        "source_slots_matched", "missing_source_slots", "ambiguous_source_slots", "expected_observations",
        "matched_observations", "missing_observations", "ambiguous_observation_locations",
        "unexpected_observations_at_anchors", "observations_compared_for_source_link",
        "observations_with_matching_source_link",
    ), 0))
    cases = []
    located = [
        ([i for i, slot in enumerate(slots) if _at_anchor(ref, slot.identity, slot.cell)],
         [i for i, (identity, record) in enumerate(zip(record_ids, records))
          if _at_anchor(ref, identity, record.observation.source.cell)])
        for ref in references
    ]
    source_uses = Counter(index for source, _ in located for index in source)
    observation_uses = Counter(index for _, predicted in located for index in predicted)
    for ref, (source, predicted) in zip(references, located):
        unique_source = len(source) == 1 and source_uses[source[0]] == 1
        unique_observation = len(predicted) == 1 and observation_uses[predicted[0]] == 1
        coverage["source_slots_matched"] += unique_source
        coverage["missing_source_slots"] += not source
        coverage["ambiguous_source_slots"] += bool(source) and not unique_source
        coverage["expected_observations"] += ref.expect_observation
        coverage["matched_observations"] += ref.expect_observation and unique_observation
        coverage["missing_observations"] += ref.expect_observation and not predicted
        coverage["ambiguous_observation_locations"] += ref.expect_observation and bool(predicted) and not unique_observation
        coverage["unexpected_observations_at_anchors"] += max(0, len(predicted) - int(ref.expect_observation))
        actual = {}
        if unique_source:
            cell = slots[source[0]].cell
            actual.update(raw_value=cell.raw_text, extraction_status=cell.status,
                          eligible=cell.eligibility.eligible if cell.eligibility else None)
        if ref.expect_observation and unique_observation:
            actual.update(_criteria(records[predicted[0]]))
        if ref.expect_observation and unique_source and unique_observation:
            coverage["observations_compared_for_source_link"] += 1
            if slots[source[0]].identity == record_ids[predicted[0]]:
                coverage["observations_with_matching_source_link"] += 1
            else:
                findings.append({"annotation": ref.annotation_id, "issue": "source_identity_mismatch"})
        if not unique_source or (ref.expect_observation and not unique_observation) or (not ref.expect_observation and predicted):
            findings.append({"annotation": ref.annotation_id, "issue": "source_or_observation_match_count",
                             "source_matches": len(source), "observation_matches": len(predicted),
                             "expected_observations": int(ref.expect_observation),
                             "unique_source": unique_source, "unique_observation": unique_observation})
        for key, expected in ref.expected.items():
            outcome = ("not_compared" if key not in actual else
                       "agreed" if _agrees(key, expected, actual[key]) else "disagreed")
            metric_keys = [key]
            if key == "account" and ref.context_required:
                metric_keys.append("contextual_account")
            if key in {"period_end", "period_start"}:
                metric_keys.append(f"{key}_{'unresolved' if expected is None else 'known'}")
            for metric_key in metric_keys:
                count = metrics.setdefault(metric_key, Counter())
                count.update(("annotated", outcome))
            if outcome == "disagreed":
                findings.append({"annotation": ref.annotation_id, "issue": key,
                                 "expected": expected, "actual": actual[key]})
        cases.append({"annotation": ref.annotation_id, "page": ref.page, "anchor": ref.anchor,
                      "source_excerpt": ref.source_excerpt, "source_label": ref.source_label,
                      "source_column": ref.source_column, "source_currency_unit_evidence": ref.source_currency_unit_evidence,
                      "notes": ref.notes, "source_matches": len(source), "observation_matches": len(predicted),
                      "expected": dict(ref.expected), "actual": actual})
    slot_by_id = {slot.identity: slot for slot in slots}
    eligible = Counter(slot.identity for slot in slots if slot.cell.eligibility and slot.cell.eligibility.eligible)
    excluded = Counter(slot.identity for slot in slots if not (slot.cell.eligibility and slot.cell.eligibility.eligible))
    assembled = Counter(record_ids)
    failed = Counter(failure.identity for failure in financial.failures) if financial else Counter()
    exclusions = Counter(exclusion.identity for exclusion in financial.exclusions) if financial else Counter()
    safeguards = {
        "eligible_slots": eligible.total(),
        "eligible_slots_assembled": (eligible & assembled).total(),
        "eligible_accounting_matches": eligible == assembled + failed,
        "ineligible_slots": excluded.total(),
        "ineligible_slots_accounted_for": (excluded & exclusions).total(),
        "exclusion_accounting_matches": excluded == exclusions,
        "duplicate_ingestion_identities": len(slots) - len(slot_by_id),
        "invalid_observation_promotions": (assembled - eligible).total(),
        "unsupported_approvals": sum(r.observation.review_status == "approved" for r in records),
        "missing_values_converted_to_zero": sum(
            identity in slot_by_id and slot_by_id[identity].cell.status in {"empty", "dash", "failed", "ambiguous"}
            and record.observation.value.reported_amount == Decimal(0)
            for identity, record in zip(record_ids, records)
        ),
        "changed_source_scope": sum(
            identity in slot_by_id and slot_by_id[identity].scope != record.observation.reporting_scope
            for identity, record in zip(record_ids, records)
        ),
        "changed_raw_source_cell": sum(
            identity in slot_by_id and slot_by_id[identity].cell != record.observation.source.cell
            for identity, record in zip(record_ids, records)
        ),
        "premature_currency_unit_or_normalization_fields": sum(
            any(field is not None for field in (r.observation.value.currency_code,
                                                r.observation.value.unit_multiplier,
                                                r.observation.value.normalized_unit,
                                                r.observation.value.normalized_amount))
            for r in records
        ),
    }
    return {
        "document_id": result.document_id, "benchmark_size": len(references),
        "coverage": dict(coverage),
        "metrics": {key: {"annotated": c["annotated"], "compared": c["agreed"] + c["disagreed"],
                          "agreed": c["agreed"], "disagreed": c["disagreed"], "not_compared": c["not_compared"]}
                    for key, c in metrics.items()},
        "consistency_checks": safeguards, "findings": findings, "source_cases": cases,
    }
