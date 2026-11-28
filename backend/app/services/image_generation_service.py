"""Local Stable Diffusion image generation through the ComfyUI API."""

from __future__ import annotations

import asyncio
import json
import os
import re
import secrets
import time
import uuid
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Dict, Optional, Tuple

import httpx

from app.core.config import settings
from app.core.logging import get_logger

log = get_logger(__name__)

RESOLUTIONS: Dict[str, Tuple[int, int, int]] = {
    "384x384": (384, 384, 8),
    "512x512": (512, 512, 16),
    "512x768": (512, 768, 16),
    "768x512": (768, 512, 16),
}
SD15_CHECKPOINT = "v1-5-pruned-emaonly.safetensors"
CHECKPOINT_DOWNLOAD_URL = (
    "https://huggingface.co/Comfy-Org/stable-diffusion-1.5/"
    "blob/main/v1-5-pruned-emaonly.safetensors"
)
CHECKPOINT_DIRECTORY = "ComfyUI/models/checkpoints/"
CHECKPOINT_MISSING_MESSAGE = (
    f"Required checkpoint {SD15_CHECKPOINT} is missing. Download it from "
    f"{CHECKPOINT_DOWNLOAD_URL} and place it in {CHECKPOINT_DIRECTORY}, "
    "then restart ComfyUI."
)
POLL_INTERVAL_SECONDS = 2
PNG_SIGNATURE = b"\x89PNG\r\n\x1a\n"


def checkpoint_is_available(object_info: Dict[str, Any]) -> bool:
    node_info = object_info.get("CheckpointLoaderSimple", {})
    required_inputs = node_info.get("input", {}).get("required", {})
    checkpoint_options = required_inputs.get("ckpt_name", [])
    if not checkpoint_options or not isinstance(checkpoint_options[0], list):
        return False
    return SD15_CHECKPOINT in checkpoint_options[0]


def build_sd15_workflow(
    prompt: str,
    width: int,
    height: int,
    checkpoint: str,
    seed: Optional[int] = None,
    steps: int = 16,
) -> Dict[str, Any]:
    """Build a minimal CPU-friendly ComfyUI workflow for an SD 1.5 checkpoint."""
    return {
        "1": {
            "class_type": "CheckpointLoaderSimple",
            "inputs": {"ckpt_name": checkpoint},
        },
        "2": {
            "class_type": "CLIPTextEncode",
            "inputs": {"text": prompt, "clip": ["1", 1]},
        },
        "3": {
            "class_type": "CLIPTextEncode",
            "inputs": {
                "text": "low quality, blurry, distorted, watermark, text",
                "clip": ["1", 1],
            },
        },
        "4": {
            "class_type": "EmptyLatentImage",
            "inputs": {
                "width": width,
                "height": height,
                "batch_size": 1,
            },
        },
        "5": {
            "class_type": "KSampler",
            "inputs": {
                "seed": seed if seed is not None else secrets.randbits(32),
                "steps": steps,
                "cfg": 7.0,
                "sampler_name": "euler",
                "scheduler": "normal",
                "denoise": 1.0,
                "model": ["1", 0],
                "positive": ["2", 0],
                "negative": ["3", 0],
                "latent_image": ["4", 0],
            },
        },
        "6": {
            "class_type": "VAEDecode",
            "inputs": {"samples": ["5", 0], "vae": ["1", 2]},
        },
        "7": {
            "class_type": "SaveImage",
            "inputs": {"filename_prefix": "nexus", "images": ["6", 0]},
        },
    }


class ImageGenerationService:
    def __init__(self, output_dir: Optional[Path] = None) -> None:
        self.base_url = settings.COMFYUI_BASE_URL.rstrip("/")
        self.output_dir = output_dir or Path(settings.GENERATED_IMAGES_PATH)
        self.output_dir.mkdir(parents=True, exist_ok=True)
        self.history_path = self.output_dir / "history.json"
        self.jobs = self._load_history()
        self._retry_tasks: Dict[str, asyncio.Task[None]] = {}

    def _load_history(self) -> Dict[str, Dict[str, Any]]:
        jobs: Dict[str, Dict[str, Any]] = {}
        try:
            stored_jobs = json.loads(self.history_path.read_text(encoding="utf-8"))
            if not isinstance(stored_jobs, list):
                raise ValueError("Image history index must contain a JSON list.")
            for job in stored_jobs:
                if not isinstance(job, dict):
                    continue
                image_id = job.get("image_id", "")
                resolution = job.get("resolution", "")
                status = job.get("status", "")
                if (
                    not isinstance(image_id, str)
                    or not re.fullmatch(r"[0-9a-f]{32}", image_id)
                    or not isinstance(resolution, str)
                    or resolution not in RESOLUTIONS
                    or status not in {"queued", "generating", "completed", "failed"}
                ):
                    continue
                image_path = self.output_dir / f"{image_id}.png"
                if status == "completed" and not image_path.is_file():
                    continue
                prompt_id = job.get("prompt_id")
                error = job.get("error")
                retry_timed_out_job = (
                    status == "failed"
                    and error in {"ConnectTimeout", "ReadTimeout"}
                    and isinstance(prompt_id, str)
                )
                restored = {
                    "image_id": image_id,
                    "status": (
                        "queued"
                        if status in {"queued", "generating"} or retry_timed_out_job
                        else status
                    ),
                    "prompt": str(job.get("prompt", "")),
                    "resolution": resolution,
                    "conversation_id": job.get("conversation_id") if isinstance(job.get("conversation_id"), str) else None,
                    "image_url": f"/api/images/{image_id}/file" if status == "completed" else None,
                    "download_url": f"/api/images/{image_id}/download" if status == "completed" else None,
                    "error": job.get("error"),
                    "created_at": str(job.get("created_at", "")),
                }
                if isinstance(prompt_id, str):
                    restored["prompt_id"] = prompt_id
                jobs[image_id] = restored
        except FileNotFoundError:
            pass
        except (OSError, json.JSONDecodeError, ValueError):
            log.exception("Could not load generated-image history from %s", self.history_path)

        for image_path in self.output_dir.glob("*.png"):
            image_id = image_path.stem
            if image_id in jobs or not re.fullmatch(r"[0-9a-f]{32}", image_id):
                continue
            try:
                with image_path.open("rb") as image_file:
                    header = image_file.read(24)
                if len(header) < 24 or header[:8] != PNG_SIGNATURE:
                    continue
                width = int.from_bytes(header[16:20], "big")
                height = int.from_bytes(header[20:24], "big")
                resolution = f"{width}x{height}"
                if resolution not in RESOLUTIONS:
                    resolution = "512x512"
                jobs[image_id] = {
                    "image_id": image_id,
                    "status": "completed",
                    "prompt": "Previously generated image (prompt unavailable).",
                    "resolution": resolution,
                    "conversation_id": None,
                    "image_url": f"/api/images/{image_id}/file",
                    "download_url": f"/api/images/{image_id}/download",
                    "error": None,
                    "created_at": datetime.fromtimestamp(
                        image_path.stat().st_mtime, timezone.utc
                    ).isoformat(),
                }
            except OSError:
                log.exception("Could not recover image history entry from %s", image_path)

        return jobs

    def _save_history(self) -> None:
        saved_jobs = sorted(
            (
                job.copy()
                for job in self.jobs.values()
                if job["status"] != "completed"
                or (self.output_dir / f"{job['image_id']}.png").is_file()
            ),
            key=lambda job: job.get("created_at", ""),
            reverse=True,
        )
        temporary_path = self.history_path.with_suffix(".json.tmp")
        try:
            temporary_path.write_text(
                json.dumps(saved_jobs, ensure_ascii=False, indent=2),
                encoding="utf-8",
            )
            os.replace(temporary_path, self.history_path)
        except OSError:
            log.exception("Could not save generated-image history to %s", self.history_path)
            raise

    def get_history(self, conversation_id: Optional[str] = None) -> list[Dict[str, Any]]:
        return [
            job.copy()
            for job in sorted(
                self.jobs.values(),
                key=lambda item: item.get("created_at", ""),
                reverse=True,
            )
            if (
                conversation_id is None
                or job.get("conversation_id") == conversation_id
            )
            and (
                job["status"] != "completed"
                or self.get_image_path(job["image_id"])
            )
        ]

    async def is_online(self) -> bool:
        try:
            async with httpx.AsyncClient(timeout=2.0) as client:
                response = await client.get(f"{self.base_url}/system_stats")
                return response.is_success
        except httpx.HTTPError:
            return False

    async def get_status(self) -> Dict[str, Any]:
        online = await self.is_online()
        active_jobs = sum(
            job["status"] in ("queued", "generating")
            for job in self.jobs.values()
        )
        status = "offline" if not online else ("generating" if active_jobs else "online")
        checkpoint_ready: Optional[bool] = None
        checkpoint_error: Optional[str] = None
        if online:
            checkpoint_ready, checkpoint_error = await self.check_checkpoint()
        return {
            "status": status,
            "active_jobs": active_jobs,
            "checkpoint_ready": checkpoint_ready,
            "checkpoint_error": checkpoint_error,
            "checkpoint_download_url": CHECKPOINT_DOWNLOAD_URL,
            "checkpoint_directory": CHECKPOINT_DIRECTORY,
        }

    async def check_checkpoint(self) -> Tuple[Optional[bool], Optional[str]]:
        try:
            async with httpx.AsyncClient(timeout=3.0) as client:
                response = await client.get(
                    f"{self.base_url}/object_info/CheckpointLoaderSimple"
                )
                response.raise_for_status()
                object_info = response.json()
        except httpx.HTTPError as exc:
            message = f"Could not verify the required SD 1.5 checkpoint with ComfyUI: {exc}"
            log.warning(message)
            return None, message

        if not checkpoint_is_available(object_info):
            return False, CHECKPOINT_MISSING_MESSAGE
        return True, None

    def create_job(
        self,
        prompt: str,
        resolution: str,
        conversation_id: Optional[str] = None,
    ) -> Dict[str, Any]:
        image_id = uuid.uuid4().hex
        job = {
            "image_id": image_id,
            "status": "queued",
            "prompt": prompt,
            "resolution": resolution,
            "conversation_id": conversation_id,
            "image_url": None,
            "download_url": None,
            "error": None,
            "created_at": datetime.now(timezone.utc).isoformat(),
        }
        self.jobs[image_id] = job
        try:
            self._save_history()
        except OSError:
            self.jobs.pop(image_id, None)
            raise
        return job.copy()

    def get_job(self, image_id: str) -> Optional[Dict[str, Any]]:
        job = self.jobs.get(image_id)
        return job.copy() if job else None

    def get_image_path(self, image_id: str) -> Optional[Path]:
        job = self.jobs.get(image_id)
        image_path = self.output_dir / f"{image_id}.png"
        if job and job["status"] == "completed" and image_path.is_file():
            return image_path
        return None

    async def generate(self, image_id: str) -> None:
        job = self.jobs.get(image_id)
        if not job or job["status"] in {"completed", "generating"}:
            return
        job["status"] = "generating"
        try:
            self._save_history()
            width, height, steps = RESOLUTIONS[job["resolution"]]
            workflow = build_sd15_workflow(
                prompt=job["prompt"],
                width=width,
                height=height,
                checkpoint=SD15_CHECKPOINT,
                steps=steps,
            )
            client_id = uuid.uuid4().hex
            timeout = httpx.Timeout(30.0, connect=5.0)
            async with httpx.AsyncClient(timeout=timeout) as client:
                prompt_id = job.get("prompt_id")
                if not prompt_id:
                    prompt_response = await client.post(
                        f"{self.base_url}/prompt",
                        json={"prompt": workflow, "client_id": client_id},
                    )
                    prompt_response.raise_for_status()
                    prompt_id = prompt_response.json().get("prompt_id")
                    if not prompt_id:
                        raise RuntimeError("ComfyUI did not return a prompt ID.")
                    job["prompt_id"] = prompt_id
                    self._save_history()
                    if image_id not in self.jobs:
                        cancellation_response = await client.post(
                            f"{self.base_url}/queue",
                            json={"delete": [prompt_id]},
                        )
                        cancellation_response.raise_for_status()
                        return

                deadline = time.monotonic() + settings.COMFYUI_GENERATION_TIMEOUT_SECONDS
                history_entry: Optional[Dict[str, Any]] = None
                while time.monotonic() < deadline:
                    if image_id not in self.jobs:
                        return
                    history_response = await client.get(
                        f"{self.base_url}/history/{prompt_id}"
                    )
                    history_response.raise_for_status()
                    history_entry = history_response.json().get(prompt_id)
                    if history_entry:
                        image = self._find_output_image(history_entry)
                        if image:
                            break
                        status = history_entry.get("status", {})
                        if status.get("completed"):
                            raise RuntimeError("ComfyUI finished without returning an image.")
                    await asyncio.sleep(POLL_INTERVAL_SECONDS)
                else:
                    raise TimeoutError("Image generation exceeded the configured time limit.")

                image_bytes = await self._download_output(client, image)
                image_path = self.output_dir / f"{image_id}.png"
                await asyncio.to_thread(image_path.write_bytes, image_bytes)
                if image_id not in self.jobs:
                    await asyncio.to_thread(image_path.unlink, missing_ok=True)
                    return
                job.update(
                    status="completed",
                    image_url=f"/api/images/{image_id}/file",
                    download_url=f"/api/images/{image_id}/download",
                )
                self._save_history()
        except httpx.TimeoutException as exc:
            if image_id in self.jobs:
                job.update(status="queued", error=exc.__class__.__name__)
                self._save_history()
                self._schedule_retry(image_id)
                log.warning("Image generation for job %s timed out; retrying.", image_id)
        except httpx.HTTPError as exc:
            if image_id in self.jobs and not await self.is_online():
                job.update(status="queued", error=str(exc) or exc.__class__.__name__)
                self._save_history()
                self._schedule_retry(image_id)
                log.warning("Image generation for job %s paused while ComfyUI is offline.", image_id)
            else:
                self._mark_failed(image_id, exc)
                log.warning("Image generation failed for job %s: %s", image_id, exc)
        except (TimeoutError, RuntimeError, ValueError, OSError) as exc:
            self._mark_failed(image_id, exc)
            log.warning("Image generation failed for job %s: %s", image_id, exc)
        except Exception as exc:
            self._mark_failed(image_id, exc)
            log.exception("Unexpected image generation failure for job %s", image_id)

    async def resume_pending_jobs(self) -> None:
        pending_ids = {
            image_id
            for image_id, job in self.jobs.items()
            if job["status"] in {"queued", "generating"}
        }
        while True:
            pending_ids = {
                image_id
                for image_id in pending_ids
                if image_id in self.jobs
                and self.jobs[image_id]["status"] in {"queued", "generating"}
            }
            if not pending_ids:
                return

            if not await self.is_online():
                await asyncio.sleep(5)
                continue
            checkpoint_ready, _ = await self.check_checkpoint()
            if checkpoint_ready is not True:
                await asyncio.sleep(5)
                continue

            for image_id in list(pending_ids):
                if image_id in self.jobs:
                    await self.generate(image_id)
            await asyncio.sleep(2)

    def _schedule_retry(self, image_id: str) -> None:
        task = self._retry_tasks.get(image_id)
        if task and not task.done():
            return
        self._retry_tasks[image_id] = asyncio.create_task(
            self._retry_pending_job(image_id)
        )

    async def _retry_pending_job(self, image_id: str) -> None:
        current_task = asyncio.current_task()
        try:
            while True:
                job = self.jobs.get(image_id)
                if not job or job["status"] != "queued":
                    return
                if await self.is_online():
                    checkpoint_ready, _ = await self.check_checkpoint()
                    if checkpoint_ready is True:
                        await self.generate(image_id)
                        job = self.jobs.get(image_id)
                        if not job or job["status"] != "queued":
                            return
                await asyncio.sleep(5)
        finally:
            if self._retry_tasks.get(image_id) is current_task:
                self._retry_tasks.pop(image_id, None)

    async def delete_conversation_images(self, conversation_id: str) -> None:
        jobs = [
            job for job in self.jobs.values()
            if job.get("conversation_id") == conversation_id
        ]
        if not jobs:
            return

        for job in jobs:
            self.jobs.pop(job["image_id"], None)
        self._save_history()

        prompt_ids = [job.get("prompt_id") for job in jobs if job.get("prompt_id")]
        if prompt_ids:
            try:
                async with httpx.AsyncClient(timeout=3.0) as client:
                    response = await client.post(
                        f"{self.base_url}/queue",
                        json={"delete": prompt_ids},
                    )
                    response.raise_for_status()
            except httpx.HTTPError as exc:
                log.warning("Could not remove deleted conversation jobs from ComfyUI queue: %s", exc)

        for job in jobs:
            image_path = self.output_dir / f"{job['image_id']}.png"
            try:
                await asyncio.to_thread(image_path.unlink, missing_ok=True)
            except OSError:
                log.exception("Could not delete generated image %s", image_path)
                raise

    @staticmethod
    def _find_output_image(history_entry: Dict[str, Any]) -> Optional[Dict[str, str]]:
        outputs = history_entry.get("outputs", {})
        for node_output in outputs.values():
            images = node_output.get("images", [])
            if images:
                image = images[0]
                filename = image.get("filename")
                if filename:
                    return {
                        "filename": filename,
                        "subfolder": image.get("subfolder", ""),
                        "type": image.get("type", "output"),
                    }
        return None

    async def _download_output(
        self,
        client: httpx.AsyncClient,
        image: Dict[str, str],
    ) -> bytes:
        response = await client.get(
            f"{self.base_url}/view",
            params={
                "filename": image["filename"],
                "subfolder": image["subfolder"],
                "type": image["type"],
            },
        )
        response.raise_for_status()
        if not response.content.startswith(PNG_SIGNATURE):
            raise ValueError("ComfyUI returned an invalid PNG image.")
        return response.content

    def _mark_failed(self, image_id: str, error: Exception) -> None:
        job = self.jobs.get(image_id)
        if job:
            job.update(status="failed", error=str(error) or error.__class__.__name__)
            self._save_history()


image_generation_service = ImageGenerationService()
