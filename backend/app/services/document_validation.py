"""Validation helpers for uploaded document types and contents."""

from __future__ import annotations

import csv
import json
import mimetypes
import zipfile
from pathlib import Path, PurePosixPath
from typing import Optional, Tuple

from PIL import Image, UnidentifiedImageError

from app.core.security import ALLOWED_EXTENSIONS, sanitize_filename
from app.ingestion.processor import EXTENSION_TO_TYPE

GENERIC_MIME_TYPES = {"application/octet-stream", "binary/octet-stream"}
MIME_TYPES_BY_EXTENSION = {
    ".pdf": {"application/pdf"},
    ".doc": {"application/msword", "application/x-ole-storage"},
    ".docx": {"application/vnd.openxmlformats-officedocument.wordprocessingml.document", "application/zip"},
    ".ppt": {"application/vnd.ms-powerpoint", "application/x-ole-storage"},
    ".pptx": {"application/vnd.openxmlformats-officedocument.presentationml.presentation", "application/zip"},
    ".xls": {"application/vnd.ms-excel", "application/x-ole-storage"},
    ".xlsx": {"application/vnd.openxmlformats-officedocument.spreadsheetml.sheet", "application/zip"},
    ".odt": {"application/vnd.oasis.opendocument.text", "application/zip"},
    ".ods": {"application/vnd.oasis.opendocument.spreadsheet", "application/zip"},
    ".txt": {"text/plain"},
    ".rtf": {"application/rtf", "text/rtf", "application/x-rtf", "text/plain"},
    ".csv": {"text/csv", "application/csv", "application/vnd.ms-excel", "text/plain"},
    ".md": {"text/markdown", "text/x-markdown", "text/plain"},
    ".html": {"text/html", "application/xhtml+xml", "text/plain"},
    ".htm": {"text/html", "application/xhtml+xml", "text/plain"},
    ".json": {"application/json", "text/json", "text/plain"},
    ".jpg": {"image/jpeg", "image/pjpeg"},
    ".jpeg": {"image/jpeg", "image/pjpeg"},
    ".png": {"image/png"},
    ".webp": {"image/webp"},
}
OOXML_REQUIRED_MEMBERS = {
    ".docx": "word/document.xml",
    ".pptx": "ppt/presentation.xml",
    ".xlsx": "xl/workbook.xml",
    ".odt": "content.xml",
    ".ods": "content.xml",
}
IMAGE_FORMATS = {
    ".jpg": "JPEG",
    ".jpeg": "JPEG",
    ".png": "PNG",
    ".webp": "WEBP",
}
OLE_SIGNATURE = b"\xd0\xcf\x11\xe0\xa1\xb1\x1a\xe1"


def validate_upload_metadata(
    filename: str,
    content_type: Optional[str],
) -> Tuple[str, str, str, str]:
    """Return original basename, safe storage name, extension, and parser type."""
    original_name = PurePosixPath(filename.replace("\\", "/")).name
    if not original_name or original_name in {".", ".."}:
        raise ValueError("A valid filename is required.")
    if any(ord(char) < 32 for char in original_name):
        raise ValueError("Filenames cannot contain control characters.")

    extension = Path(original_name).suffix.lower()
    if extension not in ALLOWED_EXTENSIONS or extension not in EXTENSION_TO_TYPE:
        raise ValueError(
            f"Unsupported file type '{extension or '(no extension)'}'. "
            "Supported formats: PDF, DOC/DOCX, PPT/PPTX, XLS/XLSX, ODT/ODS, TXT, RTF, CSV, MD, HTML, JSON, JPG, PNG, and WEBP."
        )

    mime_type = (content_type or "").split(";", 1)[0].strip().lower()
    allowed_mime_types = MIME_TYPES_BY_EXTENSION.get(extension, set())
    if mime_type and mime_type not in GENERIC_MIME_TYPES and mime_type not in allowed_mime_types:
        guessed_type = mimetypes.guess_type(original_name)[0] or "unknown"
        raise ValueError(
            f"The uploaded MIME type '{mime_type}' does not match {original_name} "
            f"(expected {', '.join(sorted(allowed_mime_types)) or guessed_type})."
        )

    return original_name, sanitize_filename(original_name), extension, EXTENSION_TO_TYPE[extension]


def validate_document_content(filepath: str | Path, extension: str) -> None:
    """Validate file signatures and format structure before document parsing."""
    filepath = Path(filepath)
    if not filepath.is_file() or filepath.stat().st_size == 0:
        raise ValueError("The uploaded file is empty or unavailable.")

    with filepath.open("rb") as source:
        header = source.read(8192)

    if extension == ".pdf":
        if not header.startswith(b"%PDF-"):
            raise ValueError("The file is not a valid PDF (missing the PDF signature).")
        try:
            import fitz

            with fitz.open(filepath) as document:
                if document.is_encrypted:
                    raise ValueError("Password-protected PDFs cannot be indexed.")
                if len(document) == 0:
                    raise ValueError("The PDF contains no pages.")
        except ValueError:
            raise
        except Exception as exc:
            raise ValueError(f"The PDF is corrupted or unreadable: {exc}") from exc
        return

    if extension in OOXML_REQUIRED_MEMBERS:
        try:
            with zipfile.ZipFile(filepath) as archive:
                members = archive.infolist()
                if len(members) > 10_000:
                    raise ValueError("The Office document contains too many archive entries.")
                if sum(member.file_size for member in members) > 500 * 1024 * 1024:
                    raise ValueError("The Office document expands beyond the 500 MB processing limit.")
                names = {member.filename for member in members}
                required = OOXML_REQUIRED_MEMBERS[extension]
                if required not in names:
                    raise ValueError(f"The file is not a valid {extension[1:].upper()} document.")
        except zipfile.BadZipFile as exc:
            raise ValueError(f"The {extension[1:].upper()} file is corrupted or unreadable.") from exc
        return

    if extension in {".doc", ".ppt", ".xls"}:
        if not header.startswith(OLE_SIGNATURE):
            raise ValueError(f"The file is not a valid legacy {extension[1:].upper()} document.")
        return

    if extension in IMAGE_FORMATS:
        try:
            with Image.open(filepath) as image:
                if image.format != IMAGE_FORMATS[extension]:
                    raise ValueError(
                        f"The image contents do not match the {extension[1:].upper()} extension."
                    )
                if image.width * image.height > 50_000_000:
                    raise ValueError("Image dimensions are too large to process.")
                image.verify()
        except UnidentifiedImageError as exc:
            raise ValueError("The uploaded image is corrupted or not a supported image.") from exc
        except OSError as exc:
            raise ValueError("The uploaded image is corrupted or unreadable.") from exc
        return

    if extension == ".rtf":
        if not header.lstrip().startswith(b"{\\rtf"):
            raise ValueError("The file does not contain a valid RTF signature.")
        return

    if extension == ".json":
        try:
            with filepath.open("r", encoding="utf-8-sig") as source:
                json.load(source)
        except (UnicodeDecodeError, json.JSONDecodeError) as exc:
            raise ValueError(f"The JSON file is invalid: {exc}") from exc
        return

    if extension == ".csv":
        try:
            with filepath.open("r", encoding="utf-8-sig", newline="") as source:
                sample = source.read(65536)
                source.seek(0)
                if "\x00" in sample:
                    raise ValueError("The CSV file contains binary data.")
                next(csv.reader(source), None)
        except UnicodeDecodeError:
            try:
                with filepath.open("r", encoding="latin-1", newline="") as source:
                    next(csv.reader(source), None)
            except csv.Error as exc:
                raise ValueError(f"The CSV file is malformed: {exc}") from exc
        except csv.Error as exc:
            raise ValueError(f"The CSV file is malformed: {exc}") from exc
        return

    if extension in {".txt", ".md", ".html", ".htm"}:
        try:
            with filepath.open("r", encoding="utf-8-sig") as source:
                sample = source.read(65536)
        except UnicodeDecodeError:
            try:
                with filepath.open("r", encoding="cp1252") as source:
                    sample = source.read(65536)
            except UnicodeDecodeError as exc:
                raise ValueError("The file is not readable text.") from exc
        if "\x00" in sample:
            raise ValueError("The file contains binary data, not readable text.")
