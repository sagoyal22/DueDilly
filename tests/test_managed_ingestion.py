"""Managed ingestion uses real protected NTFS for synthetic PDFs and mocked database metadata."""

from contextlib import contextmanager
from dataclasses import replace
from io import BytesIO
import json
from unittest.mock import MagicMock, Mock

import pymupdf
import pytest

from src.database.document_registration import PersistedDocument
from src.database.models import Document
from src.ingestion import managed, pipeline, table_extractor
from src.storage.base import UnsupportedStorageError
from src.storage.local import LocalDocumentStorage


@pytest.fixture
def registered(tmp_path):
    root = tmp_path / "private-storage"
    root.mkdir()
    try:
        storage = LocalDocumentStorage(root)
    except UnsupportedStorageError as error:
        pytest.skip(str(error))
    with pymupdf.open() as pdf:
        page = pdf.new_page()
        for x, y, text in (
            (55, 40, "Standalone Balance Sheet as at 31 March 2025"),
            (55, 60, "All amounts in INR lakhs"),
            (55, 85, "Particulars"), (344, 85, "31 March 2025"), (444, 85, "31 March 2024"),
            (55, 110, "Current assets"), (385, 110, "12.00"), (485, 110, "11.00"),
            (55, 130, "Total assets"), (385, 130, "15.00"), (485, 130, "14.00"),
        ):
            page.insert_text((x, y), text, fontsize=10)
        data = pdf.tobytes()
    submitted = tmp_path / "submitted.pdf"
    submitted.write_bytes(data)
    with storage.stage(BytesIO(data)) as staged:
        reference = storage.publish(staged).document
    row = Document(id=7, content_sha256=reference.identity.digest, byte_length=reference.identity.byte_length,
                   storage_backend=reference.backend, storage_key=reference.key)
    factory = MagicMock()
    session = factory.return_value.__enter__.return_value
    session.get.return_value = row
    return storage, PersistedDocument(7, reference), root / reference.key, submitted, factory, session, row


def test_shared_guard_and_parser_lifetime_preserve_ingestion_evidence(registered, monkeypatch):
    storage, ref, canonical, submitted, factory, session, _ = registered
    baseline = pipeline.ingest_document(submitted)
    assert baseline.financial_statements
    calls = []
    resolve = storage.resolve
    fitz_open = pymupdf.open
    plumber_open = table_extractor.pdfplumber.open

    @contextmanager
    def guard(reference):
        factory.return_value.__exit__.assert_called_once()
        assert reference == ref.managed
        with resolve(reference) as source:
            assert source == canonical
            calls.append("guard open")
            yield source
        calls.append("guard closed")

    @contextmanager
    def fitz_reader(*args, **kwargs):
        label = "loader" if "stream" in kwargs else "geometry"
        if label == "geometry":
            assert args == (canonical,)
        with fitz_open(*args, **kwargs) as pdf:
            calls.append(f"{label} open")
            yield pdf
        calls.append(f"{label} closed")

    @contextmanager
    def plumber_reader(path):
        assert path == canonical
        with plumber_open(path) as pdf:
            calls.append("pdfplumber open")
            yield pdf
        calls.append("pdfplumber closed")

    real_detect = pipeline.detect_statement_sets

    def detect(document):
        calls.append("detection")
        assert document.source_path == canonical
        with pytest.raises(PermissionError), canonical.open("r+b"):
            pytest.fail("A protected PDF must deny writes.")
        with pytest.raises(PermissionError):
            canonical.rename(canonical.with_name("moved.pdf"))
        with pytest.raises(PermissionError):
            canonical.unlink()
        return real_detect(document)

    monkeypatch.setattr(storage, "resolve", guard)
    monkeypatch.setattr(pymupdf, "open", fitz_reader)
    monkeypatch.setattr(table_extractor.pdfplumber, "open", plumber_reader)
    monkeypatch.setattr(pipeline, "detect_statement_sets", detect)
    result = managed.ingest_managed_document(ref, storage=storage, session_factory=factory,
                                             submitted_locator=submitted.name)
    assert result.registered_document == ref
    assert result.ingestion.status == baseline.status
    assert result.ingestion.document_id == ref.managed.identity.sha256_hex
    assert result.ingestion.document.pages == baseline.document.pages
    assert result.ingestion.statement_sets == baseline.statement_sets
    assert result.ingestion.financial_statements == baseline.financial_statements
    assert calls == ["guard open", "loader open", "loader closed", "detection", "pdfplumber open",
                     "geometry open", "geometry closed", "pdfplumber closed", "guard closed"]
    payload = result.to_dict()
    assert payload["managed_source"]["byte_length"] == canonical.stat().st_size
    assert payload["submitted_locator"] == "submitted.pdf"
    assert payload["ingestion"]["source_path"] == payload["ingestion"]["document"]["source_path"] == ref.managed.key
    assert str(canonical.parent) not in json.dumps(payload)
    assert set(payload) == {"registered_document_id", "managed_source", "submitted_locator", "ingestion"}
    session.get.assert_called_once_with(Document, 7)
    session.execute.assert_not_called()
    session.add.assert_not_called()
    session.commit.assert_not_called()


@pytest.mark.parametrize(("change", "code"), [
    ("missing row", "document_not_found"), ("invalid digest", "invalid_metadata"),
    ("invalid length", "invalid_metadata"), ("bad key", "invalid_metadata"),
    ("wrong digest key", "invalid_metadata"), ("stale reference", "reference_mismatch"),
    ("backend", "unsupported_backend"), ("missing file", "source_unavailable"),
    ("corrupt file", "content_mismatch"), ("valid but wrong length", "content_mismatch"),
])
def test_unverified_source_never_reaches_the_loader(registered, monkeypatch, change, code):
    storage, ref, canonical, submitted, factory, session, row = registered
    identifier = ref.id
    if change == "missing row":
        session.get.return_value = None
    elif change == "invalid digest":
        row.content_sha256 = b"invalid"
    elif change == "invalid length":
        row.byte_length = 0
    elif change == "bad key":
        row.storage_key = "../sensitive.pdf"
    elif change == "wrong digest key":
        row.content_sha256 = b"0" * 32
    elif change == "stale reference":
        identifier = replace(ref, managed=replace(ref.managed, key="stale"))
    elif change == "backend":
        row.storage_backend = "s3"
    elif change == "missing file":
        canonical.unlink()
    elif change == "corrupt file":
        canonical.write_bytes(b"corrupt")
    else:
        row.byte_length += 1
    loader = Mock()
    monkeypatch.setattr(pipeline, "load_pdf", loader)
    with pytest.raises(managed.ManagedIngestionError) as error:
        managed.ingest_managed_document(identifier, storage=storage, session_factory=factory,
                                         submitted_locator=submitted.name)
    assert error.value.code == code and "sensitive.pdf" not in str(error.value)
    loader.assert_not_called()
    assert submitted.is_file()
    session.commit.assert_not_called()


@pytest.mark.parametrize(("stage", "outcome"), [
    ("load", "source_mismatch"), ("extract", "partial"), ("unexpected", "unexpected"),
])
def test_failed_extraction_releases_guard_and_retains_only_safe_diagnostics(registered, monkeypatch, stage, outcome):
    storage, ref, canonical, _, factory, _, _ = registered
    if stage == "load":
        real_load = pipeline.load_pdf
        monkeypatch.setattr(pipeline, "load_pdf", lambda path: replace(real_load(path), file_id="0" * 64))
        detect = Mock()
        monkeypatch.setattr(pipeline, "detect_statement_sets", detect)
        with pytest.raises(managed.ManagedIngestionError) as error:
            managed.ingest_managed_document(ref.id, storage=storage, session_factory=factory)
        assert error.value.code == outcome
        detect.assert_not_called()
    else:
        failure = ValueError("Programming error") if stage == "unexpected" else OSError(str(canonical))
        monkeypatch.setattr(pipeline, "extract_detected_tables", Mock(side_effect=failure))
        if stage == "unexpected":
            with pytest.raises(ValueError, match="Programming error"):
                managed.ingest_managed_document(ref.id, storage=storage, session_factory=factory)
        else:
            result = managed.ingest_managed_document(ref.id, storage=storage, session_factory=factory)
            assert result.ingestion.status == outcome and result.ingestion.document_id == ref.managed.identity.sha256_hex
            assert result.ingestion.statement_sets and result.ingestion.errors[0].code == "table_extraction_error"
            assert str(canonical) not in json.dumps(result.to_dict())
    with canonical.open("r+b"):
        pass
