# Copyright © Advanced Micro Devices, Inc., or its affiliates.
#
# SPDX-License-Identifier: MIT

"""GAIA-backed base agent runtime for incident workflows."""

from __future__ import annotations

import asyncio
import json
import logging
import os
import re
import time
from dataclasses import dataclass
from datetime import datetime, timezone
from typing import Any, Callable, Optional

from smart_city.llm.agents.tools import execute_tool

# Without GAIA the API still serves everything else; report generation then fails with a
# clear error from GaiaBaseAgent.
try:
    from gaia.agents.base.agent import Agent
    from gaia.agents.base.tools import _TOOL_REGISTRY, tool
    from gaia.llm.providers import openai_provider
except ImportError as exc:  # pragma: no cover
    Agent = object  # type: ignore[assignment,misc]
    _TOOL_REGISTRY = {}
    openai_provider = None  # type: ignore[assignment]
    _GAIA_IMPORT_ERROR: Optional[ImportError] = exc

    def tool(func):  # type: ignore[no-redef]
        """Return the function unchanged, so the agent modules import without GAIA."""
        return func

else:
    _GAIA_IMPORT_ERROR = None

logger = logging.getLogger(__name__)

_THINK_BLOCK_RE = re.compile(r"<think>.*?(?:</think>|\Z)", re.DOTALL | re.IGNORECASE)

# GAIA records a failed LLM call under one of these types and then answers with an apology.
_LLM_FAILURE_TYPES = frozenset({"llm_error", "llm_connection_error", "llm_streaming_error"})

# GAIA's error-history entry for an empty completion, and the start of the answer it gives up
# with after repeated malformed tool calls.
_EMPTY_RESPONSE_ENTRY = "Empty LLM response"
_TOOL_CALL_GIVE_UP_PREFIX = "I had trouble formatting my tool call"

_NO_CHOICES_ATTEMPTS = 3
_TOOL_TIMEOUT_S = 120.0


class ToolCallingUnsupportedError(RuntimeError):
    """The endpoint rejected tool_choice, so the agents cannot call tools at all."""

    def __init__(self, detail: str) -> None:
        """Name the serving flags that fix this, since the cause is not in this codebase."""
        super().__init__(
            f"The LLM endpoint rejected tool calling: {detail}. Serve the model with "
            "--enable-auto-tool-choice and --tool-call-parser (hermes for Qwen)."
        )


class AgentRunError(RuntimeError):
    """An agent's LLM calls failed, so its output must not be used in a report."""


def _is_tool_choice_rejection(text: str) -> bool:
    """True when the endpoint refused tool_choice rather than failing for another reason."""
    lowered = text.lower()
    return "tool choice" in lowered or "enable-auto-tool-choice" in lowered or "tool-call-parser" in lowered


def _strip_reasoning(text: Optional[str]) -> str:
    """Drop <think> blocks, including one left open when the model ran out of tokens."""
    return _THINK_BLOCK_RE.sub("", text or "").strip()


def _llm_failure(result: dict[str, Any]) -> Optional[str]:
    """Return why the GAIA run failed at the LLM, or None when its answer can be used."""
    for entry in result.get("error_history") or []:
        if isinstance(entry, dict) and entry.get("type") in _LLM_FAILURE_TYPES:
            return str(entry.get("error") or "unknown LLM error")
        if entry == _EMPTY_RESPONSE_ENTRY:
            return "the LLM returned an empty response"
    if str(result.get("result") or "").startswith(_TOOL_CALL_GIVE_UP_PREFIX):
        return "the model could not produce a valid tool call"
    return None


def _chat_with_tool_calls(self, messages, model=None, stream=False, **kwargs):
    """Chat completion that hands native tool calls to GAIA in its envelope.

    GAIA's stock OpenAIProvider returns only ``message.content`` and drops ``tool_calls``.
    Reasoning text never becomes the answer: ``<think>`` blocks are removed and
    ``reasoning_content`` is ignored, so a completion that holds only reasoning reads as
    empty. A completion without choices is retried before failing.
    """
    for attempt in range(1, _NO_CHOICES_ATTEMPTS + 1):
        response = self._client.chat.completions.create(
            model=model or self._model,
            messages=messages,
            stream=stream,
            **kwargs,
        )
        if stream:
            return self._handle_stream(response)
        if response and response.choices:
            choice = response.choices[0]
            message = choice.message
            content = _strip_reasoning(message.content)
            tool_calls = getattr(message, "tool_calls", None)
            if tool_calls:
                return json.dumps(
                    {
                        "__tool_calls__": [
                            (call.model_dump() if hasattr(call, "model_dump") else call) for call in tool_calls
                        ],
                        "finish_reason": getattr(choice, "finish_reason", ""),
                        "content": content,
                    }
                )
            return content
        logger.warning("LLM response had no choices (attempt %d of %d).", attempt, _NO_CHOICES_ATTEMPTS)
        if attempt < _NO_CHOICES_ATTEMPTS:
            time.sleep(2 * attempt)
    raise ValueError(f"LLM returned no choices after {_NO_CHOICES_ATTEMPTS} attempts.")


if openai_provider is not None:
    openai_provider.OpenAIProvider.chat = _chat_with_tool_calls


@dataclass
class TraceStep:
    """Single agent trace step for UI visibility."""

    agent: str
    tool: Optional[str]
    summary: str
    timestamp: datetime
    raw_result: Optional[str] = None  # full tool output (not truncated)


class GaiaBaseAgent(Agent):
    """GAIA Agent wrapper with an async bridge for the FastAPI service."""

    def __init__(
        self,
        *,
        vllm_url: str,
        model: str,
        api_key: str,
        agent_name: str,
        system_prompt: str,
        max_steps: int,
    ) -> None:
        """Initialise GAIA against an OpenAI-compatible endpoint, with this agent's own tool set."""
        if _GAIA_IMPORT_ERROR is not None:
            raise RuntimeError("amd-gaia is required for GAIA-backed agents.") from _GAIA_IMPORT_ERROR

        cleaned_url = vllm_url.strip().rstrip("/")
        base_url = cleaned_url[:-3] if cleaned_url.endswith("/v1") else cleaned_url

        self._agent_name = agent_name
        self._system_prompt_text = system_prompt
        self._loop: Optional[asyncio.AbstractEventLoop] = None
        self._db_pool: Optional[Any] = None
        self._vector_store: Optional[Any] = None
        self._embedder: Optional[Any] = None
        self._hours: Optional[int] = None
        self._from_date: Optional[str] = None
        self._to_date: Optional[str] = None
        self._step_callback: Optional[Callable[[TraceStep], None]] = None
        self._tool_steps: list[TraceStep] = []
        self._run_started = datetime.now(timezone.utc)

        # GAIA's OpenAI provider reads its endpoint and key from the environment.
        os.environ["OPENAI_BASE_URL"] = f"{base_url}/v1"
        os.environ["OPENAI_API_KEY"] = api_key or "sk-local"

        # GAIA registers tools in one process-wide dict. Clearing it first and snapshotting it
        # after GAIA registers this agent's tools gives the agent a private copy that later
        # agents cannot clear or overwrite.
        _TOOL_REGISTRY.clear()
        super().__init__(
            use_chatgpt=True,
            model_id=model,
            max_steps=max_steps,
            skip_lemonade=True,
            silent_mode=True,
        )
        self._snapshot_tools()
        logger.debug("%s: GAIA agent initialised.", agent_name)

    def _get_system_prompt(self) -> str:
        """Return the agent-specific prompt for GAIA."""
        return self._system_prompt_text

    async def run(
        self,
        user_message: str,
        *,
        db_pool: Optional[Any] = None,
        vector_store: Optional[Any] = None,
        embedder: Optional[Any] = None,
        hours: Optional[int] = None,
        from_date: Optional[str] = None,
        to_date: Optional[str] = None,
        step_callback: Optional[Callable[[TraceStep], None]] = None,
    ) -> tuple[str, list[TraceStep]]:
        """Run the synchronous GAIA loop in a worker thread and return its answer and trace.

        Args:
            hours: The report's lookback, used when there is no date range.
            from_date: First day of the report's date range (ISO date, UTC).
            to_date: Last day of the report's date range, inclusive.
            step_callback: Called from the worker thread right after each tool completes, so
                it must be thread-safe and must not use asyncio primitives.

        Raises:
            ToolCallingUnsupportedError: The endpoint refused tool calling.
            AgentRunError: An LLM call failed or GAIA raised, so the answer cannot be used.
        """
        self._loop = asyncio.get_running_loop()
        self._db_pool = db_pool
        self._vector_store = vector_store
        self._embedder = embedder
        self._hours = hours
        self._from_date = from_date
        self._to_date = to_date
        self._step_callback = step_callback
        self._tool_steps = []
        self._run_started = datetime.now(timezone.utc)

        try:
            result = await asyncio.to_thread(self.process_query, user_message)
        except Exception as exc:
            # GAIA can raise any type from its own loop; either way this agent produced nothing usable.
            raise AgentRunError(f"{self._agent_name} failed: {exc}") from exc

        if not isinstance(result, dict):
            raise AgentRunError(f"{self._agent_name} returned no result.")
        failure = _llm_failure(result)
        if failure is not None:
            if _is_tool_choice_rejection(failure):
                raise ToolCallingUnsupportedError(failure)
            raise AgentRunError(f"{self._agent_name} could not complete its LLM calls: {failure}")
        return str(result.get("result") or "").strip(), self._extract_trace(result)

    def _execute_tool_sync(self, tool_name: str, args: dict[str, Any]) -> str:
        """Run an async tool handler from the GAIA worker thread.

        The report's window (its date range, or else its lookback in hours) replaces the one
        the model asked for, so every query covers the period the report describes.
        """
        if self._loop is None:
            return json.dumps({"error": "Runtime loop unavailable"})

        enriched = dict(args)
        if self._from_date and self._to_date:
            enriched["from_ts"] = self._from_date
            enriched["to_ts"] = self._to_date
        elif self._hours is not None:
            enriched["hours"] = self._hours

        future = asyncio.run_coroutine_threadsafe(
            execute_tool(
                tool_name=tool_name,
                args=enriched,
                db_pool=self._db_pool,
                vector_store=self._vector_store,
                embedder=self._embedder,
            ),
            self._loop,
        )
        result = future.result(timeout=_TOOL_TIMEOUT_S)

        step = TraceStep(
            agent=self._agent_name,
            tool=tool_name,
            summary=self._summarize_result(result),
            timestamp=datetime.now(timezone.utc),
            raw_result=result,
        )
        self._tool_steps.append(step)
        if self._step_callback is not None:
            try:
                self._step_callback(step)
            except (AttributeError, KeyError, RuntimeError, TypeError, ValueError) as exc:
                # A failed live trace update must not fail the tool call the model is waiting on.
                logger.debug("%s: live trace update failed: %s", self._agent_name, exc, exc_info=True)
        return result

    def _extract_trace(self, result: dict[str, Any]) -> list[TraceStep]:
        """Translate GAIA's conversation into UI trace steps.

        A tool step reuses the step recorded when the tool ran, so it keeps its real time and
        result. An assistant thought takes the time of the step before it.
        """
        recorded = self._tool_steps
        cursor = 0
        last_time = self._run_started
        trace: list[TraceStep] = []
        for entry in result.get("conversation", []):
            role = entry.get("role", "")
            if role == "tool":
                raw_content = entry.get("content", "")
                full_result = raw_content if isinstance(raw_content, str) else json.dumps(raw_content)
                if cursor < len(recorded) and recorded[cursor].raw_result == full_result:
                    step = recorded[cursor]
                    cursor += 1
                else:
                    # GAIA answered the call itself (unknown tool, missing argument) without running it.
                    step = TraceStep(
                        agent=self._agent_name,
                        tool=str(entry.get("name") or ""),
                        summary=self._summarize_result(full_result),
                        timestamp=last_time,
                        raw_result=full_result,
                    )
                trace.append(step)
                last_time = step.timestamp
            elif role == "assistant":
                raw_content = entry.get("content", "")
                if not raw_content:
                    continue
                thought = self._extract_thought(
                    raw_content if isinstance(raw_content, str) else json.dumps(raw_content)
                )
                if thought:
                    trace.append(TraceStep(agent=self._agent_name, tool=None, summary=thought, timestamp=last_time))
        if not trace:
            final_text = str(result.get("result") or "").strip()
            trace.append(
                TraceStep(
                    agent=self._agent_name,
                    tool=None,
                    summary=(
                        self._summarize_result(final_text)
                        if final_text
                        else f"{self._agent_name} completed (no tool calls)."
                    ),
                    timestamp=datetime.now(timezone.utc),
                )
            )
        return trace

    @staticmethod
    def _extract_thought(raw: str) -> str:
        """Return the thought of a GAIA assistant message for the trace.

        Returns the ``thought`` field of a JSON message, "" for a JSON message without one,
        and plain text collapsed to one line and cut to 300 characters.
        """
        try:
            obj = json.loads(raw)
            if isinstance(obj, dict):
                return str(obj.get("thought") or "").strip()
        except (json.JSONDecodeError, ValueError):
            pass
        one_line = " ".join(raw.split())
        return one_line[:300] if len(one_line) > 300 else one_line

    @staticmethod
    def _summarize_result(result: str) -> str:
        """Create a short single-line summary for trace output."""
        one_line = " ".join(result.split())
        if len(one_line) <= 180:
            return one_line
        return f"{one_line[:177]}..."
