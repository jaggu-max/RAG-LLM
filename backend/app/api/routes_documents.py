"""Document management API routes."""

from __future__ import annotations

import json

from fastapi import APIRouter, BackgroundTasks, File, HTTPException, UploadFile

from app.core.config import settings
from app.ingestion.processor import resolve_document_file_path
from app.models.schemas import (
    DocumentBatchItemResponse,
    DocumentBatchUploadResponse,
    DocumentListResponse,
    DocumentResponse,
    DocumentStatus,
    DocumentUploadResponse,
)
from app.models.database import update_document
from app.services.document_service import (
    delete_document_by_id,
    get_document_by_id,
    list_documents,
    process_staged_document,
    process_staged_documents,
    reprocess_ocr_document,
    trigger_reindex,
    upload_document,
)

router = APIRouter()


@router.get("/documents")
async def get_documents():
    """List all documents."""
    docs = list_documents()
    items = []
    for d in docs:
        items.append(DocumentResponse(
            id=d["id"],
            filename=d["filename"],
            file_type=d["file_type"],
            size_bytes=d.get("size_bytes", 0),
            chunks=d.get("chunks", 0),
            status=DocumentStatus(d.get("status", "pending")),
            indexed_at=d.get("indexed_at"),
            updated_at=d.get("updated_at"),
            file_hash=d.get("file_hash", ""),
            error_message=d.get("error_message") or None,
        ))
    return DocumentListResponse(documents=items, total=len(items))


@router.get("/documents/{doc_id}")
async def get_document(doc_id: str):
    """Get a single document's details."""
    doc = get_document_by_id(doc_id)
    if not doc:
        raise HTTPException(status_code=404, detail="Document not found")
    return DocumentResponse(
        id=doc["id"],
        filename=doc["filename"],
        file_type=doc["file_type"],
        size_bytes=doc.get("size_bytes", 0),
        chunks=doc.get("chunks", 0),
        status=DocumentStatus(doc.get("status", "pending")),
        indexed_at=doc.get("indexed_at"),
        updated_at=doc.get("updated_at"),
        file_hash=doc.get("file_hash", ""),
        error_message=doc.get("error_message") or None,
    )


@router.get("/documents/{doc_id}/content")
async def get_document_content(doc_id: str):
    """Get document details along with indexed text chunks for the viewer modal."""
    doc = get_document_by_id(doc_id)
    if not doc:
        raise HTTPException(status_code=404, detail="Document not found")

    from app.models.database import get_document_chunks
    chunks = get_document_chunks(doc_id)
    actual_chunks_count = len(chunks) if chunks else doc.get("chunks", 0)
    full_text = "\n\n--- CHUNK BREAK ---\n\n".join(c["text"] for c in chunks) if chunks else "No text extracted yet."

    layout_blocks = []
    raw_ocr_text = ""
    structured_ocr_text = ""
    if chunks:
        for c in chunks:
            meta = c.get("metadata") or {}
            if isinstance(meta, str):
                try:
                    meta = json.loads(meta)
                except Exception:
                    meta = {}
            if not raw_ocr_text and meta.get("raw_ocr"):
                raw_ocr_text = meta.get("raw_ocr")
            if not structured_ocr_text and meta.get("structured_ocr"):
                structured_ocr_text = meta.get("structured_ocr")
            lbs = meta.get("layout_blocks")
            if lbs:
                if isinstance(lbs, str):
                    try:
                        lbs = json.loads(lbs)
                    except Exception:
                        lbs = []
                if isinstance(lbs, list):
                    layout_blocks.extend(lbs)

    return {
        "id": doc["id"],
        "filename": doc["filename"],
        "file_type": doc["file_type"],
        "size_bytes": doc.get("size_bytes", 0),
        "chunks_count": actual_chunks_count,
        "status": doc.get("status", "pending"),
        "full_text": full_text,
        "raw_ocr": raw_ocr_text or full_text,
        "structured_ocr": structured_ocr_text or full_text,
        "layout_blocks": layout_blocks,
        "chunks": chunks,
        "file_path": doc.get("file_path", ""),
    }


@router.get("/documents/{doc_id}/file")
async def serve_document_file(doc_id: str):
    """Serve the raw uploaded document file inline if renderable (PDF, TXT, images)."""
    doc = get_document_by_id(doc_id)
    if not doc:
        raise HTTPException(status_code=404, detail="Document not found")

    from pathlib import Path
    from fastapi.responses import FileResponse

    file_path = Path(doc["file_path"])
    if not file_path.exists():
        raise HTTPException(status_code=404, detail="Physical file missing on server")

    ext = file_path.suffix.lower()
    if ext == ".pdf":
        media_type = "application/pdf"
    elif ext in (".png", ".jpg", ".jpeg", ".webp"):
        media_type = f"image/{ext.lstrip('.') if ext != '.jpg' else 'jpeg'}"
    else:
        media_type = None

    headers = {"Content-Disposition": f"inline; filename=\"{doc['filename']}\""}
    return FileResponse(path=str(file_path), media_type=media_type, headers=headers)


@router.get("/documents/{doc_id}/preview")
async def get_document_preview(doc_id: str):
    """Get preview metadata for a document (converting PPTX/DOCX if needed)."""
    try:
        from app.services.preview_service import get_or_create_preview
        meta = get_or_create_preview(doc_id)
        return meta
    except ValueError as e:
        raise HTTPException(status_code=404, detail=str(e))
    except Exception as e:
        raise HTTPException(status_code=500, detail=f"Failed to generate preview: {e}")


@router.get("/documents/{doc_id}/preview/pdf")
async def serve_preview_pdf(doc_id: str):
    """Serve converted preview PDF with inline disposition."""
    from app.services.preview_service import get_preview_pdf_path
    pdf_path = get_preview_pdf_path(doc_id)
    if not pdf_path or not pdf_path.exists():
        # Fallback to generating preview
        from app.services.preview_service import get_or_create_preview
        get_or_create_preview(doc_id)
        pdf_path = get_preview_pdf_path(doc_id)

    if not pdf_path or not pdf_path.exists():
        raise HTTPException(status_code=404, detail="Preview PDF unavailable for this document")

    from fastapi.responses import FileResponse
    doc = get_document_by_id(doc_id)
    filename = doc["filename"] if doc else "preview.pdf"
    headers = {"Content-Disposition": f"inline; filename=\"preview_{filename}.pdf\""}
    return FileResponse(path=str(pdf_path), media_type="application/pdf", headers=headers)


@router.get("/documents/{doc_id}/preview/slide/{page_num}")
async def serve_preview_slide(doc_id: str, page_num: int):
    """Serve rendered slide PNG image inline."""
    from app.services.preview_service import get_slide_image_path
    img_path = get_slide_image_path(doc_id, page_num)
    if not img_path or not img_path.exists():
        # Fallback generate preview
        from app.services.preview_service import get_or_create_preview
        get_or_create_preview(doc_id)
        img_path = get_slide_image_path(doc_id, page_num)

    if not img_path or not img_path.exists():
        raise HTTPException(status_code=404, detail=f"Slide image {page_num} not found")

    from fastapi.responses import FileResponse
    headers = {"Content-Disposition": f"inline; filename=\"slide_{page_num}.png\""}
    return FileResponse(path=str(img_path), media_type="image/png", headers=headers)


@router.get("/documents/{doc_id}/download")
async def download_document_file(doc_id: str):
    """Explicitly download the original document with attachment disposition."""
    doc = get_document_by_id(doc_id)
    if not doc:
        raise HTTPException(status_code=404, detail="Document not found")

    from pathlib import Path
    from fastapi.responses import FileResponse

    file_path = Path(doc["file_path"])
    if not file_path.exists():
        raise HTTPException(status_code=404, detail="Physical file missing on server")

    headers = {"Content-Disposition": f"attachment; filename=\"{doc['filename']}\""}
    return FileResponse(path=str(file_path), headers=headers)


@router.post("/documents/upload", response_model=DocumentUploadResponse)
async def upload(
    background_tasks: BackgroundTasks,
    file: UploadFile = File(...),
):
    """Upload a document for ingestion."""
    if not file.filename:
        raise HTTPException(status_code=400, detail="No filename provided")

    try:
        content = await file.read(settings.MAX_UPLOAD_SIZE_MB * 1024 * 1024 + 1)
        result = await upload_document(file.filename, content, file.content_type)
        background_tasks.add_task(process_staged_document, result["document_id"])
        return DocumentUploadResponse(**result)
    except ValueError as e:
        raise HTTPException(status_code=400, detail=str(e))
    finally:
        await file.close()


@router.post("/documents/upload/batch", response_model=DocumentBatchUploadResponse)
async def upload_batch(
    background_tasks: BackgroundTasks,
    files: list[UploadFile] = File(...),
):
    """Stage multiple files and process accepted items outside the async request."""
    if not files:
        raise HTTPException(status_code=400, detail="At least one file is required.")

    max_bytes = settings.MAX_UPLOAD_SIZE_MB * 1024 * 1024
    results = []
    queued_ids = []
    for file in files:
        filename = file.filename or "(unnamed file)"
        try:
            content = await file.read(max_bytes + 1)
            if len(content) > max_bytes:
                raise ValueError(f"File too large. Maximum: {settings.MAX_UPLOAD_SIZE_MB} MB")
            staged = await upload_document(filename, content, file.content_type)
            queued_ids.append(staged["document_id"])
            results.append(DocumentBatchItemResponse(
                filename=staged["filename"],
                document_id=staged["document_id"],
                status=DocumentStatus.PENDING,
            ))
        except ValueError as exc:
            results.append(DocumentBatchItemResponse(
                filename=filename,
                status=DocumentStatus.FAILED,
                error_message=str(exc),
            ))
        finally:
            await file.close()

    if queued_ids:
        background_tasks.add_task(process_staged_documents, queued_ids)

    accepted = len(queued_ids)
    return DocumentBatchUploadResponse(
        documents=results,
        total=len(results),
        accepted=accepted,
        rejected=len(results) - accepted,
    )


@router.delete("/documents/{doc_id}")
async def delete_document(doc_id: str):
    """Delete a document and its indexed data."""
    success = delete_document_by_id(doc_id)
    if not success:
        raise HTTPException(status_code=404, detail="Document not found")
    return {"message": "Document deleted successfully"}


@router.post("/documents/{doc_id}/reindex")
async def reindex_document(doc_id: str, background_tasks: BackgroundTasks):
    """Force re-index of a specific document."""
    doc = get_document_by_id(doc_id)
    if not doc or not resolve_document_file_path(doc["file_path"]).is_file():
        raise HTTPException(status_code=404, detail="Document not found or file missing")
    update_document(doc_id, status="processing", error_message="")
    background_tasks.add_task(trigger_reindex, doc_id)
    return {"message": "Document re-index scheduled", "document_id": doc_id, "status": "processing"}


@router.post("/documents/{doc_id}/reprocess_ocr")
async def reprocess_ocr(doc_id: str, background_tasks: BackgroundTasks):
    """Force purge of old placeholder chunks and re-run OCR & vision fallback."""
    doc = get_document_by_id(doc_id)
    if not doc or not resolve_document_file_path(doc["file_path"]).is_file():
        raise HTTPException(status_code=404, detail="Document not found or physical file missing")
    update_document(doc_id, status="processing", error_message="")
    background_tasks.add_task(reprocess_ocr_document, doc_id)
    return {"message": "OCR reprocessing scheduled", "document_id": doc_id, "status": "processing"}

