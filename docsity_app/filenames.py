"""Safe, resume-friendly PDF filenames generated from AI metadata."""
import re
import unicodedata
from pathlib import Path

MAX_STEM_LENGTH = 120
_RESERVED_NAMES = {
    "CON", "PRN", "AUX", "NUL",
    *(f"COM{i}" for i in range(1, 10)),
    *(f"LPT{i}" for i in range(1, 10)),
}


def _path_key(path) -> str:
    return str(Path(path).resolve(strict=False)).casefold()


def sanitize_filename(value: str, fallback: str = "Document") -> str:
    """Return a Windows-safe PDF filename, without trusting AI-provided paths."""
    value = unicodedata.normalize("NFKC", str(value or "")).strip()
    value = re.sub(r"(?i)(?:\.pdf)+$", "", value).strip()
    value = unicodedata.normalize("NFKD", value).encode("ascii", "ignore").decode("ascii")
    cleaned = "".join(
        char if char.isascii() and (char.isalnum() or char in "_-") else "_"
        for char in value
    )
    cleaned = re.sub(r"_+", "_", cleaned).strip(" ._-")
    if not cleaned:
        cleaned = Path(fallback).stem
        cleaned = re.sub(r"[^A-Za-z0-9_-]+", "_", cleaned).strip(" ._-") or "Document"
    cleaned = cleaned[:MAX_STEM_LENGTH].rstrip(" ._-") or "Document"
    if cleaned.split(".", 1)[0].upper() in _RESERVED_NAMES:
        cleaned = f"_{cleaned}"
    return f"{cleaned}.pdf"


def metadata_filename(meta: dict, source_name: str) -> str:
    """Use the AI name, with a deterministic metadata-based fallback."""
    proposed = meta.get("filename") or meta.get("file_name") or ""
    if str(proposed).strip():
        return sanitize_filename(proposed, source_name)

    unit = re.sub(r"\s+", "_", str(meta.get("unit_code") or "").strip())
    parts = [part for part in (
        unit,
        re.sub(r"\s+", "_", str(meta.get("subject") or "").strip()),
        re.sub(r"\s+", "_", str(meta.get("doc_type") or "").strip()),
    ) if part]
    year = re.search(r"(?:19|20)\d{2}", str(meta.get("academic_year") or ""))
    if year:
        parts.append(year.group(0))
    return sanitize_filename("_".join(parts) or source_name, source_name)


def unique_path(directory, filename: str, reserved=(), keep=None) -> Path:
    """Find a non-existing path, including paths reserved by another folder.

    Comparison is case-insensitive on every OS so tests and Windows see the
    same collision rules. ``keep`` allows a file to retain its current name.
    """
    directory = Path(directory)
    keep_key = _path_key(keep) if keep is not None else None
    # Reserved files may live in Finished, so compare their filenames rather
    # than their full paths with a candidate in the input folder.
    reserved_names = {Path(path).name.casefold() for path in reserved}
    if directory.exists():
        reserved_names.update(path.name.casefold() for path in directory.iterdir())
    stem = Path(filename).stem
    candidate = directory / filename
    number = 1
    while True:
        key = _path_key(candidate)
        if key == keep_key:
            return candidate
        if candidate.name.casefold() not in reserved_names and not candidate.exists() and not candidate.is_symlink():
            return candidate
        number += 1
        candidate = directory / f"{stem} ({number}).pdf"


def rename_pdf(source, destination) -> Path:
    """Rename within one folder without overwriting an existing document."""
    source, destination = Path(source), Path(destination)
    if source.resolve() == destination.resolve():
        return source
    if destination.exists() or destination.is_symlink():
        raise FileExistsError(f"Refusing to overwrite {destination.name}")
    if len(str(destination.resolve(strict=False))) > 240:
        raise ValueError("The destination path is too long for a reliable Windows upload")
    return source.rename(destination)
