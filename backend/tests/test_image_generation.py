import asyncio

import httpx
import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient
from pydantic import ValidationError

from app.api import routes_images
from app.api.routes_images import router
from app.core.config import settings
from app.models.conversation_db import create_conversation, get_conversation, init_conversation_db
from app.models.schemas import ImageGenerationRequest
from app.services.image_generation_service import (
    CHECKPOINT_DIRECTORY,
    CHECKPOINT_DOWNLOAD_URL,
    SD15_CHECKPOINT,
    RESOLUTIONS,
    ImageGenerationService,
    build_sd15_workflow,
    checkpoint_is_available,
    image_generation_service,
)


def create_test_client() -> TestClient:
    app = FastAPI()
    app.include_router(router, prefix="/api")
    return TestClient(app)


def test_sd15_workflow_uses_cpu_friendly_defaults():
    workflow = build_sd15_workflow(
        prompt="A red paper kite",
        width=512,
        height=512,
        checkpoint=SD15_CHECKPOINT,
        seed=42,
    )

    assert workflow["1"]["inputs"]["ckpt_name"] == "v1-5-pruned-emaonly.safetensors"
    assert workflow["2"]["inputs"]["text"] == "A red paper kite"
    assert workflow["4"]["inputs"] == {
        "width": 512,
        "height": 512,
        "batch_size": 1,
    }
    assert workflow["5"]["inputs"]["steps"] == 16
    assert workflow["5"]["inputs"]["seed"] == 42


def test_384_resolution_uses_8_sampling_steps():
    width, height, steps = RESOLUTIONS["384x384"]
    workflow = build_sd15_workflow(
        prompt="A red paper kite",
        width=width,
        height=height,
        checkpoint=SD15_CHECKPOINT,
        steps=steps,
    )

    assert workflow["4"]["inputs"]["width"] == 384
    assert workflow["4"]["inputs"]["height"] == 384
    assert workflow["5"]["inputs"]["steps"] == 8
    assert ImageGenerationRequest(
        prompt="A red paper kite",
        resolution="384x384",
    ).resolution == "384x384"


def test_image_request_rejects_unsupported_resolutions():
    with pytest.raises(ValidationError):
        ImageGenerationRequest(prompt="A red paper kite", resolution="1024x1024")


def test_checkpoint_detection_uses_comfyui_checkpoint_options():
    available = {
        "CheckpointLoaderSimple": {
            "input": {
                "required": {
                    "ckpt_name": [[SD15_CHECKPOINT, "other.safetensors"]]
                }
            }
        }
    }
    missing = {
        "CheckpointLoaderSimple": {
            "input": {"required": {"ckpt_name": [["other.safetensors"]]}}
        }
    }

    assert checkpoint_is_available(available)
    assert not checkpoint_is_available(missing)
    assert not checkpoint_is_available({})


def test_status_reports_comfyui_offline(monkeypatch):
    async def unavailable():
        return False

    monkeypatch.setattr(image_generation_service, "is_online", unavailable)
    response = create_test_client().get("/api/images/status")

    assert response.status_code == 200
    assert response.json()["status"] == "offline"


def test_status_reports_required_checkpoint_readiness(monkeypatch):
    async def available():
        return True

    async def checkpoint_exists():
        return True, None

    monkeypatch.setattr(image_generation_service, "is_online", available)
    monkeypatch.setattr(image_generation_service, "check_checkpoint", checkpoint_exists)
    monkeypatch.setattr(image_generation_service, "jobs", {})
    response = create_test_client().get("/api/images/status")

    assert response.status_code == 200
    assert response.json()["checkpoint_ready"] is True
    assert response.json()["status"] == "online"


def test_generate_returns_service_unavailable_when_comfyui_is_offline(monkeypatch):
    async def unavailable():
        return False

    monkeypatch.setattr(image_generation_service, "is_online", unavailable)
    response = create_test_client().post(
        "/api/images/generate",
        json={"prompt": "A red paper kite", "resolution": "512x512"},
    )

    assert response.status_code == 503
    assert response.json()["detail"] == "ComfyUI is offline."


def test_generate_explains_how_to_install_missing_checkpoint(monkeypatch):
    async def available():
        return True

    async def checkpoint_missing():
        return False, (
            f"Download it from {CHECKPOINT_DOWNLOAD_URL} and place it in "
            f"{CHECKPOINT_DIRECTORY}."
        )

    monkeypatch.setattr(image_generation_service, "is_online", available)
    monkeypatch.setattr(image_generation_service, "check_checkpoint", checkpoint_missing)
    response = create_test_client().post(
        "/api/images/generate",
        json={"prompt": "A red paper kite", "resolution": "512x512"},
    )

    assert response.status_code == 503
    assert CHECKPOINT_DOWNLOAD_URL in response.json()["detail"]
    assert CHECKPOINT_DIRECTORY in response.json()["detail"]


def test_generate_queues_job_without_using_chat_route(monkeypatch):
    async def available():
        return True

    async def checkpoint_exists():
        return True, None

    async def queued_generation(_image_id):
        return None

    monkeypatch.setattr(image_generation_service, "is_online", available)
    monkeypatch.setattr(image_generation_service, "check_checkpoint", checkpoint_exists)
    monkeypatch.setattr(
        routes_images,
        "create_conversation",
        lambda title: {"id": "test-conversation-id", "title": title},
    )

    def create_job(prompt, resolution, conversation_id=None):
        assert conversation_id == "test-conversation-id"
        return {
            "image_id": "test-image-id",
            "status": "queued",
            "prompt": prompt,
            "resolution": resolution,
            "conversation_id": conversation_id,
            "image_url": None,
            "download_url": None,
            "error": None,
            "created_at": "2026-11-25T12:00:00+00:00",
        }

    monkeypatch.setattr(
        image_generation_service,
        "create_job",
        create_job,
    )
    monkeypatch.setattr(image_generation_service, "generate", queued_generation)

    response = create_test_client().post(
        "/api/images/generate",
        json={"prompt": "A red paper kite", "resolution": "512x512"},
    )

    assert response.status_code == 202
    assert response.json()["image_id"] == "test-image-id"
    assert response.json()["status"] == "queued"
    assert response.json()["conversation_id"] == "test-conversation-id"


def test_chat_image_generation_saves_prompt_to_linked_conversation(tmp_path, monkeypatch):
    monkeypatch.setattr(
        settings,
        "CONVERSATIONS_DB_PATH",
        str(tmp_path / "conversations.db"),
    )
    init_conversation_db()
    conversation = create_conversation("Krishna image")

    async def available():
        return True

    async def checkpoint_exists():
        return True, None

    async def queued_generation(_image_id):
        return None

    monkeypatch.setattr(image_generation_service, "is_online", available)
    monkeypatch.setattr(image_generation_service, "check_checkpoint", checkpoint_exists)
    monkeypatch.setattr(
        image_generation_service,
        "create_job",
        lambda prompt, resolution, conversation_id=None: {
            "image_id": "test-chat-image",
            "status": "queued",
            "prompt": prompt,
            "resolution": resolution,
            "conversation_id": conversation_id,
            "image_url": None,
            "download_url": None,
            "error": None,
            "created_at": "2026-11-25T12:00:00+00:00",
        },
    )
    monkeypatch.setattr(image_generation_service, "generate", queued_generation)

    response = create_test_client().post(
        "/api/images/generate",
        json={
            "prompt": "Create a Krishna image",
            "resolution": "512x512",
            "conversation_id": conversation["id"],
            "record_in_conversation": True,
        },
    )

    assert response.status_code == 202
    assert response.json()["conversation_id"] == conversation["id"]
    stored = get_conversation(conversation["id"])
    assert stored is not None
    assert [message["content"] for message in stored["messages"]] == ["Create a Krishna image"]


def test_active_image_jobs_survive_service_restart(tmp_path):
    image_id = "0f1fe0bf4c6e440f82f10dd686e26708"
    service = ImageGenerationService(output_dir=tmp_path)
    service.jobs[image_id] = {
        "image_id": image_id,
        "status": "generating",
        "prompt": "A red paper kite",
        "resolution": "384x384",
        "conversation_id": "conversation-1",
        "prompt_id": "comfy-prompt-id",
        "image_url": None,
        "download_url": None,
        "error": None,
        "created_at": "2026-11-25T12:00:00+00:00",
    }

    service._save_history()
    reloaded = ImageGenerationService(output_dir=tmp_path)

    job = reloaded.get_job(image_id)
    assert job is not None
    assert job["status"] == "queued"
    assert job["prompt_id"] == "comfy-prompt-id"
    assert job["conversation_id"] == "conversation-1"
    assert reloaded.get_history("conversation-1")[0]["image_id"] == image_id


def test_timed_out_generation_is_retried_after_service_restart(tmp_path):
    image_id = "0f1fe0bf4c6e440f82f10dd686e26708"
    service = ImageGenerationService(output_dir=tmp_path)
    service.jobs[image_id] = {
        "image_id": image_id,
        "status": "failed",
        "prompt": "A red paper kite",
        "resolution": "384x384",
        "conversation_id": "conversation-1",
        "prompt_id": "comfy-prompt-id",
        "image_url": None,
        "download_url": None,
        "error": "ConnectTimeout",
        "created_at": "2026-11-25T12:00:00+00:00",
    }

    service._save_history()
    reloaded = ImageGenerationService(output_dir=tmp_path)

    job = reloaded.get_job(image_id)
    assert job is not None
    assert job["status"] == "queued"
    assert job["prompt_id"] == "comfy-prompt-id"
    assert job["conversation_id"] == "conversation-1"


def test_transient_comfyui_timeout_requeues_existing_prompt(tmp_path, monkeypatch):
    service = ImageGenerationService(output_dir=tmp_path)
    job = service.create_job(
        "A red paper kite",
        "384x384",
        conversation_id="conversation-1",
    )
    service.jobs[job["image_id"]]["prompt_id"] = "existing-comfy-prompt"
    scheduled = []
    monkeypatch.setattr(service, "_schedule_retry", scheduled.append)

    async def available():
        return True

    class TimeoutClient:
        async def __aenter__(self):
            return self

        async def __aexit__(self, *_args):
            return None

        async def get(self, _url):
            raise httpx.ConnectTimeout("temporary timeout")

    monkeypatch.setattr(
        "app.services.image_generation_service.httpx.AsyncClient",
        lambda **_kwargs: TimeoutClient(),
    )
    monkeypatch.setattr(service, "is_online", available)
    asyncio.run(service.generate(job["image_id"]))

    assert service.get_job(job["image_id"])["status"] == "queued"
    assert service.get_job(job["image_id"])["prompt_id"] == "existing-comfy-prompt"
    assert scheduled == [job["image_id"]]


def test_comfyui_disconnect_keeps_job_queued_for_retry(tmp_path, monkeypatch):
    service = ImageGenerationService(output_dir=tmp_path)
    service.base_url = "http://127.0.0.1:1"
    job = service.create_job(
        "A red paper kite",
        "384x384",
        conversation_id="conversation-1",
    )

    async def unavailable():
        return False

    monkeypatch.setattr(service, "is_online", unavailable)
    monkeypatch.setattr(service, "_schedule_retry", lambda _image_id: None)
    asyncio.run(service.generate(job["image_id"]))

    saved_job = service.get_job(job["image_id"])
    assert saved_job is not None
    assert saved_job["status"] == "queued"
    reloaded = ImageGenerationService(output_dir=tmp_path)
    assert reloaded.get_job(job["image_id"])["status"] == "queued"


def test_deleting_conversation_removes_only_its_image_jobs(tmp_path):
    first_id = "0f1fe0bf4c6e440f82f10dd686e26708"
    second_id = "1f1fe0bf4c6e440f82f10dd686e26708"
    service = ImageGenerationService(output_dir=tmp_path)
    for image_id, conversation_id in (
        (first_id, "conversation-1"),
        (second_id, "conversation-2"),
    ):
        (tmp_path / f"{image_id}.png").write_bytes(b"png")
        service.jobs[image_id] = {
            "image_id": image_id,
            "status": "completed",
            "prompt": "A red paper kite",
            "resolution": "384x384",
            "conversation_id": conversation_id,
            "image_url": f"/api/images/{image_id}/file",
            "download_url": f"/api/images/{image_id}/download",
            "error": None,
            "created_at": "2026-11-25T12:00:00+00:00",
        }

    asyncio.run(service.delete_conversation_images("conversation-1"))
    reloaded = ImageGenerationService(output_dir=tmp_path)

    assert not (tmp_path / f"{first_id}.png").exists()
    assert (tmp_path / f"{second_id}.png").exists()
    assert [job["image_id"] for job in reloaded.get_history()] == [second_id]


def test_completed_image_is_served_from_local_storage(tmp_path, monkeypatch):
    image_id = "local-image-id"
    image_path = tmp_path / f"{image_id}.png"
    image_path.write_bytes(b"\x89PNG\r\n\x1a\nimage-data")
    monkeypatch.setattr(image_generation_service, "output_dir", tmp_path)
    monkeypatch.setattr(
        image_generation_service,
        "jobs",
        {image_id: {"status": "completed"}},
    )

    response = create_test_client().get(f"/api/images/{image_id}/file")

    assert response.status_code == 200
    assert response.headers["content-type"] == "image/png"
    assert response.content.startswith(b"\x89PNG\r\n\x1a\n")


def test_completed_image_history_survives_service_restart(tmp_path):
    image_id = "0f1fe0bf4c6e440f82f10dd686e26708"
    (tmp_path / f"{image_id}.png").write_bytes(b"\x89PNG\r\n\x1a\n")
    service = ImageGenerationService(output_dir=tmp_path)
    service.jobs[image_id] = {
        "image_id": image_id,
        "status": "completed",
        "prompt": "A red paper kite",
        "resolution": "384x384",
        "image_url": f"/api/images/{image_id}/file",
        "download_url": f"/api/images/{image_id}/download",
        "error": None,
        "created_at": "2026-11-25T12:00:00+00:00",
    }

    service._save_history()
    reloaded = ImageGenerationService(output_dir=tmp_path)

    history = reloaded.get_history()
    assert len(history) == 1
    assert history[0]["image_id"] == image_id
    assert history[0]["prompt"] == "A red paper kite"
    assert history[0]["resolution"] == "384x384"


def test_existing_png_is_recovered_as_legacy_image_history(tmp_path):
    image_id = "0f1fe0bf4c6e440f82f10dd686e26708"
    png_header = (
        b"\x89PNG\r\n\x1a\n"
        + b"\x00\x00\x00\x0dIHDR"
        + (384).to_bytes(4, "big")
        + (384).to_bytes(4, "big")
    )
    (tmp_path / f"{image_id}.png").write_bytes(png_header)

    service = ImageGenerationService(output_dir=tmp_path)

    history = service.get_history()
    assert len(history) == 1
    assert history[0]["prompt"] == "Previously generated image (prompt unavailable)."
    assert history[0]["resolution"] == "384x384"


def test_image_history_route_returns_latest_completed_jobs(monkeypatch):
    image_id = "0f1fe0bf4c6e440f82f10dd686e26708"
    monkeypatch.setattr(
        image_generation_service,
        "get_history",
        lambda conversation_id=None: [{
            "image_id": image_id,
            "status": "completed",
            "prompt": "A red paper kite",
            "resolution": "384x384",
            "created_at": "2026-11-25T12:00:00+00:00",
            "image_url": f"/api/images/{image_id}/file",
            "download_url": f"/api/images/{image_id}/download",
            "error": None,
        }],
    )

    response = create_test_client().get("/api/images/history")

    assert response.status_code == 200
    assert response.json()["images"][0]["image_id"] == image_id
