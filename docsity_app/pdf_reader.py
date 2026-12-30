"""PDF text extraction using PyMuPDF."""
from pathlib import Path

try:
    import pymupdf as fitz
except ImportError:  # older PyMuPDF versions
    import fitz


def extract_text(pdf_path, max_pages: int = 2) -> str:
    """Return the text of the first `max_pages` pages of a PDF."""
    doc = fitz.open(str(pdf_path))
    try:
        pages = []
        for i in range(min(max_pages, len(doc))):
            pages.append(doc[i].get_text())
        return "\n".join(pages)
    finally:
        doc.close()


def file_size_mb(path) -> float:
    return Path(path).stat().st_size / (1024 * 1024)


def page_count(pdf_path) -> int:
    doc = fitz.open(str(pdf_path))
    try:
        return len(doc)
    finally:
        doc.close()
