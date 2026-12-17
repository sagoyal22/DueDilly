"""Verify account context against source evidence independently of extraction mapping."""

import re
from dataclasses import dataclass, replace
from typing import Literal

from src.financial.account_mapper import AccountMappingDecision, map_account
from src.financial.models import FinancialObservation
from src.financial.validation.currency_units import observation_target
from src.financial.validation.models import ValidationEvidence, ValidationTarget


@dataclass(frozen=True)
class AccountContextEvidence:
    """A source-bound account interpretation and independently located headings."""

    account_code: str
    row: ValidationEvidence
    headings: tuple[ValidationEvidence, ...] = ()


@dataclass(frozen=True)
class AccountContextDecision:
    target: ValidationTarget
    account_code: str | None
    status: Literal["passed", "failed", "unresolved"]
    reason: str
    evidence: tuple[ValidationEvidence, ...] = ()


def verify_account_context(
    observation: FinancialObservation, mapping: AccountMappingDecision,
    attestations: tuple[AccountContextEvidence, ...] = (),
) -> AccountContextDecision:
    target = observation_target(observation)
    account = observation.canonical_account_code

    def result(status, reason, evidence=()):
        return AccountContextDecision(target, account, status, reason, evidence)

    if (mapping.canonical_account_code != account or mapping.status != "mapped"
            or observation.mapping_status != "mapped" or not account
            or mapping.evidence.original_label != observation.original_account_label
            or mapping.evidence.statement_type != observation.statement_type
            or mapping.canonical_account.metric_kind != observation.value.metric_kind
            or mapping.evidence.row_kind != "account"):
        return result("failed", "Mapping evidence conflicts with the observation.")
    if observation.ambiguity_indicators:
        return result("unresolved", "Original source ambiguity requires separate review.")
    if not attestations:
        return result("unresolved", "Independent row and context evidence is unavailable.")

    all_evidence = tuple(dict.fromkeys(e for item in attestations for e in (item.row, *item.headings)))
    if any(e.target != target or e.page_number != observation.source.page_number
           or e.basis != "explicit_source" or e.bbox is None for e in all_evidence):
        return result("unresolved", "Independent evidence is missing source attribution or bounds.", all_evidence)
    if any(item.account_code != account for item in attestations):
        return result("failed", "Independently reviewed account conflicts with the mapping.", all_evidence)
    for item in attestations:
        if (" ".join(item.row.excerpt.split()) != " ".join((observation.original_account_label or "").split())
                or item.row.claim != account or not any(
                    box.raw_text == item.row.excerpt and box.bbox == item.row.bbox
                    for box in observation.source.evidence
                )):
            return result("failed", "Reviewed label or its location disagrees with the original row.", all_evidence)
        if any(not any(fragment.raw_text == heading.excerpt and fragment.bbox == heading.bbox
                       for fragment in observation.source.evidence)
               or heading.bbox[1] >= item.row.bbox[1] for heading in item.headings):
            return result("unresolved", "Reviewed headings are not linked to the source row.", all_evidence)
        # Replay the mapper using only independently confirmed headings. Do
        # not reuse its inferred category path or inferred table context.
        confirmed = tuple(e.excerpt for e in item.headings)
        table = None
        if observation.statement_type == "cash_flow":
            for heading in confirmed:
                if re.search(r"^cash and cash equivalents\s+reported under note", heading, re.I):
                    table = "cash_components"
                elif heading.casefold().strip() == "net debt reconciliation":
                    table = "borrowings_reconciliation"
            if table is None and any(re.match(r"cash flows? from", heading, re.I) for heading in confirmed):
                table = "primary"
        # Cash-flow headings can establish ownership without making a
        # roll-forward row a member of an operating or financing category.
        active_headings = () if observation.statement_type == "cash_flow" else confirmed
        replay = map_account(replace(mapping.evidence, category_path=(), neighboring_headings=active_headings,
                                     table_context=table, line_kind=None))
        if replay.canonical_account_code != account:
            if replay.canonical_account_code or replay.reason in {
                "conflicting_category_context", "context_conflicts_with_alias",
            }:
                return result("failed", "Verified headings contradict the account hierarchy.", all_evidence)
            return result("unresolved", "Verified source context does not disambiguate the account.", all_evidence)

        if mapping.evidence.table_context == "primary" and any(
            candidate.startswith(("cf_cash_breakdown_", "cf_debt_reconciliation_"))
            for candidate in mapping.candidate_codes if candidate != account
        ):
            if not any("cash flow from" in heading.lower() or "cash flows from" in heading.lower()
                       for heading in confirmed):
                return result("unresolved", "Primary versus supporting context needs a source heading.", all_evidence)
    return result("passed", "Independent source label and applicable context support the account.", all_evidence)
