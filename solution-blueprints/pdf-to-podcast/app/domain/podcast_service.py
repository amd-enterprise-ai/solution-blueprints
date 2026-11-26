# Copyright © Advanced Micro Devices, Inc., or its affiliates.
#
# SPDX-License-Identifier: MIT

"""Orchestrates PDF -> scenario -> TTS pipeline."""

import asyncio
import json
import logging
import uuid
from dataclasses import dataclass
from typing import Sequence

from core.models import (
    Conversation,
    ConversionStatus,
    DialogueEntry,
    GeneratePodcastRequest,
    PdfMetadata,
    ServiceType,
    TaskStatus,
)
from core.task_store import TaskStore
from domain.scenario_runner import ScenarioRunner
from domain.tts_runner import TtsRunner
from fastapi import HTTPException, UploadFile
from infrastructure.pdf_converter import PdfConverter
from infrastructure.storage import LocalStorage
from settings import settings

logger = logging.getLogger(__name__)


@dataclass(frozen=True)
class _UploadedPdf:
    filename: str
    content_type: str
    content: bytes


class PodcastService:
    """High-level facade to run podcast generation."""

    PREVIEW_CHAR_LIMIT = 3000

    def __init__(
        self,
        *,
        task_store: TaskStore,
        storage: LocalStorage,
        pdf_converter: PdfConverter,
        scenario_runner: ScenarioRunner,
        tts_runner: TtsRunner,
    ) -> None:
        self._task_store = task_store
        self._storage = storage
        self._pdf_converter = pdf_converter
        self._scenario_runner = scenario_runner
        self._tts_runner = tts_runner
        self._running: dict[str, asyncio.Task] = {}

    async def start_task(
        self,
        *,
        request: GeneratePodcastRequest,
        files: Sequence[UploadFile],
    ) -> str:
        """Create task, persist inputs, and start the pipeline in the background.

        Args:
            request (GeneratePodcastRequest): Podcast parameters.
            files (Sequence[UploadFile]): Uploaded PDF files (first is target, rest are context).

        Returns:
            str: Task identifier.
        """
        task_id = request.task_id or str(uuid.uuid4())
        # Uploads are closed once the request finishes, but the pipeline outlives it.
        uploads = [
            _UploadedPdf(
                filename=upload.filename or "document.pdf",
                content_type=upload.content_type or "application/pdf",
                content=await upload.read(),
            )
            for upload in files
        ]
        await self._task_store.create_task(task_id)
        task = asyncio.create_task(self._run_pipeline(task_id, request, uploads))
        self._running[task_id] = task

        def remove_completed(completed: asyncio.Task) -> None:
            if self._running.get(task_id) is completed:
                self._running.pop(task_id, None)

        task.add_done_callback(remove_completed)
        return task_id

    async def cancel_task(self, task_id: str) -> bool:
        """Cancel a running pipeline.

        Args:
            task_id (str): Task identifier.

        Returns:
            bool: True if a running pipeline was cancelled, False if it had already finished.
        """
        await self.get_status(task_id)
        task = self._running.get(task_id)
        if task is None or task.done():
            return False
        task.cancel()
        return True

    async def _run_pipeline(self, task_id: str, request: GeneratePodcastRequest, files: Sequence[_UploadedPdf]) -> None:
        """Run the end-to-end pipeline for a task.

        Args:
            task_id (str): Task identifier.
            request (GeneratePodcastRequest): Request payload.
            files (Sequence[_UploadedPdf]): Uploaded PDF files (first is target, rest are context).

        Returns:
            None
        """
        logger.info("Starting pipeline for task %s with %d file(s)", task_id, len(files))
        current_service: ServiceType | None = None
        try:
            has_target_markdown = bool(request.target_markdown)
            has_context_markdown = bool(request.context_markdown)

            if not files and not has_target_markdown:
                raise HTTPException(status_code=400, detail="At least one file (target) or target_markdown is required")

            current_service = ServiceType.PDF

            # ── Build PDF metadata ────────────────────────────────────────────────
            pdf_metadata: list[PdfMetadata] = []

            if has_target_markdown:
                logger.info("Task %s: Using inline target markdown, skipping PDF conversion for target", task_id)
                pdf_metadata.append(
                    PdfMetadata(
                        filename="inline-target.md",
                        markdown=request.target_markdown,  # type: ignore[arg-type]
                        status=ConversionStatus.SUCCESS,
                        type="target",
                    )
                )
                await self._task_store.update_status(
                    task_id, ServiceType.PDF, TaskStatus.PROCESSING, "Using inline target text"
                )

            if has_context_markdown:
                logger.info("Task %s: Using inline context markdown, skipping PDF conversion for context", task_id)
                pdf_metadata.append(
                    PdfMetadata(
                        filename="inline-context.md",
                        markdown=request.context_markdown,  # type: ignore[arg-type]
                        status=ConversionStatus.SUCCESS,
                        type="context",
                    )
                )

            files_for_conversion = list(files)

            if files_for_conversion:
                if has_target_markdown:
                    types = ["context"] * len(files_for_conversion)
                else:
                    types = ["target"] + ["context"] * (len(files_for_conversion) - 1)
                logger.info("Task %s: File types assigned: %s", task_id, types)

                logger.info("Task %s: Starting PDF conversion phase for %d file(s)", task_id, len(files_for_conversion))
                await self._task_store.update_status(
                    task_id, ServiceType.PDF, TaskStatus.PROCESSING, "Saving PDF files"
                )
                for upload in files_for_conversion:
                    self._storage.store_file(
                        user_id=request.user_id,
                        task_id=task_id,
                        content=upload.content,
                        filename=upload.filename,
                        content_type=upload.content_type,
                        metadata=request.model_dump(),
                    )

                filenames = [upload.filename for upload in files_for_conversion]
                converted = await self._pdf_converter.convert(
                    task_id=task_id,
                    user_id=request.user_id,
                    filenames=filenames,
                    types=types,
                )
                pdf_metadata.extend(converted)
                logger.info("Task %s: PDF conversion completed, %d file(s) converted", task_id, len(converted))
            else:
                # No files to convert — mark PDF stage complete
                await self._task_store.update_status(
                    task_id, ServiceType.PDF, TaskStatus.COMPLETED, "No PDF files to convert", progress=1.0
                )

            if not has_target_markdown:
                target_metadata = next((m for m in pdf_metadata if m.type == "target"), None)
                if target_metadata and target_metadata.status == ConversionStatus.FAILED:
                    error_msg = (
                        f"Target file conversion failed: {target_metadata.error or 'Unknown error'}. "
                        f"File: {target_metadata.filename}"
                    )
                    logger.error("Task %s: %s", task_id, error_msg)
                    raise Exception("Target file conversion failed")

            voice_mapping = request.voice_mapping or settings.default_voice_mapping

            current_service = ServiceType.AGENT
            logger.info("Task %s: Starting scenario generation phase", task_id)
            conversation: Conversation = await self._scenario_runner.run(
                task_id=task_id,
                user_id=request.user_id,
                pdfs=pdf_metadata,
                monologue=request.monologue,
                guide=request.guide,
                speaker_1_name=request.speaker_1_name,
                speaker_2_name=request.speaker_2_name,
                duration=request.duration,
                voice_mapping=voice_mapping,
            )
            logger.info("Task %s: Scenario generation completed", task_id)
            self._store_conversation(
                user_id=request.user_id,
                task_id=task_id,
                conversation=conversation,
            )
            full_token_count = sum(len(entry.text) for entry in conversation.dialogue)
            conversation_for_tts = conversation

            if not request.full_audio:
                limited_dialogue = self._limit_dialogue(conversation.dialogue, self.PREVIEW_CHAR_LIMIT)
                conversation_for_tts = conversation.model_copy(update={"dialogue": limited_dialogue})

            current_service = ServiceType.TTS

            if request.no_tts:
                logger.info("Task %s: TTS synthesis skipped (no_tts flag enabled)", task_id)
                skip_message = "TTS skipped (no_tts flag enabled). " f"Full podcast tokens: {full_token_count}"
                await self._task_store.update_status(task_id, ServiceType.TTS, TaskStatus.COMPLETED, skip_message)
                logger.info("Task %s: Pipeline completed successfully (TTS skipped)", task_id)

            else:
                logger.info("Task %s: Starting TTS synthesis phase", task_id)
                audio = await self._tts_runner.synthesize(
                    task_id=task_id,
                    conversation=conversation_for_tts,
                    voice_mapping=voice_mapping,
                )
                self._storage.store_audio(
                    user_id=request.user_id,
                    task_id=task_id,
                    audio_content=audio,
                    filename=f"{task_id}.mp3",
                    metadata=request.model_dump(),
                )
                logger.info("Task %s: TTS synthesis completed, audio size: %d bytes", task_id, len(audio))
                # Mark all services as completed
                completed_message = f"Podcast generation completed. Full podcast tokens: {full_token_count}"
                await self._task_store.update_status(task_id, ServiceType.TTS, TaskStatus.COMPLETED, completed_message)
                logger.info("Task %s: Pipeline completed successfully", task_id)

        except asyncio.CancelledError:
            logger.info("Task %s: Pipeline cancelled at service %s", task_id, current_service)
            await self._task_store.update_status(
                task_id, current_service or ServiceType.PDF, TaskStatus.CANCELLED, "Cancelled by user"
            )
            raise

        except Exception as exc:
            error_msg = str(exc)
            logger.error(
                "Pipeline failed for task %s at service %s: %s", task_id, current_service, error_msg, exc_info=True
            )

            # Update status for the failed service (or PDF if service not set yet)
            failed_service = current_service or ServiceType.PDF
            await self._task_store.update_status(task_id, failed_service, TaskStatus.FAILED, error_msg)

            # Don't re-raise - error is already logged and status updated
            # Background tasks should not raise exceptions as they are not handled by FastAPI

    @staticmethod
    def _limit_dialogue(dialogue: Sequence[DialogueEntry], max_chars: int) -> list[DialogueEntry]:
        """Return dialogue truncated to the first max_chars characters."""
        total = 0
        limited: list[DialogueEntry] = []

        for entry in dialogue:
            if total >= max_chars:
                break

            remaining = max_chars - total

            if len(entry.text) <= remaining:
                limited.append(entry)
                total += len(entry.text)
                continue

            if remaining > 0:
                limited.append(entry.model_copy(update={"text": entry.text[:remaining]}))
                total += remaining

            break

        return limited

    def _store_conversation(self, *, user_id: str, task_id: str, conversation: Conversation) -> None:
        dialogue_payload = {"dialogue": [entry.model_dump() for entry in conversation.dialogue]}
        self._storage.store_file(
            user_id=user_id,
            task_id=task_id,
            content=json.dumps(dialogue_payload, ensure_ascii=True).encode(),
            filename=f"{task_id}_conversation.json",
            content_type="application/json",
            metadata={"type": "conversation"},
        )

    async def get_token_count(self, *, task_id: str, user_id: str) -> int:
        """Compute full podcast token count from stored conversation."""
        conversation_file = self._storage.get_file(
            user_id=user_id,
            task_id=task_id,
            filename=f"{task_id}_conversation.json",
        )
        if not conversation_file:
            raise HTTPException(status_code=404, detail="Conversation not found")

        try:
            payload = json.loads(conversation_file.decode())
            dialogue = payload.get("dialogue", [])

        except Exception as exc:
            raise HTTPException(status_code=500, detail="Failed to parse conversation") from exc

        return sum(len(entry.get("text", "")) for entry in dialogue)

    async def get_status(self, task_id: str) -> dict:
        """Return aggregated task status or raise 404.

        Args:
            task_id (str): Task identifier.

        Returns:
            dict: Aggregated status payload.
        """
        try:
            return await self._task_store.get_status(task_id)
        except KeyError:
            raise HTTPException(status_code=404, detail="Task not found")

    async def get_audio(self, *, task_id: str, user_id: str) -> bytes:
        """Fetch generated audio or raise 404.

        Args:
            task_id (str): Task identifier.
            user_id (str): User identifier.

        Returns:
            bytes: Audio payload.
        """
        audio = await self._task_store.get_audio(task_id)
        if audio:
            return audio
        file_audio = self._storage.get_file(user_id=user_id, task_id=task_id, filename=f"{task_id}.mp3")
        if file_audio:
            return file_audio
        raise HTTPException(status_code=404, detail="Audio not found")

    async def get_transcript(self, *, task_id: str, user_id: str) -> bytes:
        """Fetch transcript data or raise 404.

        Args:
            task_id (str): Task identifier.
            user_id (str): User identifier.

        Returns:
            bytes: Transcript JSON payload.
        """
        transcript = await self._task_store.get_transcript(task_id)

        if transcript:
            return transcript

        # Try to get from storage as fallback
        transcript_file = self._storage.get_file(
            user_id=user_id, task_id=task_id, filename=f"{task_id}_prompt_tracker.json"
        )

        if transcript_file:
            return transcript_file

        raise HTTPException(status_code=404, detail="Transcript not found")
