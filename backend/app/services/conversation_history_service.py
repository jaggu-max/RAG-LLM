"""Search and paginate the local conversation archive."""

from __future__ import annotations

import logging
import re
import threading
from dataclasses import dataclass
from datetime import date, datetime, time, timedelta, timezone
from typing import Any, Dict, List, Optional, Tuple

from app.models.conversation_db import (
    get_current_user_message_id,
    get_history_messages_by_ids,
    get_latest_user_messages,
    get_pending_history_messages,
    mark_history_messages_indexed,
    search_messages_fts,
)

log = logging.getLogger(__name__)

_COLLECTION_NAME = "nexus_conversation_history"
_collection_lock = threading.Lock()
_history_collection = None
_INDEX_BATCH_SIZE = 64
_SEARCH_LIMIT_MAX = 50
_STOP_WORDS = {
    "about", "all", "and", "are", "before", "can", "conversation", "conversations",
    "did", "discuss", "discussed", "discussion", "earlier", "for", "from", "have",
    "history", "i", "me", "my", "of", "our", "previous", "previously",
    "remember", "show", "the", "then", "this", "to", "was", "we", "what", "when",
    "where", "which", "who", "with", "you", "yesterday",
}


@dataclass(frozen=True)
class HistoryQuestion:
    kind: str
    query: str
    limit: int = 8
    start_at: Optional[str] = None
    end_at: Optional[str] = None


def _get_history_collection():
    global _history_collection
    if _history_collection is None:
        with _collection_lock:
            if _history_collection is None:
                from app.models.database import get_chroma_client

                _history_collection = get_chroma_client().get_or_create_collection(
                    name=_COLLECTION_NAME,
                    metadata={"hnsw:space": "cosine"},
                )
    return _history_collection


def _embedding_service():
    from app.services.embedding_service import EmbeddingService

    return EmbeddingService()


def index_pending_history_messages(max_messages: Optional[int] = None) -> int:
    """Backfill user-message vectors without changing SQLite's role as source of truth."""
    indexed = 0
    collection = None
    embedding_service = _embedding_service()
    while max_messages is None or indexed < max_messages:
        batch_limit = _INDEX_BATCH_SIZE
        if max_messages is not None:
            batch_limit = min(batch_limit, max_messages - indexed)
        messages = get_pending_history_messages(batch_limit)
        if not messages:
            break

        embeddings = embedding_service.embed_batch(
            [message["content"] for message in messages]
        )
        if collection is None:
            collection = _get_history_collection()
        collection.upsert(
            ids=[message["id"] for message in messages],
            embeddings=embeddings,
            documents=[message["content"] for message in messages],
            metadatas=[
                {
                    "message_id": message["id"],
                    "conversation_id": message["conversation_id"],
                    "role": "user",
                    "created_at": message["created_at"],
                }
                for message in messages
            ],
        )
        mark_history_messages_indexed([message["id"] for message in messages])
        indexed += len(messages)
    return indexed


def delete_history_vectors_for_conversation(conversation_id: str) -> None:
    """Remove secondary semantic-index entries for a deleted conversation."""
    _get_history_collection().delete(where={"conversation_id": conversation_id})


def _fts_query(query: str) -> Optional[str]:
    tokens = re.findall(r"[\w]{2,}", query.casefold())
    distinct: List[str] = []
    for token in tokens:
        if token not in distinct and (token not in _STOP_WORDS or token in {"ai", "it"}):
            distinct.append(token)
    if not distinct:
        distinct = list(dict.fromkeys(tokens))
    if not distinct:
        return None
    return " OR ".join(f'"{token}"' for token in distinct[:12])


def _semantic_message_ids(query: str, limit: int, exclude_id: Optional[str]) -> List[str]:
    try:
        index_pending_history_messages(max_messages=_INDEX_BATCH_SIZE)
        embedding = _embedding_service().embed(query)
        response = _get_history_collection().query(
            query_embeddings=[embedding],
            n_results=limit,
            where={"role": "user"},
            include=["metadatas", "distances"],
        )
    except Exception:
        log.warning("Semantic conversation-history search is unavailable; using keyword matches.", exc_info=True)
        return []

    ids = response.get("ids", [[]])[0]
    metadatas = response.get("metadatas", [[]])[0]
    result: List[str] = []
    for message_id, metadata in zip(ids, metadatas):
        stored_id = (metadata or {}).get("message_id", message_id)
        if stored_id != exclude_id and stored_id not in result:
            result.append(stored_id)
    return result


def search_history(
    query: str,
    limit: int = 8,
    exclude_current: Optional[Tuple[str, str]] = None,
) -> List[Dict[str, Any]]:
    """Combine FTS keyword ranking and local embedding search over archived questions."""
    limit = max(1, min(limit, _SEARCH_LIMIT_MAX))
    exclude_id = (
        get_current_user_message_id(*exclude_current)
        if exclude_current
        else None
    )

    keyword_matches: List[Dict[str, Any]] = []
    fts_query = _fts_query(query)
    if fts_query:
        keyword_matches = search_messages_fts(
            fts_query,
            limit=limit * 2,
            exclude_current=exclude_current,
        )
    semantic_ids = _semantic_message_ids(query, limit * 2, exclude_id)

    rank_scores: Dict[str, float] = {}
    for ranked_ids in (
        [message["id"] for message in keyword_matches],
        semantic_ids,
    ):
        for rank, message_id in enumerate(ranked_ids, start=1):
            rank_scores[message_id] = rank_scores.get(message_id, 0.0) + 1.0 / (60 + rank)

    ordered_ids = sorted(rank_scores, key=lambda message_id: rank_scores[message_id], reverse=True)
    messages = get_history_messages_by_ids(ordered_ids)
    return messages[:limit]


def _local_day_range(day: date) -> Tuple[str, str]:
    start_local = datetime.combine(day, time.min).astimezone()
    end_local = datetime.combine(day + timedelta(days=1), time.min).astimezone()
    return (
        start_local.astimezone(timezone.utc).isoformat(),
        end_local.astimezone(timezone.utc).isoformat(),
    )


def _query_day_range(query: str) -> Optional[Tuple[str, str]]:
    lowered = query.casefold()
    today = datetime.now().astimezone().date()
    if re.search(r"\byesterday\b", lowered):
        return _local_day_range(today - timedelta(days=1))
    if re.search(r"\btoday\b", lowered):
        return _local_day_range(today)
    match = re.search(r"\b(20\d{2}-\d{2}-\d{2})\b", lowered)
    if match:
        try:
            return _local_day_range(date.fromisoformat(match.group(1)))
        except ValueError:
            return None
    return None


def classify_history_question(query: str) -> Optional[HistoryQuestion]:
    """Recognize explicit recall requests without rerouting ordinary chat."""
    lowered = query.casefold()
    day_range = _query_day_range(lowered)
    asks_about_questions = bool(
        re.search(r"\b(ask|asked|question|questions|prompts?)\b", lowered)
    )
    if day_range and asks_about_questions:
        return HistoryQuestion("questions", query, 100, *day_range)

    last_count = re.search(r"\blast\s+(\d{1,3})\s+(?:questions?|prompts?)\b", lowered)
    if last_count:
        return HistoryQuestion("questions", query, min(int(last_count.group(1)), 100))
    if asks_about_questions and re.search(
        r"\b(previous|previously|earlier|before|past|history|previously)\b",
        lowered,
    ):
        return HistoryQuestion("group_questions", query, 30)

    continue_request = bool(re.search(r"\b(continue|resume|pick up)\b", lowered))
    history_cue = bool(re.search(
        r"\b(previous|previously|earlier|before|past|remember|recall|"
        r"discussed|discussion|history|last time|used to|we talked)\b",
        lowered,
    ))
    project_recall = "project" in lowered and bool(
        re.search(r"\b(we|i|develop|developing|building|working|discussed)\b", lowered)
    )
    error_recall = "error" in lowered and bool(
        re.search(r"\b(last|previous|earlier|shared|sent|showed|gave)\b", lowered)
    )
    instruction_recall = "instruction" in lowered and bool(
        re.search(r"\b(previous|earlier|before|gave|told|asked)\b", lowered)
    )
    if not (history_cue or project_recall or error_recall or instruction_recall):
        return None

    if continue_request:
        kind = "continue"
    elif re.search(r"\b(summarize|summarise|summary|overview)\b", lowered):
        kind = "summary"
    else:
        kind = "archive"
    return HistoryQuestion(kind, query, 12 if kind == "continue" else 10)


def retrieve_history_for_question(
    history_question: HistoryQuestion,
    current_conversation_id: Optional[str],
    current_query: str,
) -> List[Dict[str, Any]]:
    exclude_current = (
        (current_conversation_id, current_query)
        if current_conversation_id
        else None
    )
    if history_question.kind == "questions":
        return get_latest_user_messages(
            limit=history_question.limit,
            start_at=history_question.start_at,
            end_at=history_question.end_at,
            exclude_current=exclude_current,
        )
    if history_question.kind == "group_questions":
        return get_latest_user_messages(
            limit=history_question.limit,
            exclude_current=exclude_current,
        )
    return search_history(
        history_question.query,
        limit=history_question.limit,
        exclude_current=exclude_current,
    )


def format_question_list(messages: List[Dict[str, Any]], query: str) -> str:
    """Format actual stored questions and timestamps without generating facts."""
    if not messages:
        day_range = _query_day_range(query)
        if day_range:
            return "I searched your saved local conversation history, but found no stored questions for that date."
        return "I searched your saved local conversation history, but found no earlier user questions."

    lines = [f"I found {len(messages)} stored question{'s' if len(messages) != 1 else ''}:"]
    for message in messages:
        created_at = datetime.fromisoformat(message["created_at"])
        local_time = created_at.astimezone().strftime("%Y-%m-%d %H:%M")
        title = message.get("title") or "Untitled conversation"
        lines.append(f"- {local_time} — {title}: “{message['content']}”")
    return "\n".join(lines)


def format_archive_context(messages: List[Dict[str, Any]]) -> str:
    """Serialize retrieved source messages as quoted, untrusted archive data."""
    if not messages:
        return ""
    sections = []
    for message in messages:
        created_at = datetime.fromisoformat(message["created_at"]).astimezone()
        sections.append(
            f"Conversation: {message.get('title') or 'Untitled conversation'}\n"
            f"Date: {created_at.strftime('%Y-%m-%d %H:%M %Z')}\n"
            f"Stored user message: {message['content']}\n"
            f"Stored assistant response: {message.get('assistant_response') or '(no assistant response recorded)'}"
        )
    return "\n\n--- ARCHIVE ENTRY ---\n\n".join(sections)
