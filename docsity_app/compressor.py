"""PDF compression using PyMuPDF.

Strategy (stop as soon as the target size is reached):
  1. Re-save with garbage collection + deflate (lossless, shrinks most files).
  2. Downsample embedded images progressively (200 -> 150 -> 110 -> 72 dpi).
The original file is never modified; the compressed copy is written to `dst`.
"""
from pathlib import Path

try:
    import pymupdf as fitz
except ImportError:
    import fitz


def _size_mb(path) -> float:
    return Path(path).stat().st_size / (1024 * 1024)


def _downsample_images(doc, dpi: int) -> None:
    """Re-render embedded images at a lower resolution."""
    zoom = dpi / 72.0
    for page in doc:
        for img in page.get_images(full=True):
            xref = img[0]
            try:
                rects = page.get_image_rects(xref)
                if not rects:
                    continue
                rect = rects[0]
                if rect.width < 72 or rect.height < 72:
                    continue  # skip tiny images (logos, icons)
                pix = page.get_pixmap(matrix=fitz.Matrix(zoom, zoom), clip=rect)
                page.replace_image(xref, pixmap=pix)
            except Exception:
                continue  # leave this image alone if anything goes wrong


def compress_pdf(src, dst, target_mb: float) -> float:
    """Compress `src` into `dst`. Returns the final size in MB."""
    src, dst = str(src), str(dst)

    doc = fitz.open(src)
    doc.save(dst, garbage=4, deflate=True, clean=True)
    doc.close()
    if _size_mb(dst) <= target_mb:
        return _size_mb(dst)

    for dpi in (200, 150, 110, 72):
        doc = fitz.open(src)
        _downsample_images(doc, dpi)
        doc.save(dst, garbage=4, deflate=True, clean=True)
        doc.close()
        if _size_mb(dst) <= target_mb:
            break

    return _size_mb(dst)
