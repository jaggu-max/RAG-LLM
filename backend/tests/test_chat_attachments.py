from io import BytesIO

from fastapi import FastAPI
from fastapi.testclient import TestClient
from PIL import Image

from app.api import routes_chat
from app.api.routes_chat import router
from app.core.config import settings
from app.models.conversation_db import (
    add_conversation_attachment,
    add_message,
    create_conversation,
    get_conversation,
    get_conversation_attachment,
    init_conversation_db,
)
from app.models.schemas import AnswerType, ChatResponse


def create_test_client() -> TestClient:
    app = FastAPI()
    app.include_router(router, prefix="/api")
    return TestClient(app)


def png_bytes() -> bytes:
    output = BytesIO()
    Image.new("RGB", (4, 4), color="red").save(output, format="PNG")
    return output.getvalue()


def configure_test_storage(tmp_path, monkeypatch):
    monkeypatch.setattr(settings, "CONVERSATIONS_DB_PATH", str(tmp_path / "conversations.db"))
    monkeypatch.setattr(settings, "UPLOAD_PATH", str(tmp_path / "uploads"))
    init_conversation_db()


def test_image_upload_creates_persistent_conversation_attachment(tmp_path, monkeypatch):
    configure_test_storage(tmp_path, monkeypatch)

    response = create_test_client().post(
        "/api/chat/attachments",
        files={"file": ("photo.png", png_bytes(), "image/png")},
    )

    assert response.status_code == 200
    data = response.json()
    conversation_id = data["conversation_id"]
    attachment = data["attachment"]
    assert attachment["filename"] == "photo.png"
    assert attachment["file_url"] == f"/api/chat/attachments/{attachment['id']}/file"

    stored = get_conversation_attachment(attachment["id"])
    assert stored is not None
    assert stored["conversation_id"] == conversation_id
    assert open(stored["file_path"], "rb").read() == png_bytes()

    conversation = get_conversation(conversation_id)
    assert conversation is not None
    assert conversation["attachments"][0]["id"] == attachment["id"]
    assert "file_path" not in conversation["attachments"][0]


def test_chat_attachment_file_is_served_and_invalid_images_are_rejected(tmp_path, monkeypatch):
    configure_test_storage(tmp_path, monkeypatch)
    client = create_test_client()
    upload = client.post(
        "/api/chat/attachments",
        files={"file": ("photo.png", png_bytes(), "image/png")},
    )
    attachment_id = upload.json()["attachment"]["id"]

    file_response = client.get(f"/api/chat/attachments/{attachment_id}/file")
    invalid_response = client.post(
        "/api/chat/attachments",
        files={"file": ("not-image.png", b"plain text", "image/png")},
    )

    assert file_response.status_code == 200
    assert file_response.content == png_bytes()
    assert invalid_response.status_code == 400


def test_chat_rejects_attachment_from_another_conversation(tmp_path, monkeypatch):
    configure_test_storage(tmp_path, monkeypatch)
    first_conversation = create_conversation("First chat")
    second_conversation = create_conversation("Second chat")
    image_path = tmp_path / "image.png"
    image_path.write_bytes(png_bytes())
    attachment = add_conversation_attachment(
        first_conversation["id"],
        "photo.png",
        "image/png",
        str(image_path),
    )

    response = create_test_client().post(
        "/api/chat",
        json={
            "message": "What is in this image?",
            "model": "local_qwen",
            "conversation_id": second_conversation["id"],
            "attachment_ids": [attachment["id"]],
            "use_knowledge_base": False,
        },
    )

    assert response.status_code == 400
    assert "do not belong" in response.json()["detail"]


def test_message_history_restores_its_image_attachment(tmp_path, monkeypatch):
    configure_test_storage(tmp_path, monkeypatch)
    conversation = create_conversation("Image chat")
    image_path = tmp_path / "image.png"
    image_path.write_bytes(png_bytes())
    attachment = add_conversation_attachment(
        conversation["id"],
        "photo.png",
        "image/png",
        str(image_path),
    )
    add_message(
        conversation["id"],
        role="user",
        content="Describe this image.",
        attachments=[attachment["id"]],
    )

    restored = get_conversation(conversation["id"])

    assert restored is not None
    assert restored["messages"][0]["attachments"][0]["id"] == attachment["id"]


def test_chat_saves_user_message_before_running_model(tmp_path, monkeypatch):
    configure_test_storage(tmp_path, monkeypatch)

    def process_after_user_is_saved(request, user_message_stored=False):
        assert user_message_stored is True
        conversation = get_conversation(request.conversation_id)
        assert conversation is not None
        assert conversation["messages"][0]["content"] == request.message
        return ChatResponse(
            answer="Ready.",
            answer_type=AnswerType.GENERAL_KNOWLEDGE,
            confidence=0.0,
            model="gemma3:4b",
            conversation_id=request.conversation_id,
        )

    monkeypatch.setattr(routes_chat, "process_query", process_after_user_is_saved)
    response = create_test_client().post(
        "/api/chat",
        json={"message": "Do you know Kannada?", "use_knowledge_base": False},
    )

    assert response.status_code == 200
    assert response.json()["answer"] == "Ready."
