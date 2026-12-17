"""Conservative account attestations from original extracted page text."""

import re

from src.financial.models import FinancialObservation
from src.financial.validation.account_context import AccountContextEvidence
from src.financial.validation.currency_units import observation_target
from src.financial.validation.models import ValidationEvidence


_PROFILES = {
    "revenue": ("profit_and_loss", r"statement of profit and loss for the year ended .+",
                r"(?:i\. )?income", r"revenue from operations", r"(?:ii\. )?total income"),
    "cf_operating_cash": ("cash_flow", r"statement of cash flows for the year ended .+",
                          r"cash flows? from operating activities",
                          r"net cash (?:inflow/\(outflow\)|from|generated from|used in) (?:from )?operating activities",
                          r"cash flows? from investing activities"),
}


def source_account_context(
    observation: FinancialObservation, *, document_id: str, page_number: int, page_text: str,
) -> tuple[AccountContextEvidence, ...]:
    """Match one ordered primary statement section and verify its bounded fragments."""
    source = observation.source
    code = observation.canonical_account_code
    if (code not in _PROFILES or observation.mapping_status != "mapped" or observation.ambiguity_indicators
            or (document_id, page_number) != (source.document_id, source.page_number)):
        return ()
    statement, title, heading, row, boundary = _PROFILES[code]
    if observation.statement_type != statement or not observation.original_account_label:
        return ()

    def normalize(value):
        return " ".join(value.casefold().split())

    lines = tuple(normalize(line) for line in page_text.splitlines() if line.strip())
    indices = tuple(tuple(i for i, line in enumerate(lines) if re.fullmatch(pattern, line))
                    for pattern in (title, heading, row, boundary))
    if any(len(matches) != 1 for matches in indices):
        return ()
    start, section, account, end = (matches[0] for matches in indices)
    if not start < section < account < end or lines[account] != normalize(observation.original_account_label):
        return ()
    competing = r"(?:statement of .+|cash flows? from .+|(?:i+\.|iv\.|v\.)?\s*(?:other comprehensive income|total income))"
    if any(re.fullmatch(competing, line) for line in lines[section + 1:account]):
        return ()

    section_labels = {lines[section]}
    if re.fullmatch(r"[ivx]+\.", lines[section - 1]):
        section_labels.add(f"{lines[section - 1]} {lines[section]}")
    fragments = tuple(tuple(fragment for fragment in source.evidence if normalize(fragment.raw_text) in labels)
                      for labels in (section_labels, {lines[account]}))
    if any(len(matches) != 1 for matches in fragments):
        return ()
    (section_fragment,), (row_fragment,) = fragments
    if (source.cell.bbox is None or section_fragment.bbox[3] > row_fragment.bbox[1]
            or max(source.cell.bbox[1], row_fragment.bbox[1]) >= min(source.cell.bbox[3], row_fragment.bbox[3])):
        return ()
    target = observation_target(observation)

    def evidence(fragment):
        return ValidationEvidence(target, "account_context", "explicit_source", "recognized_primary_statement_section",
                                  fragment.raw_text, page_number, fragment.bbox, claim=code)

    return (AccountContextEvidence(code, evidence(row_fragment), (evidence(section_fragment),)),)
