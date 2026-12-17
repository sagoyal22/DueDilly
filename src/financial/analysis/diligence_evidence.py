"""Preserve validation findings as distinct provisional due diligence evidence."""

from copy import deepcopy
from dataclasses import asdict, dataclass, field

from src.database.financial_evidence import EvidenceLineageError, FinancialCitation, FindingParticipant, ValidationFinding
from src.financial.analysis.contracts import FindingReference
from src.financial.analysis.trend_risk import EvidenceMode
from src.financial.pipeline import _json_ready


@dataclass(frozen=True, slots=True)
class FindingSource:
    participant: FindingParticipant
    citations: tuple[FinancialCitation, ...]


@dataclass(frozen=True, slots=True)
class DiligenceFinding:
    reference: FindingReference
    mode: EvidenceMode
    family: str
    outcome: str | None
    result_key: str
    rule_id: str | None
    parent_result_no: int | None
    payload: dict
    sources: tuple[FindingSource, ...]
    arithmetic: dict
    provisional: bool = field(default=True, init=False)

    def to_dict(self):
        return _json_ready(asdict(self))


def collect_validation_evidence(
    findings: tuple[ValidationFinding, ...], *, mode: EvidenceMode, citations: tuple[FinancialCitation, ...] = (),
) -> tuple[DiligenceFinding, ...]:
    """Preserve each original finding once, without adding conclusions or selecting a version."""
    if not isinstance(mode, EvidenceMode):
        raise ValueError("Label the original runtime or benchmark evidence.")
    by_source = {}
    for citation in citations:
        key = citation.extraction_run_id, citation.cell_id
        by_source.setdefault(key, {})[citation.financial_record_id] = citation
    collected = {}
    for finding in findings:
        row = finding.result
        key = row.validation_run_id, row.result_no
        sources = []
        for participant in finding.participants:
            options = by_source.get((participant.extraction_run_id, participant.cell_id), {})
            choices = tuple(options[record_id] for record_id in sorted(options)
                            if participant.financial_record_id in (None, record_id))
            sources.append(FindingSource(participant, choices))
        preserved = DiligenceFinding(
            FindingReference(*key), mode, row.family, row.outcome, row.result_key, row.rule_id, row.parent_result_no,
            deepcopy(row.payload), tuple(sources), deepcopy(finding.arithmetic),
        )
        if collected.setdefault(key, preserved) != preserved:
            raise EvidenceLineageError("Validation evidence conflicts for one exact finding identity.")
    return tuple(collected[key] for key in sorted(collected))
