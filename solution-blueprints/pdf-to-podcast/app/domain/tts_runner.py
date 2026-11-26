# Copyright © Advanced Micro Devices, Inc., or its affiliates.
#
# SPDX-License-Identifier: MIT

"""TTS synthesis adapter without Redis/MinIO dependencies."""


import asyncio
import io
import logging
from concurrent.futures import ThreadPoolExecutor
from typing import Iterable

import numpy as np
import soundfile as sf
from core.models import Conversation, DialogueEntry, ServiceType, TaskStatus
from core.task_store import TaskStore
from openai import OpenAI
from settings import settings

logger = logging.getLogger(__name__)


class TtsRunner:
    """Generate audio for a conversation."""

    def __init__(self, task_store: TaskStore) -> None:
        """Create TTS runner.

        Args:
            task_store (TaskStore): Task state store.
        """
        self._task_store = task_store
        self._executor = ThreadPoolExecutor(max_workers=settings.tts_concurrent_limit)
        self._client = OpenAI(api_key=settings.tts_api_key, base_url=settings.tts_base_url, timeout=240.0)

    async def synthesize(self, *, task_id: str, conversation: Conversation, voice_mapping: dict[str, str]) -> bytes:
        """Convert conversation dialogue to audio bytes.

        Args:
            task_id (str): Task identifier.
            conversation (Conversation): Conversation to synthesize.
            voice_mapping (dict[str, str]): Mapping of speakers to voice ids.

        Returns:
            bytes: MP3 audio payload.
        """
        logger.info("Task %s: Starting TTS synthesis for %d dialogue entries", task_id, len(conversation.dialogue))
        await self._task_store.update_status(task_id, ServiceType.TTS, TaskStatus.PROCESSING, "Starting TTS")
        mapping = self._resolve_mapping(voice_mapping)
        batches = self._chunk(conversation.dialogue, settings.tts_concurrent_limit)
        logger.info("Task %s: Split into %d batch(es) for TTS processing", task_id, len(batches))

        wav_segments: list[bytes] = []
        total_batches = len(batches)
        for idx, batch in enumerate(batches, start=1):
            await self._task_store.update_status(
                task_id,
                ServiceType.TTS,
                TaskStatus.PROCESSING,
                f"Processing batch {idx} of {total_batches}",
                progress=idx / total_batches,
            )
            wav_segments.extend(await self._process_batch(batch, mapping))

        loop = asyncio.get_running_loop()
        audio_bytes = await loop.run_in_executor(self._executor, self._encode_mp3, wav_segments)

        await self._task_store.update_status(
            task_id, ServiceType.TTS, TaskStatus.COMPLETED, "TTS completed", progress=1.0
        )
        await self._task_store.set_audio(task_id, audio_bytes)
        return audio_bytes

    def _resolve_mapping(self, requested: dict[str, str]) -> dict[str, str]:
        if requested:
            return requested
        return settings.default_voice_mapping

    async def _process_batch(self, batch: Iterable[DialogueEntry], mapping: dict[str, str]) -> list[bytes]:
        """Process one batch of dialogue lines concurrently.

        Args:
            batch (Iterable[DialogueEntry]): Dialogue lines.
            mapping (dict[str, str]): Speaker to voice mapping.

        Returns:
            list[bytes]: WAV audio per dialogue line, in dialogue order.

        Raises:
            asyncio.CancelledError: Propagated when the pipeline task is cancelled.
                Pending executor futures are cancelled before re-raising so that
                worker threads are released as soon as the HTTP call returns.
        """
        loop = asyncio.get_running_loop()
        futures = []
        for line in batch:
            voice = line.voice_id or mapping.get(line.speaker, settings.tts_voice_1_default)
            futures.append(loop.run_in_executor(self._executor, self._synthesize_text, line.text, voice))
        gathered = asyncio.gather(*futures)
        try:
            return list(await gathered)
        except asyncio.CancelledError:
            gathered.cancel()
            raise

    def _synthesize_text(self, text: str, voice: str) -> bytes:
        try:
            response = self._client.audio.speech.create(
                model=settings.tts_model,
                voice=voice,
                input=text,
                response_format="wav",
                speed=settings.tts_speed,
            )
            return response.content
        except Exception as exc:
            logger.error("TTS synthesis error: %s", exc)
            raise

    @staticmethod
    def _encode_mp3(wav_segments: list[bytes]) -> bytes:
        """Join per-line WAV clips and encode them as a single MP3.

        Concatenating per-line MP3 files instead leaves one Xing/LAME header per
        clip, so players report the first clip's duration and seek inaccurately.

        Args:
            wav_segments (list[bytes]): WAV clips in playback order.

        Returns:
            bytes: MP3 audio.
        """
        clips = []
        sample_rate = None
        for segment in wav_segments:
            data, rate = sf.read(io.BytesIO(segment), dtype="int16")
            if sample_rate is None:
                sample_rate = rate
            elif rate != sample_rate:
                raise ValueError(f"TTS returned mixed sample rates: {sample_rate} Hz and {rate} Hz")
            clips.append(data)
        if not clips:
            raise ValueError("No TTS audio to encode")

        buffer = io.BytesIO()
        sf.write(buffer, np.concatenate(clips), sample_rate, format="MP3")
        return buffer.getvalue()

    @staticmethod
    def _chunk(items: list[DialogueEntry], size: int) -> list[list[DialogueEntry]]:
        return [items[i : i + size] for i in range(0, len(items), size)]
