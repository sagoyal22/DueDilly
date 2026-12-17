"""Verify the reporting identity and perimeter against the supplied annual report."""

import re
from dataclasses import dataclass, replace
from datetime import datetime
from typing import Literal

from src.financial.models import FinancialObservation
from src.financial.validation.currency_units import observation_target
from src.financial.validation.models import ValidationEvidence, ValidationTarget
from src.ingestion.pipeline import IngestionResult
from src.ingestion.statement_detector import FinancialStatementSet, Scope

Status = Literal["verified", "unresolved", "conflicting"]
_NAME = r"[\w][\w &.,'’()/\-]{1,90}?\s+(?:limited|ltd\.?|inc\.?|plc|llc|corporation|corp\.?)"
_CIN = r"[LU]\d{5}[A-Z]{2}\d{4}[A-Z]{3}\d{6}"
_LISTED = re.compile(
    rf"Corporate Identity Number\s*\(CIN\) of the Listed Entity\s*"
    rf"(?P<cin>{_CIN})\.?\s*(?:2\.\s*)?Name of the Listed Entity\s*(?P<name>{_NAME})(?=\s*\.?\s*\n)",
    re.I,
)
_NOTES = re.compile(
    rf"(?m)^\s*(?P<name>{_NAME})\s*\([‘'“\x22]the Company[’'”\x22]\)\s+is\b", re.I,
)
_AUDIT = re.compile(
    rf"\bWe have audited\s+the\s+(?:accompanying\s+)?(?:(?P<scope>standalone|consolidated|separate)\s+)?"
    rf"financial statements of\s+(?P<name>{_NAME})\b"
    rf"(?:(?!\bWe have audited\b).){{0,170}}?\bas at\s+(?P<date>\d{{1,2}}\s+[A-Za-z]+,?\s+\d{{4}})",
    re.I | re.S,
)
_NOTE_LINK = re.compile(
    r"\brelated[-\s]+party\s+transactions\b[^.!?]{0,120}?"
    r"\b(?:is|are) included in the Notes to the\s+(?P<scope>standalone|consolidated|separate)"
    r"\s+financial statements\s+(?:within|in)\s+(?:this|the)\s+Annual Report\b", re.I,
)


@dataclass(frozen=True)
class EntityScopeEvidence:
    """One original declaration and the claims it can support."""

    source: ValidationEvidence
    legal_name: str | None = None
    corporate_identity_number: str | None = None
    scope: Scope = "unknown"
    period_end: str | None = None
    reported_alias: str | None = None


@dataclass(frozen=True)
class EntityScopeDecision:
    target: ValidationTarget
    reported_company_label: str | None
    legal_company_name: str | None
    corporate_identity_number: str | None
    entity_status: Status
    ingestion_scope: Scope
    resolved_scope: Scope
    scope_status: Status
    entity_support: tuple[EntityScopeEvidence, ...]
    scope_support: tuple[EntityScopeEvidence, ...]
    entity_conflicts: tuple[EntityScopeEvidence, ...]
    scope_conflicts: tuple[EntityScopeEvidence, ...]
    contextual_evidence: tuple[EntityScopeEvidence, ...]
    excluded_evidence: tuple[EntityScopeEvidence, ...]
    review_reasons: tuple[str, ...]
    affected_observations: tuple[ValidationTarget, ...] = ()
    entity_method: str = "insufficient_evidence"
    scope_method: str = "insufficient_evidence"

    @property
    def verified_name_variants(self) -> tuple[str, ...]:
        if self.entity_status != "verified" or not self.legal_company_name:
            return ()
        variants = [item.legal_name for item in self.entity_support
                    if item.legal_name and item.legal_name != self.legal_company_name]
        variants.extend(item.reported_alias for item in self.contextual_evidence
                        if item.reported_alias and item.legal_name
                        and _name_key(item.legal_name) == _name_key(self.legal_company_name))
        return tuple(dict.fromkeys(variants))


def _words(text: str) -> str:
    return " ".join(text.split())


def _name_key(name: str) -> str:
    text = re.sub(r"\bltd\.?$", "limited", _words(name).casefold())
    return re.sub(r"[‐‑–-]", "-", text)


def _scope(label: str | None) -> Scope:
    return "standalone" if label in {"standalone", "separate"} else "consolidated" if label else "unknown"


def _audit_date(raw: str) -> str | None:
    for fmt in ("%d %B %Y", "%d %b %Y"):
        try:
            return datetime.strptime(_words(raw).replace(",", ""), fmt).date().isoformat()
        except ValueError:
            continue
    return None


def collect_entity_scope_evidence(ingestion: IngestionResult) -> tuple[EntityScopeEvidence, ...]:
    """Reuse the detector's affiliations and supplement them with narrow source patterns."""
    if ingestion.document is None:
        return ()
    document = ingestion.document
    groups = tuple(group for group in ingestion.statement_sets if group.statement_set_key)
    items = []

    def add(page, text, method, group=None, *, name=None, cin=None, scope="unknown",
            period=None, direct=True, alias=None):
        target = ValidationTarget(document.file_id, group.statement_set_key if group else None)
        evidence = ValidationEvidence(target, "entity_scope", "explicit_source" if direct else "source_context",
                                      method, text, page, claim=scope if scope != "unknown" else name)
        items.append(EntityScopeEvidence(evidence, name, cin, scope, period, alias))

    for group in groups:
        for item in group.evidence:
            add(item.page_number, item.text, item.kind, group, scope=item.scope,
                period=item.period_end, direct=item.strength == "direct")
    note_owners = {}
    for group in groups:
        for page in {hit.page_number for hit in group.detections if hit.statement_type == "notes"}:
            note_owners.setdefault(page, []).append(group)

    for page in document.pages:
        number, text = page.page_number, page.text
        for match in _LISTED.finditer(text):
            name = _words(match["name"])
            add(number, match[0], "listed_entity_declaration", name=name, cin=match["cin"].upper())
            legal_label = r"\s+".join(re.escape(part) for part in name.split())
            for alias in re.finditer(rf"(?i:\b{legal_label})\s*\((?P<label>[A-Z]{{2,10}})\)", text):
                add(number, alias[0], "issuer_abbreviation", name=name, alias=alias["label"], direct=False)
        owners = note_owners.get(number, ())
        for match in _NOTES.finditer(text):
            group = owners[0] if len(owners) == 1 else None
            add(number, match[0].strip(), "notes_company_information", group,
                name=_words(match["name"]), direct=group is not None)
        if re.search(r"\bindependent\s+auditors?[’']?\s+report\b", text[:500], re.I):
            for match in _AUDIT.finditer(text):
                name, period = _words(match["name"]), _audit_date(match["date"])
                candidates = [group for group in groups if period is not None and group.period_end == period]
                # A name may disambiguate identical reporting dates, but an
                # opposing name on a uniquely dated opinion must stay visible.
                if len(candidates) > 1:
                    candidates = [group for group in candidates if group.reporting_entity
                                  and _name_key(group.reporting_entity) == _name_key(name)]
                group = candidates[0] if len(candidates) == 1 else None
                add(number, match[0], "auditor_opinion", group, name=name,
                    scope=_scope((match["scope"] or "").lower()), period=period, direct=group is not None)
        for match in _NOTE_LINK.finditer(text):
            group = groups[0] if len(groups) == len(ingestion.statement_sets) == 1 else None
            add(number, match[0], "annual_report_note_cross_reference", group,
                scope=_scope(match["scope"].lower()), direct=group is not None)
    return tuple(dict.fromkeys(items))


def resolve_entity_scope(
    document_id: str, group: FinancialStatementSet, evidence: tuple[EntityScopeEvidence, ...],
    observations: tuple[FinancialObservation, ...] = (),
) -> EntityScopeDecision:
    """Resolve one statement set. Unbound and unrelated declarations cannot set its perimeter."""
    if not group.statement_set_key:
        raise ValueError("Entity and scope verification requires a statement-set key.")
    target = ValidationTarget(document_id, group.statement_set_key)
    members = tuple(observation_target(item) for item in observations)
    if any((item.document_id, item.statement_set_key) != (document_id, group.statement_set_key) for item in members):
        raise ValueError("Affected observations must belong to this document and statement set.")

    identity, direct_scope, contextual, excluded = [], [], [], []

    def exclude(item: EntityScopeEvidence, reason: str) -> None:
        excluded.append(replace(item, source=replace(item.source, explanation=reason)))

    for item in evidence:
        source = item.source
        if (source.target.document_id != document_id
                or source.target.statement_set_key not in {None, group.statement_set_key}):
            exclude(item, "Other document or statement set.")
        elif item.period_end is not None and item.period_end != group.period_end:
            exclude(item, "The stated reporting date could not be matched to this set.")
        elif source.target.ingestion_run_id is not None or source.basis == "unsupported_assumption":
            exclude(item, "Missing verified run association or unsupported basis.")
        elif source.basis == "source_context":
            contextual.append(item)
        else:
            if item.legal_name and source.target.block_id is None:
                identity.append(item)
            if item.scope != "unknown":
                if source.target.statement_set_key and source.target.block_id is None:
                    direct_scope.append(item)
                else:
                    exclude(item, "The declaration cannot establish ownership of the statement set.")

    names = {_name_key(item.legal_name) for item in identity}
    identifiers = {item.corporate_identity_number for item in identity if item.corporate_identity_number}
    local = [item for item in identity if item.source.target.statement_set_key]
    identity_conflict = len(names) > 1 or len(identifiers) > 1
    entity_verified = bool(local and len({item.source.method for item in identity}) >= 2 and not identity_conflict)
    # Prefer the spelling of the source's legal identity declaration.
    canonical = next((item for item in identity if item.corporate_identity_number), local[0] if local else None)
    scopes = {item.scope for item in direct_scope}
    scope_conflict = len(scopes) > 1 or "conflicting_scope" in group.ambiguity or bool(
        scopes and group.scope != "unknown" and group.scope not in scopes
    )
    scope_verified = len(scopes) == 1 and not scope_conflict
    entity_status = "conflicting" if identity_conflict else "verified" if entity_verified else "unresolved"
    scope_status = "conflicting" if scope_conflict else "verified" if scope_verified else "unresolved"
    reasons = []
    if not entity_verified:
        reasons.append(f"entity_{entity_status}")
    if not scope_verified:
        reasons.append(f"scope_{scope_status}")
    contextual_methods = {item.source.method for item in contextual}
    if ("conflicting_subsidiary_disclosures" in group.ambiguity
            or {"no_subsidiaries", "subsidiary_lending"} <= contextual_methods):
        reasons.append("conflicting_subsidiary_disclosures")
    return EntityScopeDecision(
        target, group.reporting_entity, canonical.legal_name if entity_verified else None,
        next(iter(identifiers)) if entity_verified and identifiers else None, entity_status, group.scope,
        next(iter(scopes)) if scope_verified else "unknown", scope_status,
        tuple(identity) if not identity_conflict else (), tuple(direct_scope) if not scope_conflict else (),
        tuple(identity) if identity_conflict else (), tuple(direct_scope) if scope_conflict else (),
        tuple(contextual), tuple(excluded), tuple(reasons), members,
        "source_document_corroboration" if entity_verified else entity_status,
        "applicable_explicit_declaration" if scope_verified else scope_status,
    )
