"""Typed validation findings. These models never change a financial observation."""

from dataclasses import dataclass
from math import isfinite
from typing import Literal

from src.ingestion.table_extractor import Box

Dimension = Literal[
    "source", "numerical", "account", "entity_scope", "period",
    "currency_units", "normalization", "accounting_consistency",
]
Outcome = Literal["passed", "failed", "unresolved", "not_applicable", "not_evaluated"]
Severity = Literal["informational", "warning", "blocking", "execution_error"]
FinancialUse = Literal[
    "normalization", "account_analysis", "calculation_approval", "comparison",
    "reconciliation", "disclosure_analysis",
]


@dataclass(frozen=True)
class ValidationTarget:
    """A document, statement, block, row, column or individual observation within a run."""

    document_id: str
    statement_set_key: str | None = None
    statement_id: str | None = None
    block_id: str | None = None
    row_id: str | None = None
    column_id: str | None = None
    ingestion_run_id: int | None = None

    def __post_init__(self) -> None:
        if not self.document_id.strip():
            raise ValueError("A validation target requires document identity.")
        if (self.block_id and not self.statement_id
                or (self.row_id is not None or self.column_id is not None) and not self.block_id):
            raise ValueError("Row and column targets require a statement and block.")


@dataclass(frozen=True)
class ValidationEvidence:
    """Source or review evidence. Authority and contradictions remain explicit."""

    target: ValidationTarget
    kind: str
    basis: Literal["explicit_source", "source_context", "verified_external", "unsupported_assumption"]
    method: str
    excerpt: str
    page_number: int | None = None
    bbox: Box | None = None
    explanation: str | None = None
    claim: str | None = None

    def __post_init__(self) -> None:
        if not all(value.strip() for value in (self.kind, self.method, self.excerpt)):
            raise ValueError("Evidence requires a kind, method and excerpt.")
        if self.page_number is not None and self.page_number < 1:
            raise ValueError("Evidence page numbers are one-based.")
        if self.bbox is not None and (
            self.page_number is None or len(self.bbox) != 4 or not all(map(isfinite, self.bbox))
            or self.bbox[0] > self.bbox[2] or self.bbox[1] > self.bbox[3]
        ):
            raise ValueError("Evidence bounds require a page and four finite, ordered coordinates.")


@dataclass(frozen=True)
class ValidationPolicy:
    rule_id: str
    dimension: Dimension
    description: str
    blocks: tuple[FinancialUse, ...] = ()

    def __post_init__(self) -> None:
        if not self.rule_id.strip() or not self.description.strip():
            raise ValueError("Validation policies require a stable identifier and a description.")
        if len(set(self.blocks)) != len(self.blocks):
            raise ValueError("A financial use can only be listed once per policy.")


@dataclass(frozen=True)
class ValidationCheck:
    policy: ValidationPolicy
    target: ValidationTarget
    outcome: Outcome
    reason: str
    evidence: tuple[ValidationEvidence, ...] = ()
    execution_error: bool = False

    def __post_init__(self) -> None:
        if not self.reason.strip():
            raise ValueError("Validation checks require a reason.")
        if self.execution_error and self.outcome != "not_evaluated":
            raise ValueError("An execution error requires a not-evaluated outcome.")

    @property
    def blocked_uses(self) -> tuple[FinancialUse, ...]:
        return () if self.outcome in {"passed", "not_applicable"} else self.policy.blocks

    @property
    def severity(self) -> Severity:
        if self.execution_error:
            return "execution_error"
        if self.blocked_uses:
            return "blocking"
        if self.outcome in {"failed", "unresolved"}:
            return "warning"
        return "informational"


@dataclass(frozen=True)
class ValidationResult:
    target: ValidationTarget
    checks: tuple[ValidationCheck, ...]

    def __post_init__(self) -> None:
        if any(check.target != self.target for check in self.checks):
            raise ValueError("Checks must use the result target.")
        if len({check.policy.rule_id for check in self.checks}) != len(self.checks):
            raise ValueError("A rule can be evaluated only once per result.")

    def blockers_for(self, use: FinancialUse) -> tuple[ValidationCheck, ...]:
        """Return known barriers. An empty tuple grants no approval."""
        return tuple(check for check in self.checks if use in check.blocked_uses)
