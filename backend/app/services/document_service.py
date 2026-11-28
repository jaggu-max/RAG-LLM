"""Document service — CRUD operations for document management."""

from __future__ import annotations

import asyncio
import hashlib
import uuid
from pathlib import Path
from typing import Any, Dict, List, Optional

from app.core.config import settings
from app.core.logging import get_logger
from app.core.security import validate_file_size
from app.ingestion.processor import process_file, reindex_document, remove_file
from app.models.database import (
    delete_document as db_delete,
    get_document,
    insert_document,
    list_documents as db_list,
    update_document,
)
from app.services.document_validation import validate_document_content, validate_upload_metadata

log = get_logger(__name__)


def list_documents() -> List[Dict[str, Any]]:
    return db_list()


def get_document_by_id(doc_id: str) -> Optional[Dict[str, Any]]:
    return get_document(doc_id)


def _write_staged_file(path: Path, content: bytes) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("xb") as destination:
        destination.write(content)


async def upload_document(
    filename: str,
    content: bytes,
    content_type: Optional[str] = None,
) -> Dict[str, Any]:
    """Persist an upload with pending metadata; a background worker indexes it."""
    original_name, safe_name, extension, file_type = validate_upload_metadata(
        filename, content_type
    )
    if Path(safe_name).suffix.lower() != extension:
        safe_name = f"{Path(safe_name).stem or 'document'}{extension}"
    if not content:
        raise ValueError("The uploaded file is empty.")
    if not validate_file_size(len(content)):
        raise ValueError(f"File too large. Maximum: {settings.MAX_UPLOAD_SIZE_MB} MB")

    doc_id = uuid.uuid4().hex
    destination = Path(settings.UPLOAD_PATH) / "documents" / doc_id / safe_name
    await asyncio.to_thread(_write_staged_file, destination, content)

    try:
        insert_document({
            "id": doc_id,
            "filename": original_name,
            "file_type": file_type,
            "file_path": str(destination.resolve()),
            "size_bytes": len(content),
            "file_hash": hashlib.sha256(content).hexdigest(),
            "status": "pending",
        })
    except Exception:
        await asyncio.to_thread(destination.unlink, missing_ok=True)
        raise

    log.info("Staged uploaded document %s (%d bytes)", doc_id, len(content))

    return {
        "document_id": doc_id,
        "filename": original_name,
        "status": "pending",
        "message": f"Document '{original_name}' uploaded and queued for processing.",
    }


def process_staged_document(doc_id: str) -> None:
    """Validate and index one staged document in a worker thread."""
    doc = get_document(doc_id)
    if not doc:
        log.warning("Queued document %s was removed before processing started", doc_id)
        return

    update_document(doc_id, status="processing", error_message="")
    filepath = Path(doc["file_path"])
    try:
        extension = filepath.suffix.lower()
        validate_document_content(filepath, extension)
        result = process_file(
            filepath,
            target_doc_id=doc_id,
            display_filename=doc["filename"],
        )
        current = get_document(doc_id)
        if not result and current and current.get("status") != "failed":
            update_document(
                doc_id,
                status="failed",
                error_message="Document processing did not produce an indexed result.",
            )
    except Exception as exc:
        log.exception("Document processing failed for %s", doc_id)
        update_document(doc_id, status="failed", error_message=str(exc)[:500])


def process_staged_documents(doc_ids: List[str]) -> None:
    """Process a batch sequentially in a background worker."""
    for doc_id in doc_ids:
        process_staged_document(doc_id)


def delete_document_by_id(doc_id: str) -> bool:
    """Delete a document and its data cleanly."""
    doc = get_document(doc_id)
    if not doc:
        return False

    file_path_str = doc.get("file_path", "")

    # 1. Remove from ChromaDB & FTS
    if file_path_str:
        try:
            remove_file(file_path_str)
        except Exception as e:
            log.warning("Failed remove_file for %s: %s", file_path_str, e)

    # 2. Delete physical file if present
    if file_path_str:
        fp = Path(file_path_str)
        if fp.exists():
            try:
                fp.unlink()
                log.info("Deleted physical file: %s", fp)
                try:
                    fp.parent.rmdir()
                except OSError:
                    pass
            except Exception as e:
                log.warning("Failed to unlink file %s: %s", fp, e)

    # 3. Delete ChromaDB vector embeddings by document_id directly
    try:
        from app.models.database import delete_from_chroma
        delete_from_chroma(doc_id)
    except Exception as e:
        log.warning("Failed delete_from_chroma for %s: %s", doc_id, e)

    # 4. Delete from SQLite DB
    try:
        db_delete(doc_id)
    except Exception as e:
        log.error("Failed SQLite delete for %s: %s", doc_id, e)

    log.info("Successfully deleted document ID: %s", doc_id)
    return True


def trigger_reindex(doc_id: str) -> Optional[str]:
    """Force re-index of a specific document."""
    return reindex_document(doc_id)


def reprocess_ocr_document(doc_id: str) -> Optional[str]:
    """Reprocess OCR for an image document by purging old chunks and running fresh OCR."""
    doc = get_document(doc_id)
    if not doc:
        return None

    from app.ingestion.processor import resolve_document_file_path, process_file
    resolved_path = resolve_document_file_path(doc.get("file_path", ""))
    if not resolved_path.exists():
        resolved_path = resolve_document_file_path(doc.get("filename", ""))
        if not resolved_path.exists():
            log.error("Reprocess OCR failed: Physical file missing for %s (%s)", doc_id, doc.get("filename"))
            return None

    log.info("Reprocessing OCR for document %s (%s) at %s...", doc_id, doc.get("filename"), resolved_path)
    return process_file(resolved_path, force=True)


def purge_and_reprocess_placeholder_images() -> int:
    """Scan database for image documents containing placeholder chunks and force re-index."""
    reprocessed_count = 0
    try:
        docs = db_list()
        for doc in docs:
            file_type = str(doc.get("file_type", "")).lower()
            if file_type in ("image", "png", "jpg", "jpeg", "webp"):
                doc_id = doc["id"]
                # Check if FTS chunks contain forbidden placeholders
                from app.models.database import get_document_chunks
                chunks = get_document_chunks(doc_id)
                has_placeholder = False
                if not chunks:
                    has_placeholder = True
                else:
                    for c in chunks:
                        txt_lower = str(c.get("text", "")).lower()
                        if "ocr processing complete" in txt_lower or "[image:" in txt_lower or "visual content" in txt_lower:
                            has_placeholder = True
                            break

                if has_placeholder:
                    log.info("Found broken placeholder chunks for image %s (%s). Reprocessing...", doc_id, doc.get("filename"))
                    res = reprocess_ocr_document(doc_id)
                    if res:
                        reprocessed_count += 1
    except Exception as e:
        log.error("Failed purging placeholder images: %s", e)
    return reprocessed_count

