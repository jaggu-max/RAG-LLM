"""API routes for conversation management."""

from __future__ import annotations

import asyncio
from datetime import date, datetime, time, timedelta, timezone
from pathlib import Path
from typing import Literal, Optional
from fastapi import APIRouter, HTTPException, Query
from pydantic import BaseModel
from app.services.image_generation_service import image_generation_service
from app.services.conversation_history_service import (
    delete_history_vectors_for_conversation,
    search_history,
)

from app.models.conversation_db import (
    create_conversation,
    conversation_exists,
    list_conversations,
    get_conversation,
    delete_conversation,
    delete_conversation_attachments,
    get_conversation_attachments,
    get_history_page,
)

router = APIRouter()


class CreateConversationRequest(BaseModel):
    title: Optional[str] = "New Conversation"


@router.post("/conversations")
async def create_new_conversation(req: CreateConversationRequest = CreateConversationRequest()):
    """Create a new conversation."""
    conv = create_conversation(title=req.title or "New Conversation")
    return conv


@router.get("/conversations")
async def get_all_conversations():
    """List all stored conversations."""
    conversations = list_conversations()
    return {"conversations": conversations}


@router.get("/conversations/history")
def get_conversation_history(
    page: int = Query(default=1, ge=1),
    page_size: int = Query(default=50, ge=1, le=200),
    start_date: Optional[date] = None,
    end_date: Optional[date] = None,
    conversation_id: Optional[str] = None,
    role: Optional[Literal["user", "assistant"]] = None,
):
    """Return a paginated, chronological view of the local conversation archive."""
    if start_date and end_date and start_date > end_date:
        raise HTTPException(status_code=400, detail="start_date must be on or before end_date.")

    start_at = (
        datetime.combine(start_date, time.min).astimezone(timezone.utc).isoformat()
        if start_date
        else None
    )
    end_at = (
        datetime.combine(end_date + timedelta(days=1), time.min)
        .astimezone(timezone.utc)
        .isoformat()
        if end_date
        else None
    )
    result = get_history_page(
        page=page,
        page_size=page_size,
        start_at=start_at,
        end_at=end_at,
        conversation_id=conversation_id,
        role=role,
    )
    return {
        **result,
        "page": page,
        "page_size": page_size,
    }


@router.get("/conversations/history/search")
def search_conversation_history(
    q: str = Query(min_length=2, max_length=1000),
    limit: int = Query(default=10, ge=1, le=50),
):
    """Search stored user questions by keyword and local embedding similarity."""
    results = search_history(q, limit=limit)
    return {
        "query": q,
        "count": len(results),
        "results": [
            {
                "id": item["id"],
                "conversation_id": item["conversation_id"],
                "title": item["title"],
                "created_at": item["created_at"],
                "user_message": item["content"],
                "assistant_response": item.get("assistant_response"),
            }
            for item in results
        ],
    }


@router.get("/conversations/{conversation_id}")
async def get_single_conversation(conversation_id: str):
    """Retrieve a single conversation by ID including its messages."""
    conv = get_conversation(conversation_id)
    if not conv:
        raise HTTPException(status_code=404, detail="Conversation not found")
    conv["images"] = image_generation_service.get_history(conversation_id)
    return conv


@router.delete("/conversations/{conversation_id}")
async def delete_single_conversation(conversation_id: str):
    """Delete a conversation and all its messages."""
    if not conversation_exists(conversation_id):
        raise HTTPException(status_code=404, detail="Conversation not found")
    try:
        await asyncio.to_thread(delete_history_vectors_for_conversation, conversation_id)
    except Exception as exc:
        raise HTTPException(
            status_code=503,
            detail="Could not remove the conversation's search index; the conversation was not deleted.",
        ) from exc
    attachments = get_conversation_attachments(conversation_id)
    for attachment in attachments:
        await asyncio.to_thread(
            Path(attachment["file_path"]).unlink,
            missing_ok=True,
        )
    delete_conversation_attachments(conversation_id)
    await image_generation_service.delete_conversation_images(conversation_id)
    success = delete_conversation(conversation_id)
    if not success:
        raise HTTPException(status_code=404, detail="Conversation not found")
    return {"status": "deleted", "id": conversation_id}
