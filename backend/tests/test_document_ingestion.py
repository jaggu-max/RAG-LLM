import asyncio
import subprocess
from pathlib import Path

import fitz
import openpyxl
import pytest
from docx import Document
from fastapi import FastAPI
from fastapi.testclient import TestClient
from PIL import Image
from pptx import Presentation
from pptx.util import Inches

from app.api import routes_documents
from app.core.config import settings
from app.ingestion.parsers import images, office
from app.models.database import get_document, init_db
from app.services.document_validation import (
    OLE_SIGNATURE,
    validate_document_content,
    validate_upload_metadata,
)
from app.services import document_service


def _create_pdf(path: Path, text: str = "PDF document page") -> None:
    document = fitz.open()
    page = document.new_page()
    page.insert_text((72, 72), text)
    document.save(path)
    document.close()


def _create_docx(path: Path) -> None:
    document = Document()
    document.add_heading("Word title", level=1)
    document.add_paragraph("Word parser text")
    document.save(path)


def _create_pptx(path: Path) -> None:
    presentation = Presentation()
    slide = presentation.slides.add_slide(presentation.slide_layouts[6])
    shape = slide.shapes.add_textbox(Inches(1), Inches(1), Inches(5), Inches(1))
    shape.text = "Presentation slide text"
    presentation.save(path)


def _create_xlsx(path: Path) -> None:
    workbook = openpyxl.Workbook()
    sheet = workbook.active
    sheet.title = "Report"
    sheet.append(["Name", "Value"])
    sheet.append(["Nexus", "Spreadsheet row"])
    workbook.save(path)


def _make_image(path: Path, format_name: str) -> None:
    Image.new("RGB", (32, 24), color="white").save(path, format=format_name)


@pytest.mark.parametrize(
    ("extension", "create_file", "parser_name", "expected_text"),
    [
        (".pdf", lambda path: _create_pdf(path), "pdf", "PDF document page"),
        (".docx", _create_docx, "docx", "Word parser text"),
        (".pptx", _create_pptx, "pptx", "Presentation slide text"),
        (".xlsx", _create_xlsx, "xlsx", "Spreadsheet row"),
        (".txt", lambda path: path.write_text("Plain text contents", encoding="utf-8"), "txt", "Plain text contents"),
        (".rtf", lambda path: path.write_text(r"{\rtf1\ansi RTF parser text}", encoding="utf-8"), "office", "RTF parser text"),
        (".csv", lambda path: path.write_text("Name,Value\nNexus,CSV row\n", encoding="utf-8"), "csv", "CSV row"),
        (".md", lambda path: path.write_text("# Markdown title\nMarkdown parser text", encoding="utf-8"), "markdown", "Markdown parser text"),
        (".html", lambda path: path.write_text("<title>Page</title><p>HTML parser text</p><script>hidden</script>", encoding="utf-8"), "html", "HTML parser text"),
        (".json", lambda path: path.write_text('{"label":"JSON parser text"}', encoding="utf-8"), "json", "JSON parser text"),
    ],
)
def test_supported_document_parsers(extension, create_file, parser_name, expected_text, tmp_path):
    path = tmp_path / f"sample{extension}"
    create_file(path)
    validate_document_content(path, extension)

    parser = __import__(f"app.ingestion.parsers.{parser_name}", fromlist=["parse"])
    sections = parser.parse(path)

    assert sections
    assert expected_text in "\n".join(text for text, _ in sections)
    if extension == ".pdf":
        assert sections[0][1]["page_number"] == 1
    if extension == ".pptx":
        assert sections[0][1]["slide_number"] == 1
    if extension == ".xlsx":
        assert sections[0][1]["sheet_name"] == "Report"


@pytest.mark.parametrize(
    ("extension", "format_name"),
    [(".jpg", "JPEG"), (".jpeg", "JPEG"), (".png", "PNG"), (".webp", "WEBP")],
)
def test_supported_image_formats_validate_and_extract_text(extension, format_name, tmp_path, monkeypatch):
    path = tmp_path / f"sample{extension}"
    _make_image(path, format_name)
    validate_document_content(path, extension)
    monkeypatch.setattr(images, "_preprocess_image", lambda _: [])
    monkeypatch.setattr(images, "_run_tesseract", lambda _: "Readable image text from mocked OCR")
    monkeypatch.setattr(images, "_run_easyocr", lambda _: "")

    sections = images.parse(path)

    assert sections[0][0] == "Readable image text from mocked OCR"
    assert sections[0][1]["page_number"] == 1


def test_image_description_is_not_mistaken_for_a_placeholder():
    assert not images._is_forbidden_placeholder("The visual content is a chart.")
    assert images._is_forbidden_placeholder("Visual content")


@pytest.mark.parametrize(("extension", "target_format"), [(".doc", "pdf"), (".ppt", "pdf"), (".xls", "xlsx")])
def test_legacy_office_formats_convert_and_keep_location_metadata(
    extension, target_format, tmp_path, monkeypatch
):
    source = tmp_path / f"legacy{extension}"
    source.write_bytes(OLE_SIGNATURE + b"legacy-office-content")
    validate_document_content(source, extension)
    monkeypatch.setattr(office, "_find_libreoffice", lambda: "soffice-test")

    def fake_conversion(command, **kwargs):
        output_dir = Path(command[command.index("--outdir") + 1])
        target = command[command.index("--convert-to") + 1]
        converted = output_dir / f"{source.stem}.{target}"
        if target == "pdf":
            _create_pdf(converted, "Converted legacy office text")
        else:
            _create_xlsx(converted)
        return subprocess.CompletedProcess(command, 0)

    monkeypatch.setattr(office.subprocess, "run", fake_conversion)
    sections = office.parse(source)

    assert sections
    if extension == ".ppt":
        assert sections[0][1]["slide_number"] == 1
    elif extension == ".xls":
        assert sections[0][1]["sheet_name"] == "Report"
    else:
        assert sections[0][1]["page_number"] == 1


def test_html_alias_and_mime_validation(tmp_path):
    path = tmp_path / "page.htm"
    path.write_text("<p>Alias page</p>", encoding="utf-8")

    original, safe_name, extension, file_type = validate_upload_metadata("page.htm", "text/html")
    validate_document_content(path, extension)

    assert (original, safe_name, file_type) == ("page.htm", "page.htm", "html")
    with pytest.raises(ValueError, match="does not match"):
        validate_upload_metadata("page.htm", "application/pdf")


def test_corrupt_and_mismatched_contents_are_rejected(tmp_path):
    corrupt_pdf = tmp_path / "corrupt.pdf"
    corrupt_pdf.write_bytes(b"not a PDF")
    with pytest.raises(ValueError, match="PDF signature"):
        validate_document_content(corrupt_pdf, ".pdf")

    corrupt_image = tmp_path / "corrupt.png"
    corrupt_image.write_bytes(b"not a PNG")
    with pytest.raises(ValueError, match="corrupted"):
        validate_document_content(corrupt_image, ".png")

    corrupt_json = tmp_path / "corrupt.json"
    corrupt_json.write_text("{", encoding="utf-8")
    with pytest.raises(ValueError, match="JSON file is invalid"):
        validate_document_content(corrupt_json, ".json")


def test_batch_upload_returns_per_file_results_and_preserves_original_name(tmp_path, monkeypatch):
    monkeypatch.setattr(settings, "DB_PATH", str(tmp_path / "documents.db"))
    monkeypatch.setattr(settings, "UPLOAD_PATH", str(tmp_path / "uploads"))
    init_db()
    monkeypatch.setattr(routes_documents, "process_staged_documents", lambda _: None)
    app = FastAPI()
    app.include_router(routes_documents.router, prefix="/api")

    response = TestClient(app).post(
        "/api/documents/upload/batch",
        files=[
            ("files", ("report final.txt", b"Supported text", "text/plain")),
            ("files", ("wrong.txt", b"not accepted", "application/pdf")),
            ("files", ("unsupported.exe", b"binary", "application/octet-stream")),
        ],
    )

    assert response.status_code == 200
    results = response.json()["documents"]
    assert [item["status"] for item in results] == ["pending", "failed", "failed"]
    assert results[0]["filename"] == "report final.txt"
    stored = get_document(results[0]["document_id"])
    assert stored["filename"] == "report final.txt"
    assert Path(stored["file_path"]).read_bytes() == b"Supported text"
    assert results[1]["error_message"]
    assert results[2]["error_message"]


def test_processing_marks_corrupted_upload_failed_with_reason(tmp_path, monkeypatch):
    monkeypatch.setattr(settings, "DB_PATH", str(tmp_path / "documents.db"))
    monkeypatch.setattr(settings, "UPLOAD_PATH", str(tmp_path / "uploads"))
    init_db()

    staged = asyncio.run(document_service.upload_document(
        "broken.pdf",
        b"not a PDF",
        "application/pdf",
    ))
    document_service.process_staged_document(staged["document_id"])

    stored = get_document(staged["document_id"])
    assert stored["status"] == "failed"
    assert "PDF signature" in stored["error_message"]
