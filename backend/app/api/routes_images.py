"""Local image generation endpoints backed by ComfyUI."""

from __future__ import annotations

from typing import Optional

from fastapi import APIRouter, BackgroundTasks, HTTPException, Query
from fastapi.responses import FileResponse

from app.models.conversation_db import (
    add_message,
    conversation_exists,
    create_conversation,
    update_conversation_title_if_default,
)
from app.models.schemas import (
    ImageEngineStatusResponse,
    ImageGenerationHistoryResponse,
    ImageGenerationJobResponse,
    ImageGenerationRequest,
)
from app.services.image_generation_service import image_generation_service

router = APIRouter()


@router.get("/images/status", response_model=ImageEngineStatusResponse)
async def image_engine_status():
    return await image_generation_service.get_status()


@router.post(
    "/images/generate",
    response_model=ImageGenerationJobResponse,
    status_code=202,
)
async def generate_image(
    request: ImageGenerationRequest,
    background_tasks: BackgroundTasks,
):
    if not await image_generation_service.is_online():
        raise HTTPException(status_code=503, detail="ComfyUI is offline.")
    checkpoint_ready, checkpoint_error = await image_generation_service.check_checkpoint()
    if checkpoint_ready is not True:
        raise HTTPException(
            status_code=503,
            detail=checkpoint_error or "The required SD 1.5 checkpoint is unavailable.",
        )

    title = request.prompt.strip()
    if len(title) > 35:
        title = f"{title[:35]}..."

    conversation_id = request.conversation_id
    if conversation_id:
        if not conversation_exists(conversation_id):
            raise HTTPException(status_code=404, detail="Conversation not found.")
        update_conversation_title_if_default(conversation_id, title)
    else:
        conversation_id = create_conversation(title=title)["id"]

    job = image_generation_service.create_job(
        request.prompt,
        request.resolution,
        conversation_id=conversation_id,
    )
    if request.record_in_conversation:
        add_message(
            conversation_id=conversation_id,
            role="user",
            content=request.prompt,
        )
    background_tasks.add_task(image_generation_service.generate, job["image_id"])
    job["conversation_id"] = conversation_id
    return job


@router.get("/images/history", response_model=ImageGenerationHistoryResponse)
async def get_image_history(conversation_id: Optional[str] = Query(default=None)):
    return {"images": image_generation_service.get_history(conversation_id)}


@router.get("/images/{image_id}", response_model=ImageGenerationJobResponse)
async def get_image_job(image_id: str):
    job = image_generation_service.get_job(image_id)
    if not job:
        raise HTTPException(status_code=404, detail="Image generation job not found.")
    return job


@router.get("/images/{image_id}/file")
async def get_image_file(image_id: str):
    image_path = image_generation_service.get_image_path(image_id)
    if not image_path:
        raise HTTPException(status_code=404, detail="Generated image is not available.")
    return FileResponse(image_path, media_type="image/png")


@router.get("/images/{image_id}/download")
async def download_image(image_id: str):
    image_path = image_generation_service.get_image_path(image_id)
    if not image_path:
        raise HTTPException(status_code=404, detail="Generated image is not available.")
    return FileResponse(
        image_path,
        media_type="image/png",
        filename=f"nexus-{image_id}.png",
    )
