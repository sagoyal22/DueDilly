"""Resolve reported denominations from scoped evidence without changing reported amounts."""

import re
from dataclasses import dataclass
from decimal import Decimal
from typing import Literal

from src.financial.models import FinancialObservation
from src.financial.taxonomy import MetricKind
from src.financial.validation.models import ValidationEvidence, ValidationTarget
from src.ingestion.pipeline import IngestionResult
from src.ingestion.table_extractor import FinancialColumn

Scope = Literal["document", "statement_set", "statement", "table", "column", "row", "cell"]
Status = Literal["verified", "unresolved", "conflicting", "not_applicable"]
_SCOPES = ("document", "statement_set", "statement", "table", "column", "row", "cell")
_CURRENCIES = {
    "INR": r"₹|\b(?:INR|Indian\s+rupees?)\b",
    "USD": r"\b(?:USD|US\s+dollars?|United\s+States\s+dollars?)\b|\bUS\$",
    "EUR": r"€|\b(?:EUR|euros?)\b",
    "GBP": r"\b(?:GBP|pounds?\s+sterling|British\s+pounds?)\b",
    "CAD": r"\b(?:CAD|Canadian\s+dollars?)\b",
    "AUD": r"\b(?:AUD|Australian\s+dollars?)\b",
    "JPY": r"\b(?:JPY|Japanese\s+yen)\b",
    "CHF": r"\b(?:CHF|Swiss\s+francs?)\b",
}
_CURRENCY_TOKEN = "|".join(f"(?:{pattern})" for pattern in _CURRENCIES.values())
_SCALE = r"base(?:\s+currency)?\s+units?|whole\s+units?|(?:thousand|lakh|lac|million|crore|billion)s?"
_POWERS = {"base": 0, "thousand": 3, "lakh": 5, "million": 6, "crore": 7, "billion": 9}
_POLICY_CURRENCIES = rf"(?:{_CURRENCY_TOKEN})(?:\s*(?:,|and\b|or\b|/)\s*(?:{_CURRENCY_TOKEN}))*"
_POLICY = re.compile(
    rf"\b(?:financial statements\s+(?:of the (?:company|group)\s+)?are\s+presented in|"
    rf"(?:the\s+)?presentation currency\s+(?:of the financial statements\s+)?is)\s+"
    rf"{_POLICY_CURRENCIES}(?:\s+(?:in\s+)?{_SCALE})?(?=\s*[,.;]|\s+(?:which|unless)\b|$)", re.I,
)
_CAPTION = re.compile(
    rf"(?:all\s+)?(?:amounts?\s+(?:are\s+)?in\s+)?(?:\s*\(\s*)?"
    rf"(?:{_CURRENCY_TOKEN}|[`$£¥])?\s*(?:in\s+)?(?:{_SCALE})?"
    r"\s*\)?(?:\s*,?\s*unless otherwise (?:stated|specified|indicated))?\s*[.:]?", re.I,
)
_EPS = re.compile(r"\b(?:basic|diluted|earnings per (?:equity )?share)\b", re.I)
_UNIT = re.compile(rf"\b({_SCALE})\b", re.I)
_PER_SHARE = re.compile(r"\bper\s+(?:equity\s+)?share\b|/\s*share\b", re.I)
_SHARES = re.compile(rf"\b(?:(?:{_SCALE})\s+(?:of\s+)?)?shares\b", re.I)
_PERCENT = re.compile(r"%|\bper\s*cent(?:age)?\b", re.I)
_RATIO = re.compile(r"\btimes\b|(?<=\d)\s*[x×]\b|\(\s*[x×]\s*\)|\bratio\s+to\s+one\b", re.I)


@dataclass(frozen=True)
class UnitDeclaration:
    """A candidate whose applicability is established by its source association."""

    evidence: ValidationEvidence
    scope: Scope
    metric_kind: MetricKind = MetricKind.MONETARY
    currency_only: bool = False
    continuation_from: int | None = None

    def __post_init__(self) -> None:
        target = self.evidence.target
        depth = tuple(bool(item) for item in (
            target.statement_set_key, target.statement_id, target.block_id, target.row_id, target.column_id,
        ))
        valid_depth = {
            "document": (False, False, False, False, False),
            "statement_set": (True, False, False, False, False),
            "statement": (True, True, False, False, False),
            "table": (True, True, True, False, False),
            "column": (True, True, True, False, True),
            "row": (True, True, True, True, False),
            "cell": (True, True, True, True, True),
        }
        if depth != valid_depth[self.scope]:
            raise ValueError("Declaration scope requires matching source identifiers.")
        if self.continuation_from is not None and (
            self.continuation_from < 1 or self.evidence.page_number != self.continuation_from
            or self.scope != "table"
        ):
            raise ValueError("Continuation evidence requires an originating table caption page.")


@dataclass(frozen=True)
class UnitDecision:
    status: Status
    value: str | None = None
    method: str = "insufficient_evidence"
    supporting: tuple[UnitDeclaration, ...] = ()
    conflicting: tuple[UnitDeclaration, ...] = ()

    @property
    def evidence(self) -> tuple[ValidationEvidence, ...]:
        return tuple(item.evidence for item in (*self.supporting, *self.conflicting))


@dataclass(frozen=True)
class CurrencyUnitResolution:
    target: ValidationTarget
    metric_kind: MetricKind | None
    currency: UnitDecision
    units: UnitDecision
    convention: UnitDecision
    multiplier: Decimal | None
    candidates: tuple[UnitDeclaration, ...]
    review_reasons: tuple[str, ...]
    addressed_review_reasons: tuple[str, ...]


def observation_target(observation: FinancialObservation) -> ValidationTarget:
    source = observation.source
    return ValidationTarget(source.document_id, source.statement_set_key, source.statement_id,
                            source.block_id, source.row_id, source.cell.column_id, source.ingestion_run_id)


def _text(raw: str) -> str:
    return " ".join(raw.split())


def find_currency_codes(text: str) -> tuple[str, ...]:
    """Recognize explicit denomination tokens. Ambiguous symbols remain raw evidence."""
    return tuple(code for code, pattern in _CURRENCIES.items() if re.search(pattern, text, re.I))


def _scale_name(token: str) -> str:
    name = token.lower().rstrip("s")
    return "base" if " " in name else {"lac": "lakh"}.get(name, name)


def interpret_reporting_scales(text: str) -> tuple[tuple[str, Decimal], ...]:
    """Return exact candidate scale factors without applying them to an amount."""
    names = dict.fromkeys(_scale_name(match[1]) for match in _UNIT.finditer(_text(text)))
    return tuple((name, Decimal(10 ** _POWERS[name])) for name in names)


def _caption(text: str) -> bool:
    return bool(_CAPTION.fullmatch(_text(text)) and (
        find_currency_codes(text) or interpret_reporting_scales(text)
        or re.search(r"[`$£¥]", text)
    ))


def collect_unit_declarations(ingestion: IngestionResult) -> tuple[UnitDeclaration, ...]:
    """Collect defensible caption, column and policy candidates once per ingestion."""
    document = ingestion.document
    if document is None:
        return ()
    items = []
    page_index = {page.page_number: page for page in document.pages}
    owners: dict[int, list[str | None]] = {}
    for group in ingestion.statement_sets:
        for page in {hit.page_number for hit in group.detections if hit.statement_type == "notes"}:
            owners.setdefault(page, []).append(group.statement_set_key)
    for number, keys in owners.items():
        if len(keys) != 1 or not keys[0] or number not in page_index:
            continue
        raw = page_index[number].text
        for paragraph in re.split(r"\n\s*\n", raw):
            # Map the normalized match back to its original line breaks.
            words = tuple(re.finditer(r"\S+", paragraph))
            clean = " ".join(word[0] for word in words)
            for match in _POLICY.finditer(clean):
                start = clean[:match.start()].count(" ")
                end = clean[:match.end()].count(" ")
                excerpt = paragraph[words[start].start():words[end].end()].rstrip(",.;")
                target = ValidationTarget(document.file_id, keys[0])
                evidence = ValidationEvidence(target, "currency_units", "explicit_source",
                                              "presentation_currency_policy", excerpt, number)
                items.append(UnitDeclaration(evidence, "statement_set"))

    page_statements: dict[int, int] = {}
    for statement in ingestion.financial_statements:
        for page in {block.source_page for block in statement.blocks}:
            page_statements[page] = page_statements.get(page, 0) + 1
    for statement in ingestion.financial_statements:
        if not statement.statement_set_key or statement.document_id != document.file_id:
            continue
        target = ValidationTarget(document.file_id, statement.statement_set_key, statement.statement_id)
        local = {}
        page_captions = {}
        for block in statement.blocks:
            # The extractor repeats all page candidates in every block. Require a
            # top-of-statement caption, or a geometrically local table caption.
            headers = block.header_fragments
            if block.rotation_applied or not headers or page_statements[block.source_page] != 1:
                continue
            top = min(header.bbox[1] for header in headers)
            peers = [peer for peer in statement.blocks if peer.source_page == block.source_page
                     and peer.header_fragments]
            page_top = min(header.bbox[1] for peer in peers for header in peer.header_fragments)
            block_target = ValidationTarget(document.file_id, statement.statement_set_key,
                                            statement.statement_id, block.block_id)
            for text in block.currency_unit_evidence:
                if not _caption(text.raw_text) or text.bbox[3] > top:
                    continue
                raw = _text(text.raw_text)
                if text.bbox[3] <= page_top and re.match(r"all\s+amounts?\b", raw, re.I):
                    evidence = ValidationEvidence(target, "currency_units", "explicit_source",
                                                  "statement_page_legend", text.raw_text, block.source_page, text.bbox)
                    declaration = UnitDeclaration(evidence, "statement")
                    page_captions.setdefault(block.source_page, set()).add(declaration)
                    items.append(declaration)
                elif 0 <= top - text.bbox[3] <= 24 and block.bbox and (
                    block.bbox[0] <= (text.bbox[0] + text.bbox[2]) / 2 <= block.bbox[2]
                ) and sum(
                    peer.bbox is not None and peer.bbox[0] <= (text.bbox[0] + text.bbox[2]) / 2 <= peer.bbox[2]
                    and 0 <= min(header.bbox[1] for header in peer.header_fragments) - text.bbox[3] <= 24
                    for peer in peers
                ) == 1:
                    evidence = ValidationEvidence(block_target, "currency_units", "explicit_source",
                                                  "table_caption", text.raw_text, block.source_page, text.bbox)
                    items.append(UnitDeclaration(evidence, "table"))
                    local.setdefault(block.block_id, []).append(text)
            for column in block.columns:
                header = column.period_header
                if column.role != "value" or not header:
                    continue
                # A date header can carry an additional explicit parenthetical unit.
                col_target = ValidationTarget(document.file_id, statement.statement_set_key,
                                              statement.statement_id, block.block_id, column_id=column.column_id)
                tokens = re.findall(r"\(([^()]+)\)", header.raw_text) or [header.raw_text]
                for token in tokens:
                    metric = _column_metric(token)
                    if metric is not None:
                        evidence = ValidationEvidence(col_target, "currency_units", "explicit_source", "column_header",
                                                      header.raw_text, block.source_page, header.bbox,
                                                      claim=_text(token))
                        items.append(UnitDeclaration(evidence, "column", metric))
        # Require a directly linked page and matching value-column headers.
        # Multiple destination blocks cannot use this inheritance shortcut.
        for before, after in statement.continuations:
            candidates = [block for block in statement.blocks if block.source_page == after]
            if before >= after or len(candidates) != 1 or page_captions.get(after):
                continue
            block = candidates[0]
            if block.rotation_applied or not block.header_fragments or block.block_id in local:
                continue
            value_headers = _value_headers(block.columns)
            matching = [peer for peer in statement.blocks if peer.source_page == before
                        and _value_headers(peer.columns) == value_headers]
            if not value_headers or len(matching) != 1:
                continue
            for item in sorted(page_captions.get(before, ()), key=lambda item: (item.evidence.bbox, item.evidence.excerpt)):
                inherited = ValidationEvidence(
                    ValidationTarget(document.file_id, statement.statement_set_key,
                                     statement.statement_id, block.block_id),
                    "currency_units", "source_context", "linked_continuation", item.evidence.excerpt,
                    before, item.evidence.bbox,
                )
                items.append(UnitDeclaration(inherited, "table", continuation_from=before))
    return tuple(dict.fromkeys(items))


def _value_headers(columns: tuple[FinancialColumn, ...]) -> tuple[str, ...]:
    headers = tuple(_text(col.period_header.raw_text).casefold() if col.period_header else ""
                    for col in columns if col.role == "value")
    return headers if all(headers) else ()


def _column_metric(text: str) -> MetricKind | None:
    clean = _text(text)
    if _caption(clean):
        return MetricKind.MONETARY
    if _PER_SHARE.search(clean) and find_currency_codes(clean):
        return MetricKind.PER_SHARE
    if _SHARES.fullmatch(clean):
        return MetricKind.SHARE_COUNT
    if _PERCENT.fullmatch(clean):
        return MetricKind.PERCENTAGE
    if _RATIO.fullmatch(clean):
        return MetricKind.RATIO
    return None


def _row_declarations(observation: FinancialObservation, target: ValidationTarget) -> tuple[UnitDeclaration, ...]:
    row, kind = observation.original_account_label or "", observation.value.metric_kind
    if not target.statement_set_key or not row.strip() or kind is None:
        return ()
    explicitly_labelled = {
        MetricKind.MONETARY: lambda: bool(re.search(r"\bin\s+", row, re.I)
                                          and any(_caption(token) for token in re.findall(r"\(([^()]+)\)", row))),
        MetricKind.PER_SHARE: lambda: bool(_PER_SHARE.search(row) or (
            observation.mapping_status == "mapped"
            and observation.canonical_account_code in {"basic_eps", "diluted_eps"}
            and _EPS.search(row) and re.search(r"\(\s*in\b", row, re.I)
        )),
        MetricKind.SHARE_COUNT: lambda: bool(re.search(r"\(\s*(?:in\s+)?shares\s*\)", row, re.I)
                                             or _SHARES.search(row) and _UNIT.search(row)),
        MetricKind.PERCENTAGE: lambda: bool(_PERCENT.search(row)),
        MetricKind.RATIO: lambda: bool(_RATIO.search(row)),
    }
    if not explicitly_labelled[kind]():
        return ()
    fragment = next((part for part in observation.source.evidence if _text(part.raw_text) == _text(row)), None)
    row_target = ValidationTarget(target.document_id, target.statement_set_key, target.statement_id,
                                  target.block_id, target.row_id, ingestion_run_id=target.ingestion_run_id)
    evidence = ValidationEvidence(row_target, "currency_units", "explicit_source", "source_row_label",
                                  row, observation.source.page_number, fragment.bbox if fragment else None)
    return (UnitDeclaration(evidence, "row", kind),)


def _cell_declarations(observation: FinancialObservation, target: ValidationTarget) -> tuple[UnitDeclaration, ...]:
    source, metric = observation.source, observation.value.metric_kind
    raw = source.cell.raw_text or ""
    if not target.statement_set_key or source.cell.status not in {"reported", "zero"}:
        return ()
    printed = (
        metric == MetricKind.PERCENTAGE and re.search(r"\d\s*%\s*\)?$", raw)
        or metric == MetricKind.RATIO and re.search(r"\d\s*[x×]\s*\)?$", raw, re.I)
    )
    if not printed:
        return ()
    evidence = ValidationEvidence(target, "currency_units", "explicit_source", "printed_value_suffix",
                                  raw, source.page_number, source.cell.bbox)
    return (UnitDeclaration(evidence, "cell", metric),)


def _applicable(item: UnitDeclaration, target: ValidationTarget, page: int) -> bool:
    source = item.evidence.target
    fields = ("document_id", "statement_set_key", "statement_id", "block_id", "row_id",
              "column_id", "ingestion_run_id")
    if item.evidence.basis == "unsupported_assumption" or any(
        getattr(source, key) is not None and getattr(source, key) != getattr(target, key) for key in fields
    ):
        return False
    return (item.evidence.method != "statement_page_legend" or item.evidence.page_number == page)


def _interpret(item: UnitDeclaration) -> tuple[tuple[str, ...], tuple[str, ...]]:
    evidence, metric = item.evidence, item.metric_kind
    raw = _text(evidence.claim if evidence.method == "column_header" and evidence.claim else evidence.excerpt)
    currencies = find_currency_codes(raw) if metric in {MetricKind.MONETARY, MetricKind.PER_SHARE} else ()
    if item.currency_only:
        return currencies, ()
    scales = tuple(name for name, _ in interpret_reporting_scales(raw))
    if metric == MetricKind.MONETARY:
        return currencies, scales
    if metric == MetricKind.PER_SHARE:
        return currencies, tuple(f"{scale}_per_share" for scale in (scales or ("base",))) if currencies or scales else ()
    if metric == MetricKind.SHARE_COUNT:
        return (), tuple(f"{name}_shares" for name in (scales or ("base",))) if _SHARES.search(raw) else ()
    if metric == MetricKind.PERCENTAGE:
        return (), ("percent",) if _PERCENT.search(raw) else ()
    return (), ("times",) if _RATIO.search(raw) else ()


def _choose(claims: list[tuple[str, UnitDeclaration]]) -> UnitDecision:
    if not claims:
        return UnitDecision("unresolved")
    rank = max(_SCOPES.index(item.scope) for _, item in claims)
    winners = [(value, item) for value, item in claims if _SCOPES.index(item.scope) == rank]
    evidence = tuple(dict.fromkeys(item for _, item in winners))
    values = {value for value, _ in winners}
    if len(values) > 1:
        return UnitDecision("conflicting", method="equal_specificity_conflict", conflicting=evidence)
    return UnitDecision("verified", winners[0][0], evidence[0].scope, evidence)


def reporting_multiplier(metric: MetricKind | None, unit: str | None) -> Decimal | None:
    """Return the factor for a recognized denomination, without verifying its evidence."""
    if unit is None or metric not in {MetricKind.MONETARY, MetricKind.PER_SHARE, MetricKind.SHARE_COUNT}:
        return None
    suffix = {MetricKind.MONETARY: "", MetricKind.PER_SHARE: "_per_share", MetricKind.SHARE_COUNT: "_shares"}[metric]
    return next((Decimal(10 ** power) for name, power in _POWERS.items() if unit == name + suffix), None)


def unit_evidence_applies(declaration: UnitDeclaration, observation: FinancialObservation) -> bool:
    """Check source ownership using the resolver's evidence applicability rules."""
    return _applicable(declaration, observation_target(observation), observation.source.page_number)


def resolve_currency_units(
    observation: FinancialObservation, declarations: tuple[UnitDeclaration, ...] = (),
) -> CurrencyUnitResolution:
    """Select the most specific applicable sourced claims separately for each field."""
    target = observation_target(observation)
    metric = observation.value.metric_kind
    applicable = tuple(item for item in (*declarations, *_row_declarations(observation, target),
                                         *_cell_declarations(observation, target))
                       if _applicable(item, target, observation.source.page_number))
    currency_claims, unit_claims = [], []
    for item in applicable:
        codes, units = _interpret(item)
        if item.metric_kind == metric or (
            metric == MetricKind.PER_SHARE and item.metric_kind == MetricKind.MONETARY
            and item.scope in {"document", "statement_set"}
        ):
            currency_claims.extend((code, item) for code in codes)
        if item.metric_kind == metric:
            unit_claims.extend((unit, item) for unit in units)
    currency = (_choose(currency_claims) if metric in {None, MetricKind.MONETARY, MetricKind.PER_SHARE}
                else UnitDecision("not_applicable", method="nonmonetary_metric"))
    units = _choose(unit_claims)
    convention_name = {
        MetricKind.MONETARY: "reported_monetary_scale", MetricKind.PER_SHARE: "currency_per_share",
        MetricKind.SHARE_COUNT: "reported_share_count", MetricKind.PERCENTAGE: "reported_percent",
        MetricKind.RATIO: "reported_times",
    }.get(metric)
    convention = (UnitDecision("verified", convention_name, units.method, units.supporting)
                  if units.status == "verified" else units)
    multiplier = reporting_multiplier(metric, units.value)
    decisions = (("currency", currency), ("units", units), ("metric_convention", convention))
    review = tuple(f"{field}_{decision.status}" for field, decision in decisions
                   if decision.status in {"unresolved", "conflicting"})
    addressed = tuple(reason for reason in observation.review_reasons
                      if reason == "unresolved_currency_or_units" and not review)
    return CurrencyUnitResolution(target, metric, currency, units, convention, multiplier, applicable, review, addressed)
