"""Load PDF metadata and page text for downstream ingestion."""

import argparse
import hashlib
import json
from dataclasses import dataclass
from pathlib import Path

import pymupdf


class PDFLoadError(ValueError):
    """The file cannot be ingested as a readable, nonempty PDF."""


@dataclass(frozen=True)
class PDFPage:
    """Extracted text and its one-based position in the original PDF."""

    page_number: int
    text: str

    @property
    def needs_ocr(self) -> bool:
        """Flag pages whose extracted text is empty or whitespace only."""
        return not self.text.strip()


@dataclass(frozen=True)
class PDFDocument:
    """Source path, content hash, document metadata, and pages in PDF order."""

    source_path: Path
    file_id: str
    metadata: dict[str, str | None]
    pages: tuple[PDFPage, ...]


def load_pdf(file_path: str | Path) -> PDFDocument:
    """Read a PDF and preserve all pages, including pages with no text.

    Missing or unreadable paths raise the corresponding filesystem error.
    Invalid, damaged, encrypted, and zero-page PDFs raise PDFLoadError.
    """
    path = Path(file_path)
    if path.is_dir():
        raise IsADirectoryError(f"Expected a PDF file, got a directory: {path}")
    try:
        content = path.read_bytes()
    except FileNotFoundError as exc:
        raise FileNotFoundError(f"PDF file not found: {path}") from exc

    if not content:
        raise PDFLoadError(f"PDF file is empty: {path}")

    try:
        with pymupdf.open(stream=content) as document:
            if not document.is_pdf:
                raise PDFLoadError(f"File is not a PDF: {path}")
            if document.needs_pass:
                raise PDFLoadError(f"PDF is encrypted: {path}")
            metadata = dict(document.metadata or {})
            if metadata.get("encryption"):
                raise PDFLoadError(f"PDF is encrypted: {path}")
            if document.is_repaired:
                raise PDFLoadError(f"PDF is damaged and required repair: {path}")
            if document.page_count == 0:
                raise PDFLoadError(f"PDF contains no pages: {path}")

            pages = tuple(
                PDFPage(page_number=page_number, text=page.get_text("text"))
                for page_number, page in enumerate(document, start=1)
            )
    except (pymupdf.FileDataError, RuntimeError) as exc:
        raise PDFLoadError(f"Could not read PDF data (invalid or damaged file): {path}") from exc

    return PDFDocument(
        source_path=path,
        file_id=hashlib.sha256(content).hexdigest(),
        metadata=metadata,
        pages=pages,
    )


def main() -> None:
    """Load a PDF from the command line and print a JSON summary."""
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("file_path", type=Path, help="Path to the PDF to ingest")
    args = parser.parse_args()
    try:
        document = load_pdf(args.file_path)
    except (OSError, PDFLoadError) as exc:
        parser.exit(1, f"Error: {exc}\n")

    print(json.dumps({
        "source_path": str(document.source_path),
        "file_id": document.file_id,
        "page_count": len(document.pages),
        "metadata": document.metadata,
        "pages_needing_ocr": [
            page.page_number for page in document.pages if page.needs_ocr
        ],
    }, indent=2))


if __name__ == "__main__":
    main()
