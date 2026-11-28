"""HTML parser — extracts readable page text while dropping active content."""

from __future__ import annotations

from pathlib import Path
from typing import Any, Dict, List, Tuple

from bs4 import BeautifulSoup

from app.utils.text import clean_text


def parse(filepath: str | Path) -> List[Tuple[str, Dict[str, Any]]]:
    filepath = Path(filepath)
    soup = BeautifulSoup(filepath.read_bytes(), "html.parser")
    for element in soup(["script", "style", "noscript", "template"]):
        element.decompose()

    text = clean_text(soup.get_text("\n", strip=True))
    if not text:
        return []

    return [(text, {"source_type": "html", "title": soup.title.get_text(strip=True) if soup.title else ""})]
