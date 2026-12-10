# Copyright © Advanced Micro Devices, Inc., or its affiliates.
#
# SPDX-License-Identifier: MIT

"""Agent loop: user input -> LLM backend -> MCP tool calls -> display.

Implements the agentic loop where the LLM reasons about the user request,
decides which drug design tools to call, processes results, and continues
until a final text response is ready.  Backend-agnostic: works with both
Anthropic and OpenAI-compatible APIs via the LLMBackend abstraction.

Every interaction is logged at DEBUG level, and optionally written to a
structured JSONL transcript file for post-hoc analysis.
"""

from __future__ import annotations

import asyncio
import contextlib
import json
import logging
import os
import random
import time
from datetime import datetime
from pathlib import Path
from typing import Any, Callable, Protocol, runtime_checkable

from reinvent4_agent.backends import (
    ChatResult,
    LLMBackend,
    ToolResult,
    TransientEndpointError,
)
from reinvent4_agent.mcp_client import MCPClient

logger = logging.getLogger(__name__)

MAX_TOOL_ROUNDS = 20

#: Attempts per LLM call while the endpoint is merely unreachable.  A locally
#: served model that is restarting is back within seconds, and without this
#: the whole turn — tool results and all — is lost with it.
MAX_LLM_ATTEMPTS = 3

#: First wait between attempts, doubled each time, plus a little jitter so
#: several agents do not come back in lockstep.
LLM_RETRY_DELAY = 5.0

#: Ceiling on the waiting, so a genuinely dead endpoint is reported promptly
#: instead of leaving the user watching a spinner.
LLM_RETRY_BUDGET = 30.0

#: A turn ends once the same tool fails this often with the same arguments:
#: the model is looping, and each retry costs a full LLM round.
MAX_IDENTICAL_FAILURES = 3

#: Times per turn the model is asked to send again a tool call it wrote as
#: text that could not be read.
MAX_MALFORMED_TOOL_CALL_RETRIES = 2

#: What the model is told when its tool call could not be read.  A protein
#: sequence copied into the call is where long calls most often break.
MALFORMED_TOOL_CALL_PROMPT = (
    "Your tool call was not valid JSON ({error}). Send it again as a proper tool call, "
    "and do not copy a long protein sequence into it: use the structure_path from prepare_structure."
)

#: The answer when the model keeps writing tool calls that cannot be read.
MALFORMED_TOOL_CALL_ANSWER = (
    "I could not run the tool I wanted to use: the model wrote the tool call as text "
    "that is not valid JSON, also after it was asked to send it again. Send the "
    "request again, or make it simpler, for example fewer molecules in one call."
)

#: Longest tool result the model sees.  Some tools return tens of thousands
#: of characters (every scoring component, a whole results file), which fills
#: the context and slows every later round.  The event handler still gets the
#: full text.
MAX_TOOL_RESULT_CHARS = int(os.environ.get("REINVENT4_AGENT_MAX_TOOL_RESULT_CHARS") or 12000)

#: A tool the host answers itself rather than the MCP server: its definition,
#: in the same shape as an MCP one, and the function that answers a call.
LocalTool = tuple[dict[str, Any], Callable[[dict[str, Any]], str]]


class UnknownToolError(ValueError):
    """The model called a tool this agent does not have."""


#: Tool arguments that only a person may set, by confirming an action in the UI. The model never sees
#: them in a tool schema, and they are dropped from its calls.
#: The server reads the arguments of a call by name, at the top level only, so removing the
#: key here is enough; an envelope around the whole argument object leaves the tool without
#: its required arguments and is refused.
HUMAN_ONLY_TOOL_ARGUMENTS: dict[str, frozenset[str]] = {
    "stop_optimization": frozenset({"force"}),
}


def _without_human_only_arguments(tool: dict[str, Any]) -> dict[str, Any]:
    """The MCP tool definition ``tool`` without its human-only arguments: a new dict, or ``tool`` itself when it has none."""
    human_only = HUMAN_ONLY_TOOL_ARGUMENTS.get(tool["name"])
    schema = tool.get("input_schema")
    if not human_only or not isinstance(schema, dict):
        return tool
    visible = {key: value for key, value in schema.items() if key not in ("properties", "required")}
    if "properties" in schema:
        visible["properties"] = {key: value for key, value in schema["properties"].items() if key not in human_only}
    if "required" in schema:
        visible["required"] = [key for key in schema["required"] if key not in human_only]
    return {**tool, "input_schema": visible}


def _drop_human_only_arguments(tool: str, arguments: dict[str, Any]) -> tuple[dict[str, Any], list[str]]:
    """``arguments`` without the human-only arguments of ``tool``, and the names removed."""
    human_only = HUMAN_ONLY_TOOL_ARGUMENTS.get(tool, frozenset())
    dropped = sorted(key for key in arguments if key in human_only)
    if not dropped:
        return arguments, []
    return {key: value for key, value in arguments.items() if key not in human_only}, dropped


#: An argument the agent adds to every tool it offers the model. The model sets it to mark a
#: call that retries a failed one; the UI reads it, and the tool never receives it.
RETRY_ARGUMENT = "retry"
#: The description repeats on every tool, so it is kept short. Without it the model does not
#: set the flag: one sentence in the system prompt is too far from the call.
_RETRY_SCHEMA = {
    "type": "boolean",
    "description": "True only when this call retries a call of this tool that just failed.",
}


def _with_retry_argument(tool: dict[str, Any]) -> dict[str, Any]:
    """``tool`` with the retry flag added to its schema, as a new dict; unchanged when it has no schema."""
    schema = tool.get("input_schema")
    if not isinstance(schema, dict):
        return tool
    properties = {**(schema.get("properties") or {}), RETRY_ARGUMENT: _RETRY_SCHEMA}
    return {**tool, "input_schema": {**schema, "properties": properties}}


def _drop_retry_argument(arguments: dict[str, Any]) -> dict[str, Any]:
    """``arguments`` without the retry flag; the same dict when the flag is not there."""
    if RETRY_ARGUMENT not in arguments:
        return arguments
    return {key: value for key, value in arguments.items() if key != RETRY_ARGUMENT}


@runtime_checkable
class AgentEventHandler(Protocol):
    """Protocol for receiving agent lifecycle events.

    Implement to customise how the agent displays thinking, tool calls,
    tool results, and errors (e.g. Rich terminal, WebSocket, silent).
    """

    def on_thinking(self, text: str) -> None: ...
    def on_tool_call(self, name: str, arguments: dict[str, Any]) -> None: ...
    def on_tool_result(self, name: str, result: str, is_error: bool) -> None: ...
    def on_error(self, message: str) -> None: ...
    def on_notice(self, message: str) -> None: ...
    def on_monitor_alert(self, alert: dict[str, Any]) -> None: ...
    def on_monitor_response(self, text: str) -> None: ...


class _NullEventHandler:
    """No-op event handler used when no handler is provided."""

    def on_thinking(self, text: str) -> None:
        pass

    def on_tool_call(self, name: str, arguments: dict[str, Any]) -> None:
        pass

    def on_tool_result(self, name: str, result: str, is_error: bool) -> None:
        pass

    def on_error(self, message: str) -> None:
        pass

    def on_notice(self, message: str) -> None:
        pass

    def on_monitor_alert(self, alert: dict[str, Any]) -> None:
        pass

    def on_monitor_response(self, text: str) -> None:
        pass


class Agent:
    """Conversational agent that connects an LLM to drug design tools via MCP.

    Maintains conversation history (inside the backend) across turns and
    handles the tool-use loop: the LLM proposes tool calls, the agent
    executes them against the MCP server, feeds results back, and repeats
    until the LLM produces a final text response.
    """

    def __init__(
        self,
        mcp_client: MCPClient,
        backend: LLMBackend,
        *,
        max_tokens: int = 4096,
        log_dir: str | None = None,
        event_handler: AgentEventHandler | None = None,
        name: str = "agent",
        system_prompt: str | None = None,
        allowed_tools: set[str] | None = None,
    ) -> None:
        self.mcp = mcp_client
        self.backend = backend
        self.max_tokens = max_tokens
        self.name = name
        self._system_prompt = system_prompt
        self._allowed_tools = allowed_tools
        self._transcript_path = _init_transcript(log_dir, name)
        self._turn = 0
        self._events: AgentEventHandler = event_handler or _NullEventHandler()
        self._chat_lock = asyncio.Lock()
        self._monitor_task: asyncio.Task[None] | None = None
        self._monitor_running = False
        self._seen_alerts: set[tuple[str, str]] = set()
        self.total_input_tokens = 0
        self.total_output_tokens = 0
        #: Input tokens of the latest LLM call: how much the next one re-reads.
        self.context_tokens = 0
        #: Tools that belong to whoever hosts this agent -- a conversation's own
        #: notes, say -- which the shared MCP server cannot keep apart.
        self.local_tools: dict[str, LocalTool] = {}
        #: The LLM call in flight.  A cancelled turn cannot stop the thread it
        #: runs in, and the backend appends the reply to the history when it
        #: arrives, so the next turn waits for it to keep the history in order.
        self._inflight: asyncio.Future[ChatResult] | None = None
        self._failures: dict[tuple[str, str], int] = {}
        #: Where the tool calls of this turn that could not be read, and the
        #: requests to send them again, start in the backend history.
        self._refused_from: int | None = None

    @property
    def total_tokens(self) -> int:
        """Cumulative input + output tokens consumed by this agent."""
        return self.total_input_tokens + self.total_output_tokens

    async def _scoped_tools(self) -> list[dict[str, Any]]:
        """Return the MCP tools this agent is permitted to use.

        When ``allowed_tools`` is set (e.g. the read-only Reviewer), the
        shared client's tool list is filtered down to that subset so the
        agent physically cannot call mutating tools.
        """
        mcp_tools = [_without_human_only_arguments(t) for t in await self.mcp.list_tools()]
        tools = mcp_tools + [definition for definition, _ in self.local_tools.values()]
        if self._allowed_tools is not None:
            tools = [t for t in tools if t["name"] in self._allowed_tools]
        return [_with_retry_argument(t) for t in tools]

    async def chat(self, user_message: str) -> str:
        """Process a user message and return the agent's text response.

        This may involve multiple rounds of tool calls before the LLM
        produces its final answer.
        """
        if self._inflight is not None and not self._inflight.done():
            logger.info("Waiting for the reply of the stopped turn before starting the next one")
            with contextlib.suppress(Exception):
                await self._inflight
        # A stopped turn can leave refused tool calls behind, and tool calls
        # without results that must be answered before the next user message.
        self._drop_refused_calls()
        self.backend.repair_dangling_tool_use()

        self._turn += 1
        self._failures.clear()
        logger.info("Turn %d — user: %s", self._turn, user_message[:200])
        self._write_event("user_message", {"content": user_message})

        self.backend.add_user_message(user_message)
        tools = await self._scoped_tools()

        try:
            return await self._run_turn(tools)
        except Exception:
            self._drop_refused_calls()
            raise

    async def _run_turn(self, tools: list[dict[str, Any]]) -> str:
        """The rounds of one turn, up to the model's answer."""
        malformed_retries = 0
        self._refused_from = None
        for round_idx in range(MAX_TOOL_ROUNDS):
            t0 = time.monotonic()
            # Only the first round is forced: forcing makes vLLM read the whole
            # reply as a call list, and a reply that does not parse costs a long
            # generation and then HTTP 400 instead of text to repair.
            result = await self._complete(tools, force_tool_use=round_idx == 0)
            elapsed = time.monotonic() - t0

            self.total_input_tokens += result.input_tokens
            self.total_output_tokens += result.output_tokens
            self.context_tokens = result.input_tokens

            logger.info(
                "Turn %d round %d — LLM responded in %.2fs "
                "(text=%d chars, tool_calls=%d, thinking=%s, "
                "out_tokens=%d of which reasoning=%d)",
                self._turn,
                round_idx,
                elapsed,
                len(result.text or ""),
                len(result.tool_calls),
                "yes" if result.thinking else "no",
                result.output_tokens,
                result.reasoning_tokens,
            )

            if result.thinking:
                logger.debug("Thinking: %s", result.thinking[:500])
                self._write_event(
                    "thinking",
                    {
                        "content": result.thinking,
                        "round": round_idx,
                    },
                )
                self._events.on_thinking(result.thinking)

            if not result.needs_tool_response and result.malformed_tool_call:
                self._write_event("malformed_tool_call", {"content": result.text, "round": round_idx})
                if self._refused_from is None:
                    self._refused_from = self.backend.history_length() - 1
                if malformed_retries < MAX_MALFORMED_TOOL_CALL_RETRIES:
                    malformed_retries += 1
                    logger.warning(
                        "Turn %d round %d — the tool call in the reply is not valid JSON; asking again (%d of %d)",
                        self._turn,
                        round_idx,
                        malformed_retries,
                        MAX_MALFORMED_TOOL_CALL_RETRIES,
                    )
                    # Goes to the model only: the web UI shows the turn's
                    # events, not the backend history.
                    self.backend.add_user_message(
                        MALFORMED_TOOL_CALL_PROMPT.format(error=result.malformed_tool_call_error or "it did not decode")
                    )
                    continue
                logger.warning("Turn %d — the model kept sending tool calls that are not valid JSON", self._turn)
                self._drop_refused_calls()
                self.backend.add_assistant_message(MALFORMED_TOOL_CALL_ANSWER)
                self._write_event(
                    "assistant_message",
                    {
                        "content": MALFORMED_TOOL_CALL_ANSWER,
                        "round": round_idx,
                        "elapsed_s": round(elapsed, 3),
                        "total_input_tokens": self.total_input_tokens,
                        "total_output_tokens": self.total_output_tokens,
                    },
                )
                return MALFORMED_TOOL_CALL_ANSWER

            if self._refused_from is not None:
                self._drop_refused_calls(keep_last=True)

            if not result.needs_tool_response:
                logger.info(
                    "Turn %d — final response: %s",
                    self._turn,
                    (result.text or "")[:200],
                )
                self._write_event(
                    "assistant_message",
                    {
                        "content": result.text,
                        "round": round_idx,
                        "elapsed_s": round(elapsed, 3),
                        "total_input_tokens": self.total_input_tokens,
                        "total_output_tokens": self.total_output_tokens,
                    },
                )
                return result.text or ""

            tool_results: list[ToolResult] = []
            try:
                tool_results = await self._handle_tool_calls(result, round_idx)
            finally:
                # Even if a tool raised/cancelled, every tool_use must get a
                # matching tool_result, otherwise the conversation becomes
                # permanently invalid and the API rejects every later request.
                seen = {r.tool_call_id for r in tool_results}
                for tc in result.tool_calls:
                    if tc.id not in seen:
                        tool_results.append(
                            ToolResult(
                                tool_call_id=tc.id,
                                content="Tool call aborted.",
                                is_error=True,
                            )
                        )
                self.backend.add_tool_results(tool_results)

            looping = [key for key, count in self._failures.items() if count >= MAX_IDENTICAL_FAILURES]
            if looping:
                name = looping[0][0]
                logger.warning(
                    "Turn %d — %s failed %d times with the same arguments", self._turn, name, MAX_IDENTICAL_FAILURES
                )
                self._write_event("repeated_failure", {"tool": name, "count": MAX_IDENTICAL_FAILURES})
                return (
                    f"I stopped because `{name}` failed {MAX_IDENTICAL_FAILURES} times with the same "
                    "arguments. The last error is in the tool results above. Tell me how to adjust "
                    "the request, or check the service it depends on."
                )

        msg = (
            "I've reached the maximum number of tool-call rounds. "
            "Please try breaking your request into smaller steps."
        )
        logger.warning("Turn %d — max tool rounds reached", self._turn)
        self._write_event("max_rounds", {"turn": self._turn})
        return msg

    def _drop_refused_calls(self, *, keep_last: bool = False) -> None:
        """Remove the refused tool calls of this turn and the requests to send them again.

        ``keep_last`` keeps the reply that followed them.  The message before
        them is a user message or a tool result, as before the reply, so the
        roles still alternate.
        """
        if self._refused_from is None:
            return
        end = self.backend.history_length() - 1 if keep_last else None
        self.backend.drop_history(self._refused_from, end)
        self._refused_from = None

    async def _complete(self, tools: list[dict[str, Any]], *, force_tool_use: bool = False) -> ChatResult:
        """One LLM call, retried while the endpoint is only unreachable.

        The call runs off the event loop: a reasoning model can take minutes,
        and the web gateway must keep answering WebSocket pings meanwhile.
        Only a transient failure is retried — a rejected request or a tool
        error would fail identically — and the waiting is interruptible, so
        stopping the turn still stops it at once.
        """
        budget = LLM_RETRY_BUDGET
        attempt = 0
        while True:
            attempt += 1
            self._inflight = asyncio.ensure_future(
                asyncio.to_thread(self.backend.complete, tools, self.max_tokens, force_tool_use=force_tool_use)
            )
            try:
                return await asyncio.shield(self._inflight)
            except (TransientEndpointError, TimeoutError) as exc:
                delay = min(
                    LLM_RETRY_DELAY * 2 ** (attempt - 1) * (1 + random.uniform(0, 0.25)),
                    budget,
                )
                if attempt >= MAX_LLM_ATTEMPTS or delay <= 0:
                    logger.error(
                        "Turn %d — the endpoint stayed unreachable over %d attempt(s)",
                        self._turn,
                        attempt,
                    )
                    raise TransientEndpointError(
                        f"The model endpoint did not answer after {attempt} "
                        "attempts; it may be restarting, so try again in a "
                        f"moment.\n{exc}"
                    ) from exc
                budget -= delay
                logger.warning(
                    "Turn %d — the endpoint did not answer (attempt %d of %d); " "retrying in %.1fs: %s",
                    self._turn,
                    attempt,
                    MAX_LLM_ATTEMPTS,
                    delay,
                    str(exc).partition("\n")[0],
                )
                self._write_event("llm_retry", {"attempt": attempt, "delay_s": round(delay, 2)})
                self._events.on_notice(
                    "The model endpoint is not answering, retrying " f"({attempt + 1} of {MAX_LLM_ATTEMPTS})..."
                )
                await asyncio.sleep(delay)

    async def _handle_tool_calls(self, result: ChatResult, round_idx: int) -> list[ToolResult]:
        """Execute all tool calls and return results for the backend."""
        results: list[ToolResult] = []

        for tc in result.tool_calls:
            self._events.on_tool_call(tc.name, tc.arguments)
            logger.info(
                "Turn %d round %d — calling tool %s(%s)",
                self._turn,
                round_idx,
                tc.name,
                _summarize_dict(tc.arguments),
            )
            self._write_event(
                "tool_call",
                {
                    "name": tc.name,
                    "arguments": tc.arguments,
                    "round": round_idx,
                },
            )

            t0 = time.monotonic()
            try:
                local = self.local_tools.get(tc.name)
                if local is not None:
                    result_text = local[1](_drop_retry_argument(tc.arguments))
                else:
                    resolved = self.mcp.resolve_tool_name(tc.name)
                    if resolved is None or (self._allowed_tools is not None and resolved not in self._allowed_tools):
                        known = ", ".join(t["name"] for t in await self._scoped_tools())
                        raise UnknownToolError(
                            f"Unknown tool '{tc.name}'. Available tools: {known}. "
                            "Scoring components are listed by "
                            "list_scoring_components."
                        )
                    if resolved != tc.name:
                        logger.info(
                            "Turn %d round %d — aliasing tool %s -> %s",
                            self._turn,
                            round_idx,
                            tc.name,
                            resolved,
                        )
                    arguments, dropped = _drop_human_only_arguments(resolved, tc.arguments)
                    arguments = _drop_retry_argument(arguments)
                    if dropped:
                        logger.info(
                            "Turn %d round %d — dropped the argument(s) %s from the call of %s",
                            self._turn,
                            round_idx,
                            ", ".join(dropped),
                            resolved,
                        )
                    result_text = await self.mcp.call_tool(resolved, arguments)
                elapsed = time.monotonic() - t0

                logger.info(
                    "Turn %d round %d — tool %s returned %d chars in %.2fs",
                    self._turn,
                    round_idx,
                    tc.name,
                    len(result_text),
                    elapsed,
                )
                self._write_event(
                    "tool_result",
                    {
                        "name": tc.name,
                        "content_length": len(result_text),
                        "elapsed_s": round(elapsed, 3),
                        "is_error": False,
                        "round": round_idx,
                    },
                )

                self._events.on_tool_result(tc.name, result_text, is_error=False)

                results.append(
                    ToolResult(
                        tool_call_id=tc.id,
                        content=_cap_for_model(result_text),
                    )
                )
            except Exception as exc:
                elapsed = time.monotonic() - t0
                error_msg = f"Tool call failed: {exc}"
                logger.error(
                    "Turn %d round %d — tool %s failed after %.2fs: %s",
                    self._turn,
                    round_idx,
                    tc.name,
                    elapsed,
                    exc,
                    exc_info=not isinstance(exc, UnknownToolError),
                )
                self._write_event(
                    "tool_result",
                    {
                        "name": tc.name,
                        "error": str(exc),
                        "elapsed_s": round(elapsed, 3),
                        "is_error": True,
                        "round": round_idx,
                    },
                )
                self._events.on_tool_result(tc.name, error_msg, is_error=True)
                key = (tc.name, json.dumps(_drop_retry_argument(tc.arguments), sort_keys=True, default=str))
                self._failures[key] = self._failures.get(key, 0) + 1
                results.append(
                    ToolResult(
                        tool_call_id=tc.id,
                        content=error_msg,
                        is_error=True,
                    )
                )

        return results

    def reset_history(self) -> None:
        """Clear conversation history to start a fresh session."""
        logger.info("Conversation history reset")
        self._write_event("reset", {})
        self._turn = 0
        if self._system_prompt is not None:
            prompt = self._system_prompt
        else:
            from reinvent4_agent.system_prompt import SYSTEM_PROMPT

            prompt = SYSTEM_PROMPT
        self.backend.reset(prompt)

    # ------------------------------------------------------------------
    # Background monitoring
    # ------------------------------------------------------------------

    async def start_monitoring(self, poll_interval: float = 120.0) -> None:
        """Start background job monitoring."""
        if self._monitor_task is not None:
            return
        self._monitor_running = True
        self._seen_alerts.clear()
        self._monitor_task = asyncio.create_task(self._monitor_loop(poll_interval))
        logger.info("Monitor started (poll every %.0fs)", poll_interval)

    async def stop_monitoring(self) -> None:
        """Stop background monitoring."""
        self._monitor_running = False
        if self._monitor_task is not None:
            self._monitor_task.cancel()
            try:
                await self._monitor_task
            except asyncio.CancelledError:
                pass
            self._monitor_task = None
        logger.info("Monitor stopped")

    async def _monitor_loop(self, poll_interval: float) -> None:
        """Periodically call get_job_alerts and act on results."""
        while self._monitor_running:
            try:
                await asyncio.sleep(poll_interval)
                if not self._monitor_running:
                    break
                await self._check_alerts()
            except asyncio.CancelledError:
                break
            except Exception:
                logger.error("Monitor loop error", exc_info=True)
                await asyncio.sleep(30)

    async def _check_alerts(self) -> None:
        """Fetch alerts and dispatch actions based on severity."""
        async with self._chat_lock:
            alerts_json = await self.mcp.call_tool("get_job_alerts", {})

        try:
            alerts = json.loads(alerts_json)
        except (json.JSONDecodeError, TypeError):
            return

        if not alerts:
            return

        for alert in alerts:
            job_id = alert.get("job_id", "")
            alert_type = alert.get("type", "")
            key = (job_id, alert_type)
            if key in self._seen_alerts:
                continue
            self._seen_alerts.add(key)

            severity = alert.get("severity", "low")
            logger.info(
                "Monitor alert [%s] job=%s type=%s: %s",
                severity,
                job_id,
                alert_type,
                alert.get("message", "")[:200],
            )

            self._events.on_monitor_alert(alert)

            prompt = (
                f"[MONITOR] Alert ({severity}): " f"{alert.get('message', '')} " f"[job_id={job_id}, type={alert_type}]"
            )
            try:
                async with self._chat_lock:
                    response = await self.chat(prompt)
                self._events.on_monitor_response(response)
                self._log_monitor_action(alert, response)
            except Exception:
                logger.error(
                    "Monitor autonomous action failed",
                    exc_info=True,
                )

    def _log_monitor_action(
        self,
        alert: dict[str, Any],
        response: str | None,
    ) -> None:
        """Write a monitor action to the job's monitor_actions.jsonl."""
        self._write_event(
            "monitor_alert",
            {
                "alert": alert,
                "response": response[:500] if response else None,
            },
        )
        working_dir = (alert.get("details") or {}).get("working_dir")
        if not working_dir:
            return
        record = {
            "ts": datetime.now().isoformat(),
            "alert_type": alert.get("type"),
            "severity": alert.get("severity"),
            "message": alert.get("message"),
            "action": ("Autonomous LLM response" if response else "Notified user (medium severity)"),
            "agent_response": response[:1000] if response else None,
        }
        try:
            p = Path(working_dir) / "monitor_actions.jsonl"
            with open(p, "a", encoding="utf-8") as f:
                f.write(json.dumps(record, default=str) + "\n")
        except OSError:
            logger.debug("Failed to write monitor action log", exc_info=True)

    # ------------------------------------------------------------------
    # Transcript
    # ------------------------------------------------------------------

    def _write_event(self, event_type: str, data: dict[str, Any]) -> None:
        """Append a structured event to the JSONL transcript file."""
        if self._transcript_path is None:
            return
        record = {
            "ts": datetime.now().isoformat(),
            "turn": self._turn,
            "event": event_type,
            **data,
        }
        try:
            with open(self._transcript_path, "a", encoding="utf-8") as f:
                f.write(json.dumps(record, default=str) + "\n")
        except OSError:
            logger.debug("Failed to write transcript event", exc_info=True)


# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------


def _init_transcript(log_dir: str | None, name: str = "agent") -> str | None:
    """Create the transcript JSONL file path if log_dir is set.

    ``name`` is included in the filename so that the Driver and Reviewer
    agents in a co-scientist run write to separate transcripts instead of
    interleaving into one file.
    """
    if not log_dir:
        return None
    d = Path(log_dir).expanduser()
    d.mkdir(parents=True, exist_ok=True)
    ts = datetime.now().strftime("%Y%m%d_%H%M%S")
    path = str(d / f"session_{ts}_{name}.jsonl")
    logger.info("Transcript file: %s", path)
    return path


def _cap_for_model(text: str) -> str:
    """Shorten a tool result to MAX_TOOL_RESULT_CHARS, saying so in the text."""
    if len(text) <= MAX_TOOL_RESULT_CHARS:
        return text
    return (
        text[:MAX_TOOL_RESULT_CHARS] + f"\n\n[Result cut at {MAX_TOOL_RESULT_CHARS} of {len(text)} characters. "
        "If you need the rest, ask the tool for less, for example fewer rows or one item.]"
    )


def _summarize_dict(d: dict[str, Any], max_len: int = 120) -> str:
    """Short repr of a dict for log messages."""
    s = json.dumps(d, default=str)
    if len(s) > max_len:
        return s[: max_len - 3] + "..."
    return s
