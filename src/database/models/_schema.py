"""Shared column and CHECK expressions from the data dictionary."""

from datetime import datetime
from typing import Annotated, Any
from uuid import UUID

from sqlalchemy import BigInteger, CheckConstraint, ForeignKeyConstraint, Identity, SmallInteger, text
from sqlalchemy.dialects.postgresql import BYTEA, JSONB, TIMESTAMP
from sqlalchemy.orm import Mapped, mapped_column

IdentityKey = Annotated[int, mapped_column(BigInteger, Identity(), primary_key=True)]
Timestamp = Annotated[datetime, mapped_column(TIMESTAMP(timezone=True))]
RecordedTime = Annotated[datetime, mapped_column(TIMESTAMP(timezone=True), server_default=text("now()"))]
JSONObject = Annotated[dict[str, Any], mapped_column(JSONB(none_as_null=True))]
JSONArray = Annotated[list[Any], mapped_column(JSONB(none_as_null=True))]


def fk(name, columns, targets, *, use_alter=False):
    return ForeignKeyConstraint(
        columns, targets, name=name, match="SIMPLE", onupdate="RESTRICT",
        ondelete="RESTRICT", deferrable=False, use_alter=use_alter,
    )


def json_shape(column, kind, *, nullable=False):
    condition = f"jsonb_typeof({column}) = '{kind}'"
    if nullable:
        condition = f"{column} IS NULL OR {condition}"
    return CheckConstraint(condition, name=f"{column}_shape")


def array_shape(column):
    return CheckConstraint(
        f"CASE WHEN cardinality({column}) = 0 THEN true "
        f"WHEN array_ndims({column}) = 1 THEN array_position({column}, NULL) IS NULL "
        "ELSE false END",
        name=f"{column}_elements",
    )


def finite(column):
    return f"{column} NOT IN ('NaN', 'Infinity', '-Infinity')"


def rectangle(column, *, nullable=False):
    conditions = [
        f"array_ndims({column}) = 1",
        f"array_lower({column}, 1) = 1",
        f"cardinality({column}) = 4",
        *(f"{column}[{i}] IS NOT NULL AND {finite(f'{column}[{i}]')}" for i in range(1, 5)),
        f"{column}[1] <= {column}[3]",
        f"{column}[2] <= {column}[4]",
    ]
    predicate = f"({' AND '.join(conditions)}) IS TRUE"
    if nullable:
        predicate = f"{column} IS NULL OR {predicate}"
    return CheckConstraint(predicate, name=f"{column}_rectangle")


def reported_end():
    return CheckConstraint(
        "period_end IS NULL OR (isfinite(period_end) AND period_end_raw IS NOT NULL)",
        name="projected_period_end",
    )


class ExecutionColumns:
    persistence_key: Mapped[UUID] = mapped_column(unique=True)
    request_fingerprint: Mapped[bytes] = mapped_column(BYTEA)
    fingerprint_version: Mapped[int] = mapped_column(SmallInteger, server_default=text("1"))
    request_manifest: Mapped[JSONObject]
    payload_schema_version: Mapped[int]
    started_at: Mapped[Timestamp | None]
    finished_at: Mapped[Timestamp | None]
    recorded_at: Mapped[RecordedTime]


def execution_checks():
    return (
        CheckConstraint("octet_length(request_fingerprint) = 32", name="fingerprint_length"),
        CheckConstraint("fingerprint_version = 1", name="fingerprint_version"),
        CheckConstraint("payload_schema_version > 0", name="payload_schema_version"),
        json_shape("request_manifest", "object"),
        CheckConstraint(
            "(started_at IS NULL AND finished_at IS NULL) OR "
            "(started_at IS NOT NULL AND finished_at IS NOT NULL AND "
            "isfinite(started_at) AND isfinite(finished_at) AND finished_at >= started_at)",
            name="execution_window",
        ),
    )
