"""Office parser — ODS, ODT, RTF support."""

from __future__ import annotations

import os
import shutil
import subprocess
import tempfile
from pathlib import Path
from typing import Any, Dict, List, Tuple

from app.core.logging import get_logger
from app.utils.text import clean_text

log = get_logger(__name__)


def parse(filepath: str | Path) -> List[Tuple[str, Dict[str, Any]]]:
    filepath = Path(filepath)
    ext = filepath.suffix.lower()

    try:
        if ext == ".rtf":
            return _parse_rtf(filepath)
        elif ext == ".ods":
            return _parse_ods(filepath)
        elif ext == ".odt":
            return _parse_odt(filepath)
        elif ext in {".doc", ".ppt", ".xls"}:
            return _parse_legacy_office(filepath)
        else:
            log.warning("Unsupported office format: %s", ext)
            return []
    except Exception as e:
        log.error("Office parse error for %s: %s", filepath.name, e)
        raise


def _find_libreoffice() -> str:
    for executable in ("soffice", "soffice.com", "soffice.exe"):
        path = shutil.which(executable)
        if path:
            return path

    if os.name == "nt":
        for path in (
            Path(r"C:\Program Files\LibreOffice\program\soffice.exe"),
            Path(r"C:\Program Files (x86)\LibreOffice\program\soffice.exe"),
        ):
            if path.is_file():
                return str(path)

    raise ValueError(
        "Legacy DOC, PPT, and XLS files require LibreOffice. "
        "Install LibreOffice and ensure soffice is available, then re-index the file."
    )


def _parse_legacy_office(filepath: Path) -> List[Tuple[str, Dict[str, Any]]]:
    from app.ingestion.parsers import pdf, xlsx

    ext = filepath.suffix.lower()
    target_format = "xlsx" if ext == ".xls" else "pdf"
    with tempfile.TemporaryDirectory(prefix="nexus-office-") as temp_dir:
        output_dir = Path(temp_dir)
        profile_dir = output_dir / "profile"
        command = [
            _find_libreoffice(),
            f"-env:UserInstallation={profile_dir.as_uri()}",
            "--headless",
            "--convert-to",
            target_format,
            "--outdir",
            str(output_dir),
            str(filepath),
        ]
        try:
            subprocess.run(
                command,
                check=True,
                capture_output=True,
                text=True,
                timeout=180,
            )
        except subprocess.TimeoutExpired as exc:
            raise ValueError(f"LibreOffice timed out converting {filepath.suffix.upper()} file.") from exc
        except subprocess.CalledProcessError as exc:
            detail = (exc.stderr or exc.stdout or "").strip()
            raise ValueError(
                f"LibreOffice could not convert {filepath.suffix.upper()} file"
                + (f": {detail[:300]}" if detail else ".")
            ) from exc

        converted_path = output_dir / f"{filepath.stem}.{target_format}"
        if not converted_path.is_file():
            raise ValueError(
                f"LibreOffice did not produce a readable {target_format.upper()} file "
                f"from {filepath.suffix.upper()}."
            )

        if ext == ".xls":
            sections = xlsx.parse(converted_path)
            for _, metadata in sections:
                metadata["source_type"] = "xls"
            return sections

        sections = pdf.parse(converted_path)
        if ext == ".ppt":
            for _, metadata in sections:
                metadata["slide_number"] = metadata.get("page_number")
                metadata["source_type"] = "ppt"
        else:
            for _, metadata in sections:
                metadata["source_type"] = "doc"
        return sections


def _parse_rtf(filepath: Path) -> List[Tuple[str, Dict[str, Any]]]:
    from striprtf.striprtf import rtf_to_text
    raw = filepath.read_text(encoding="utf-8", errors="replace")
    text = rtf_to_text(raw)
    cleaned = clean_text(text)
    return [(cleaned, {"source_type": "rtf"})] if cleaned else []


def _parse_ods(filepath: Path) -> List[Tuple[str, Dict[str, Any]]]:
    import pandas as pd
    results = []
    xls = pd.ExcelFile(str(filepath), engine="odf")
    for sheet in xls.sheet_names:
        df = pd.read_excel(xls, sheet_name=sheet)
        if df.empty:
            continue
        row_texts = []
        for _, row in df.iterrows():
            parts = [f"{col}: {val}" for col, val in row.items()
                     if pd.notna(val) and str(val).strip()]
            if parts:
                row_texts.append("\n".join(parts))
        if row_texts:
            text = "\n\n".join(row_texts)
            results.append((clean_text(text), {
                "source_type": "ods", "sheet_name": sheet
            }))
    return results


def _parse_odt(filepath: Path) -> List[Tuple[str, Dict[str, Any]]]:
    from odf.opendocument import load as odf_load
    from odf.text import P
    doc = odf_load(str(filepath))
    paragraphs = doc.getElementsByType(P)
    texts = []
    for p in paragraphs:
        t = ""
        for node in p.childNodes:
            if hasattr(node, "data"):
                t += node.data
            elif hasattr(node, "__str__"):
                t += str(node)
        if t.strip():
            texts.append(t.strip())
    text = "\n".join(texts)
    cleaned = clean_text(text)
    return [(cleaned, {"source_type": "odt"})] if cleaned else []
