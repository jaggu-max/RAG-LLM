"""Reindex API route — trigger full re-ingestion."""

from fastapi import APIRouter, BackgroundTasks

from app.core.logging import get_logger
from app.ingestion.processor import index_all_files, resolve_document_file_path
from app.models.database import list_documents, update_document

log = get_logger(__name__)

router = APIRouter()


@router.post("/reindex")
async def reindex(background_tasks: BackgroundTasks):
    """Trigger a full reindex of all documents in the dataset directory."""
    log.info("Full reindex triggered via API")
    for document in list_documents():
        if resolve_document_file_path(document.get("file_path", "")).is_file():
            update_document(document["id"], status="processing", error_message="")
    background_tasks.add_task(index_all_files)
    return {"message": "Reindex scheduled.", "status": "processing"}
