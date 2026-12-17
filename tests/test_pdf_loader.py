import hashlib

import pymupdf
import pytest

from src.ingestion.pdf_loader import PDFLoadError, load_pdf


@pytest.fixture
def sample_pdf(tmp_path):
    path = tmp_path / "sample.pdf"
    with pymupdf.open() as document:
        document.set_metadata({"title": "Sample report", "author": "Test author"})
        document.new_page().insert_text((72, 72), "First page")
        document.new_page()
        document.new_page().insert_text((72, 72), "Third page")
        document.save(path)
    return path


def test_load_pdf_extracts_metadata_text_and_original_page_numbers(sample_pdf):
    result = load_pdf(sample_pdf)

    assert result.source_path == sample_pdf
    assert result.metadata["title"] == "Sample report"
    assert result.metadata["author"] == "Test author"
    assert [page.page_number for page in result.pages] == [1, 2, 3]
    assert [page.text.strip() for page in result.pages] == ["First page", "", "Third page"]
    assert [page.needs_ocr for page in result.pages] == [False, True, False]


def test_file_id_uses_bytes_and_accepts_a_string_path(sample_pdf, tmp_path):
    content = sample_pdf.read_bytes()
    copy = tmp_path / "renamed.bin"
    copy.write_bytes(content)

    assert load_pdf(str(copy)).file_id == load_pdf(sample_pdf).file_id
    assert load_pdf(sample_pdf).file_id == hashlib.sha256(content).hexdigest()


def test_missing_file(tmp_path):
    with pytest.raises(FileNotFoundError, match="PDF file not found"):
        load_pdf(tmp_path / "missing.pdf")


def test_directory(tmp_path):
    with pytest.raises(IsADirectoryError, match="got a directory"):
        load_pdf(tmp_path)


@pytest.mark.parametrize(
    ("content", "message"),
    [
        (b"", "file is empty"),
        (b"plain text", "invalid or damaged"),
        (b"%PDF-1.7\n1 0 obj\n<< broken", "invalid or damaged|damaged and required repair"),
        (b'<svg xmlns="http://www.w3.org/2000/svg" width="10" height="10"/>', "not a PDF"),
    ],
    ids=["empty-file", "plain-text", "corrupted-pdf", "non-pdf-format"],
)
def test_invalid_input(tmp_path, content, message):
    path = tmp_path / "invalid.pdf"
    path.write_bytes(content)

    with pytest.raises(PDFLoadError, match=message):
        load_pdf(path)


@pytest.mark.parametrize("user_password", ["reader", ""], ids=["password-required", "owner-only"])
def test_encrypted_pdf(tmp_path, user_password):
    path = tmp_path / "encrypted.pdf"
    with pymupdf.open() as document:
        document.new_page()
        document.save(
            path,
            encryption=pymupdf.PDF_ENCRYPT_AES_256,
            owner_pw="owner-secret",
            user_pw=user_password,
        )

    with pytest.raises(PDFLoadError, match="PDF is encrypted"):
        load_pdf(path)


def test_pdf_with_zero_pages(tmp_path):
    path = tmp_path / "zero-pages.pdf"
    header = b"%PDF-1.4\n"
    catalog = b"1 0 obj\n<< /Type /Catalog /Pages 2 0 R >>\nendobj\n"
    pages = b"2 0 obj\n<< /Type /Pages /Kids [] /Count 0 >>\nendobj\n"
    xref_offset = len(header + catalog + pages)
    xref = (
        "xref\n0 3\n0000000000 65535 f \n"
        f"{len(header):010d} 00000 n \n"
        f"{len(header + catalog):010d} 00000 n \n"
        f"trailer\n<< /Size 3 /Root 1 0 R >>\nstartxref\n{xref_offset}\n%%EOF\n"
    )
    path.write_bytes(header + catalog + pages + xref.encode("ascii"))

    with pytest.raises(PDFLoadError, match="PDF contains no pages"):
        load_pdf(path)
