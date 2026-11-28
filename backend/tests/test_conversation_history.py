import asyncio
import json
from datetime import date, datetime, time, timezone

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from app.api import routes_conversations
from app.core.config import settings
from app.models.conversation_db import (
    add_message,
    create_conversation,
    get_connection,
    init_conversation_db,
)
from app.models.schemas import ChatRequest
from app.rag import pipeline
from app.services import conversation_history_service as history


def configure_test_storage(tmp_path, monkeypatch):
    monkeypatch.setattr(
        settings,
        "CONVERSATIONS_DB_PATH",
        str(tmp_path / "conversations.db"),
    )
    init_conversation_db()


def create_history_client():
    app = FastAPI()
    app.include_router(routes_conversations.router, prefix="/api")
    return TestClient(app)


@pytest.mark.parametrize(
    ("query", "kind"),
    [
        ("What did I ask you yesterday?", "questions"),
        ("Show my last 10 questions.", "questions"),
        ("What project were we developing?", "archive"),
        ("Continue the project we discussed previously.", "continue"),
        ("What was the last error I shared?", "archive"),
        ("Summarize all my previous discussions about AI.", "summary"),
        ("What instructions did I give you earlier?", "archive"),
    ],
)
def test_classifies_requested_history_queries(query, kind):
    result = history.classify_history_question(query)

    assert result is not None
    assert result.kind == kind


def test_last_questions_use_stored_messages_and_exclude_active_request(
    tmp_path,
    monkeypatch,
):
    configure_test_storage(tmp_path, monkeypatch)
    conversation = create_conversation("Project chat")
    add_message(conversation["id"], "user", "Help me build the NEXUS RAG platform.")
    add_message(conversation["id"], "assistant", "We started with document ingestion.")
    add_message(conversation["id"], "user", "Add local conversation history search.")
    current_query = "Show my last 10 questions."
    add_message(conversation["id"], "user", current_query)
    monkeypatch.setattr(pipeline, "log_query", lambda *args: None)
    monkeypatch.setattr(
        pipeline,
        "_get_llm_functions",
        lambda _model: (
            lambda *args, **kwargs: pytest.fail("Question-list recall must not call the LLM."),
            None,
            "test-model",
        ),
    )

    response = pipeline.process_query(
        ChatRequest(
            message=current_query,
            conversation_id=conversation["id"],
            model="test-model",
        ),
        user_message_stored=True,
    )

    assert "Help me build the NEXUS RAG platform." in response.answer
    assert "Add local conversation history search." in response.answer
    assert current_query not in response.answer


def test_keyword_search_excludes_current_message_and_returns_paired_response(
    tmp_path,
    monkeypatch,
):
    configure_test_storage(tmp_path, monkeypatch)
    conversation = create_conversation("Upload troubleshooting")
    add_message(
        conversation["id"],
        "user",
        "I shared an error while uploading the document because its format was invalid.",
    )
    add_message(
        conversation["id"],
        "assistant",
        "The file format did not match its extension.",
    )
    current_query = "What was the last error I shared?"
    add_message(conversation["id"], "user", current_query)
    monkeypatch.setattr(history, "_semantic_message_ids", lambda *args: [])

    results = history.search_history(
        current_query,
        exclude_current=(conversation["id"], current_query),
    )

    assert len(results) == 1
    assert "format was invalid" in results[0]["content"]
    assert results[0]["assistant_response"] == "The file format did not match its extension."


def test_history_endpoint_filters_dates_and_paginates_chronologically(
    tmp_path,
    monkeypatch,
):
    configure_test_storage(tmp_path, monkeypatch)
    conversation = create_conversation("Dated conversation")
    entries = [
        (date(2024, 1, 1), time(23, 59), "Before range"),
        (date(2024, 1, 2), time(12, 0), "First in range"),
        (date(2024, 1, 2), time(12, 1), "Second in range"),
        (date(2024, 1, 3), time(0, 1), "After range"),
    ]
    message_ids = []
    for _, _, text in entries:
        message_ids.append(add_message(conversation["id"], "user", text)["id"])
    with get_connection() as conn:
        for message_id, (day, clock, _) in zip(message_ids, entries):
            created_at = datetime.combine(day, clock).astimezone(timezone.utc).isoformat()
            conn.execute(
                "UPDATE messages SET created_at = ? WHERE id = ?",
                (created_at, message_id),
            )
        conn.commit()

    response = create_history_client().get(
        "/api/conversations/history",
        params={
            "page": 1,
            "page_size": 1,
            "start_date": "2024-01-02",
            "end_date": "2024-01-02",
            "role": "user",
        },
    )

    assert response.status_code == 200
    body = response.json()
    assert body["total"] == 2
    assert [message["content"] for message in body["messages"]] == ["First in range"]


def test_streaming_history_recall_uses_archive_without_calling_model(
    tmp_path,
    monkeypatch,
):
    configure_test_storage(tmp_path, monkeypatch)
    conversation = create_conversation("Streaming history")
    add_message(conversation["id"], "user", "We discussed using Gemma for image recognition.")
    monkeypatch.setattr(pipeline, "log_query", lambda *args: None)
    monkeypatch.setattr(
        pipeline,
        "_get_llm_functions",
        lambda _model: (
            None,
            lambda *args, **kwargs: pytest.fail("Question-list recall must not call the LLM."),
            "test-model",
        ),
    )

    chunks = asyncio.run(
        _collect_stream(
            ChatRequest(
                message="Show my last 10 questions.",
                conversation_id=conversation["id"],
                model="test-model",
            )
        )
    )
    events = [
        json.loads(line.removeprefix("data: "))
        for chunk in chunks
        for line in chunk.splitlines()
        if line.startswith("data: ")
    ]
    content = "".join(
        event["content"] for event in events if event.get("type") == "content"
    )

    assert "Gemma for image recognition" in content
    assert any(event.get("type") == "done" for event in events)


async def _collect_stream(request):
    return [chunk async for chunk in pipeline.process_query_stream(request)]


def test_model_reasoning_tags_are_removed_from_complete_and_streamed_answers():
    raw_answer = "<think>I should reason privately.</think>The answer is social science."
    assert pipeline._clean_answer_text(raw_answer) == "The answer is social science."

    async def source_stream(*args, **kwargs):
        yield "Final answer begins <thi"
        yield "nk>do not show this</think> conclusion."

    async def collect():
        return [
            chunk
            async for chunk in pipeline._stream_clean_answer(
                source_stream,
                "question",
                "system",
                "test-model",
            )
        ]

    visible = "".join(asyncio.run(collect()))
    assert "Final answer begins" in visible
    assert "do not show this" not in visible
    assert "conclusion." in visible


def test_plain_text_reasoning_preamble_is_removed_from_complete_and_streamed_answers():
    raw_answer = (
        "Okay, the user is asking what social science is. I need to answer clearly.\n\n"
        "First, I should recall its main disciplines and choose a concise explanation.\n\n"
        "I'll keep the response brief and direct.\n\n"
        "Social science studies human society and relationships."
    )
    expected = "Social science studies human society and relationships."

    assert pipeline._clean_answer_text(raw_answer) == expected

    async def source_stream(*args, **kwargs):
        for offset in range(0, len(raw_answer), 13):
            yield raw_answer[offset:offset + 13]

    async def collect():
        return [
            chunk
            async for chunk in pipeline._stream_clean_answer(
                source_stream,
                "What is social science?",
                "system",
                "test-model",
            )
        ]

    visible = "".join(asyncio.run(collect()))
    assert visible == expected
    assert "the user is asking" not in visible.lower()


def test_general_chat_returns_only_final_text_from_model(tmp_path, monkeypatch):
    configure_test_storage(tmp_path, monkeypatch)
    monkeypatch.setattr(pipeline, "log_query", lambda *args: None)
    monkeypatch.setattr(
        pipeline,
        "_get_llm_functions",
        lambda _model: (
            lambda *args, **kwargs: (
                "Okay, the user is asking what social science is. I need to answer clearly.\n\n"
                "First, I should recall its main disciplines.\n\n"
                "I'll keep the response brief.\n\n"
                "Social science studies human society and relationships."
            ),
            None,
            "test-model",
        ),
    )

    response = pipeline.process_query(
        ChatRequest(
            message="What is social science?",
            model="test-model",
            use_knowledge_base=False,
        )
    )

    assert response.answer == "Social science studies human society and relationships."


def test_deleting_history_vectors_filters_by_conversation(monkeypatch):
    class FakeCollection:
        deleted = None

        def delete(self, **kwargs):
            self.deleted = kwargs

    collection = FakeCollection()
    monkeypatch.setattr(history, "_get_history_collection", lambda: collection)

    history.delete_history_vectors_for_conversation("conversation-123")

    assert collection.deleted == {"where": {"conversation_id": "conversation-123"}}
