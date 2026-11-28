"""Chat API route — query the RAG pipeline."""

from __future__ import annotations

from io import BytesIO
from pathlib import Path
from typing import Optional
import uuid

from fastapi import APIRouter, File, Form, HTTPException, UploadFile
from fastapi.responses import FileResponse, StreamingResponse
from PIL import Image, UnidentifiedImageError
from starlette.concurrency import run_in_threadpool

from app.core.config import settings
from app.core.security import sanitize_filename
from app.models.conversation_db import (
    add_message,
    add_conversation_attachment,
    conversation_exists,
    create_conversation,
    delete_conversation_attachment,
    get_conversation_attachment,
    get_conversation_attachments,
)
from app.models.schemas import ChatRequest, ChatResponse
from app.rag.pipeline import process_query, process_query_stream

router = APIRouter()
MAX_CHAT_IMAGE_SIZE_BYTES = 10 * 1024 * 1024
IMAGE_FORMAT_EXTENSIONS = {"JPEG": ".jpg", "PNG": ".png", "WEBP": ".webp"}


@router.post("/chat/attachments")
async def upload_chat_attachment(
    file: UploadFile = File(...),
    conversation_id: Optional[str] = Form(default=None),
):
    if not file.filename:
        raise HTTPException(status_code=400, detail="No image filename was provided.")

    content = await file.read(MAX_CHAT_IMAGE_SIZE_BYTES + 1)
    if not content:
        raise HTTPException(status_code=400, detail="The selected image is empty.")
    if len(content) > MAX_CHAT_IMAGE_SIZE_BYTES:
        raise HTTPException(status_code=413, detail="Images must be 10 MB or smaller.")

    safe_filename = sanitize_filename(file.filename)
    try:
        with Image.open(BytesIO(content)) as image:
            image_format = image.format or ""
            if image_format not in IMAGE_FORMAT_EXTENSIONS:
                raise HTTPException(
                    status_code=415,
                    detail="Use a JPEG, PNG, or WebP image.",
                )
            if image.width * image.height > 50_000_000:
                raise HTTPException(status_code=413, detail="Image dimensions are too large.")
            image.verify()
    except UnidentifiedImageError as exc:
        raise HTTPException(status_code=400, detail="The uploaded file is not a valid image.") from exc
    except OSError as exc:
        raise HTTPException(status_code=400, detail="The uploaded image could not be read.") from exc

    if conversation_id:
        if not conversation_exists(conversation_id):
            raise HTTPException(status_code=404, detail="Conversation not found.")
    else:
        title = f"Image: {Path(safe_filename).stem}"
        conversation_id = create_conversation(title=title[:35])["id"]

    attachment_id = uuid.uuid4().hex
    extension = IMAGE_FORMAT_EXTENSIONS[image_format]
    attachment_dir = Path(settings.UPLOAD_PATH) / "chat_attachments"
    attachment_dir.mkdir(parents=True, exist_ok=True)
    image_path = attachment_dir / f"{attachment_id}{extension}"
    image_path.write_bytes(content)

    try:
        attachment = add_conversation_attachment(
            conversation_id=conversation_id,
            filename=safe_filename,
            content_type=Image.MIME[image_format],
            file_path=str(image_path),
        )
    except Exception:
        image_path.unlink(missing_ok=True)
        raise

    return {"conversation_id": conversation_id, "attachment": attachment}


@router.get("/chat/attachments/{attachment_id}/file")
async def get_chat_attachment_file(attachment_id: str):
    attachment = get_conversation_attachment(attachment_id)
    if not attachment:
        raise HTTPException(status_code=404, detail="Image attachment not found.")
    file_path = Path(attachment["file_path"])
    if not file_path.is_file():
        raise HTTPException(status_code=404, detail="Image attachment file is missing.")
    return FileResponse(
        file_path,
        media_type=attachment["content_type"],
    )


@router.delete("/chat/attachments/{attachment_id}")
async def remove_chat_attachment(attachment_id: str, conversation_id: str):
    attachment = get_conversation_attachment(attachment_id)
    if not attachment or attachment["conversation_id"] != conversation_id:
        raise HTTPException(status_code=404, detail="Image attachment not found.")
    file_path = Path(attachment["file_path"])
    if file_path.exists():
        file_path.unlink()
    delete_conversation_attachment(attachment_id)
    return {"status": "deleted", "id": attachment_id}


@router.post("/chat", response_model=ChatResponse)
async def chat(request: ChatRequest):
    """Send a query to the RAG pipeline and receive a response."""
    if request.conversation_id:
        if not conversation_exists(request.conversation_id):
            raise HTTPException(status_code=404, detail="Conversation not found.")
    else:
        request.conversation_id = create_conversation()["id"]

    if request.attachment_ids:
        attachments = get_conversation_attachments(
            request.conversation_id,
            request.attachment_ids,
        )
        if len(attachments) != len(request.attachment_ids):
            raise HTTPException(
                status_code=400,
                detail="One or more attached images do not belong to this conversation.",
            )
    add_message(
        conversation_id=request.conversation_id,
        role="user",
        content=request.message,
        attachments=request.attachment_ids,
    )
    return await run_in_threadpool(process_query, request, True)


@router.post("/chat/stream")
async def chat_stream(request: ChatRequest):
    """Stream a response from the RAG pipeline using SSE."""
    return StreamingResponse(
        process_query_stream(request),
        media_type="text/event-stream",
        headers={
            "Cache-Control": "no-cache",
            "Connection": "keep-alive",
            "X-Accel-Buffering": "no",
        },
    )
