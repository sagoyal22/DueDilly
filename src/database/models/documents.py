"""Company catalog and document identity."""

from sqlalchemy import BigInteger, CheckConstraint, Index, Text, UniqueConstraint, text
from sqlalchemy.dialects.postgresql import BYTEA
from sqlalchemy.orm import Mapped, mapped_column, relationship as orm_relationship

from src.database.base import Base
from src.database.models._schema import IdentityKey, RecordedTime, fk


class Company(Base):
    __tablename__ = "companies"
    __table_args__ = (CheckConstraint("btrim(legal_name) <> ''", name="legal_name"),)

    id: Mapped[IdentityKey]
    legal_name: Mapped[str] = mapped_column(Text)
    created_at: Mapped[RecordedTime]

    document_links: Mapped[list["CompanyDocument"]] = orm_relationship(viewonly=True)


class Document(Base):
    __tablename__ = "documents"
    __table_args__ = (
        UniqueConstraint("storage_backend", "storage_key"),
        CheckConstraint("octet_length(content_sha256) = 32", name="hash_length"),
        CheckConstraint("byte_length > 0", name="byte_length"),
        CheckConstraint("storage_backend IN ('local', 's3')", name="storage_backend"),
    )

    id: Mapped[IdentityKey]
    content_sha256: Mapped[bytes] = mapped_column(BYTEA, unique=True)
    byte_length: Mapped[int] = mapped_column(BigInteger)
    storage_backend: Mapped[str] = mapped_column(Text)
    storage_key: Mapped[str] = mapped_column(Text)
    created_at: Mapped[RecordedTime]

    company_links: Mapped[list["CompanyDocument"]] = orm_relationship(viewonly=True)


class CompanyDocument(Base):
    __tablename__ = "company_documents"
    __table_args__ = (
        fk("company", ["company_id"], ["companies.id"]),
        fk("document", ["document_id"], ["documents.id"]),
        fk("predecessor", ["company_id", "supersedes_document_id"],
           ["company_documents.company_id", "company_documents.document_id"]),
        CheckConstraint("relationship IN ('issuer', 'related')", name="relationship"),
        CheckConstraint("btrim(display_name) <> ''", name="display_name"),
        CheckConstraint(
            "supersedes_document_id IS NULL OR supersedes_document_id <> document_id",
            name="no_self_revision",
        ),
        Index(None, "document_id", "company_id"),
        Index(None, "company_id", "supersedes_document_id",
              postgresql_where=text("supersedes_document_id IS NOT NULL")),
    )

    company_id: Mapped[int] = mapped_column(BigInteger, primary_key=True)
    document_id: Mapped[int] = mapped_column(BigInteger, primary_key=True)
    relationship: Mapped[str] = mapped_column(Text)
    display_name: Mapped[str] = mapped_column(Text)
    supersedes_document_id: Mapped[int | None] = mapped_column(BigInteger)
    linked_at: Mapped[RecordedTime]

    company: Mapped[Company] = orm_relationship(viewonly=True)
    document: Mapped[Document] = orm_relationship(viewonly=True)
