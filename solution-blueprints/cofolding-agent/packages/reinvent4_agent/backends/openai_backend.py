# Copyright © Advanced Micro Devices, Inc., or its affiliates.
#
# SPDX-License-Identifier: MIT

"""OpenAI Chat Completions API backend.

Uses the ``openai`` SDK against any OpenAI-compatible endpoint: a
private LLM gateway, OpenAI itself, vLLM, Ollama, LiteLLM, and so on.

A gateway that publishes OpenAI models as Azure deployments is addressed
accordingly, so a gateway key — like an ``*.openai.azure.com`` host —
selects ``AzureOpenAI``: an
``api-version`` query parameter and a per-deployment base URL of
``<root>/openai/deployments/<model>``.  Every other endpoint uses the
plain ``openai.OpenAI`` client with the base URL as given, as does a URL
that explicitly names the ``/openai/v1`` route.
"""

from __future__ import annotations

import json
import logging
import os
import re
import uuid
from collections.abc import Callable
from typing import Any
from urllib.parse import urlsplit

import openai
from openai.types.chat import ChatCompletionMessage
from reinvent4_agent.backends import (
    ChatResult,
    EndpointError,
    LLMBackend,
    ModelChoice,
    ToolCall,
    ToolResult,
    TransientEndpointError,
    connection_failure_report,
    empty_response_report,
    rejected_request_report,
)

logger = logging.getLogger(__name__)

#: Used when the Azure route is selected without an explicit version.
#: Function calling needs >= 2023-07-01-preview; reasoning parameters
#: need >= 2024-12-01-preview.
DEFAULT_API_VERSION = "2024-12-01-preview"

#: Reasoning models: they reject ``max_tokens``, and the cap they do take
#: covers hidden reasoning as well as the reply.  Matched on the model or
#: deployment id, which is often prefixed (``my-gpt-5``) or versioned
#: (``GPT-5.4``, ``o3-mini``).
_REASONING_MODEL_RE = re.compile(
    r"(?:^|[-._/])(gpt-?5|o[1345])(?:[-._]|$)",
    re.IGNORECASE,
)

#: Floor for the reasoning-model token cap.  A cap sized for a plain chat
#: model is easily consumed by reasoning alone, which truncates the turn
#: before a single visible token is produced.
MIN_REASONING_TOKEN_CAP = 32768

#: Seconds to wait for one reply.  The SDK default (10 minutes, then retry)
#: suits hosted APIs; a local reasoning model writing tens of thousands of
#: tokens can need longer, and every retry starts the reply from scratch.
REQUEST_TIMEOUT = float(os.environ.get("REINVENT4_AGENT_REQUEST_TIMEOUT") or 3600)

_DEPLOYMENTS_PATH = "/openai/deployments/"

#: OpenAI-compatible route some endpoints expose alongside the Azure
#: deployments one.  Naming it in the base URL opts out of the Azure
#: addressing that is otherwise inferred.
_GATEWAY_OPENAI_PATH = "/openai/v1"

#: Azure OpenAI resources, which are always addressed by deployment.
_AZURE_HOST_SUFFIX = ".openai.azure.com"

#: Token Mistral models emit ahead of a tool call.  It reaches the client
#: only when the server's own tool-call parser gave up on the output:
#: vLLM's ``mistral`` parser fails on Mistral Large 3 ("Error in
#: extracting tool call from response") and returns the block as content.
_MISTRAL_BOT_TOKEN = "[TOOL_CALLS]"

#: Separates the tool name from its arguments on tokenizer v13.  Servers
#: that decode without special tokens drop it, so treat it as optional.
_MISTRAL_ARGS_TOKEN = "[ARGS]"

#: Mistral validates tool-call ids as exactly nine alphanumerics and
#: rejects the whole conversation otherwise, so ids for recovered calls
#: have to match that shape rather than the usual ``call_*``.
_MISTRAL_TOOL_CALL_ID_LEN = 9

#: Hermes-template models, Qwen3 among them, write a tool call as a JSON
#: object between ``<tool_call>`` tags.  vLLM's ``hermes`` parser normally
#: turns that into a structured call; when it does not, the block arrives as
#: message text, the agent has nothing to run and ends the turn with the
#: markup as its answer.  The close tag is optional so that a truncated block
#: still matches, fails to parse, and is left as text rather than half-run.
_HERMES_TOOL_CALL_RE = re.compile(
    r"<tool_call>\s*(.*?)\s*(?:</tool_call>|\Z)",
    re.DOTALL | re.IGNORECASE,
)

#: Tools that may run from a tool call whose brackets were repaired.  A
#: repair can put a key at the wrong level, and a call that still validates
#: then does something other than what the model wrote.  Only tools that
#: read are listed: a call to any other tool, including one added later, is
#: refused as malformed so that the model sends it again.
TOOLS_RUN_AFTER_REPAIR = frozenset(
    {
        "fetch_compound",
        "fetch_target_info",
        "get_job_alerts",
        "get_optimization_status",
        "get_top_candidates",
        "get_ttp",
        "list_available_models",
        "list_external_services",
        "list_jobs",
        "list_scoring_components",
        "list_shared_assets",
        "list_transforms",
        "list_ttps",
        "predict_admet",
        "predict_retrodmta",
        "profile_interactions",
        "read_molecules",
        "read_results",
        "score_molecules",
    }
)


class _RefusedRepairError(Exception):
    """A repaired tool call names a tool that is not in :data:`TOOLS_RUN_AFTER_REPAIR`."""


#: vLLM decodes tool-call arguments from the JSON text OpenAI clients send
#: into a Python object before it renders the chat template, because that
#: is what tool-use templates are expected to want.  DeepSeek-V3.1's own
#: template instead concatenates the value straight onto a string, so the
#: render raises and the whole conversation comes back as HTTP 400 as soon
#: as the history holds one assistant tool call.
_TEMPLATE_CONCAT_RE = re.compile(r'can only concatenate str \(not "(?:dict|list|int|float|bool)"\) to str')

#: ``tool_choice="required"`` makes the server parse the WHOLE reply as a
#: JSON list of tool calls, and it answers HTTP 400 when that parse fails.
#: A reasoning model causes this with its own output: it opens with a
#: thinking block, which is not JSON, so nothing parses unless the model
#: finishes thinking and writes the call inside the token budget.  It is
#: intermittent, because that depends on how long the model thinks.
_TOOL_CALL_NOT_JSON_RE = re.compile(r"json_invalid|Invalid JSON", re.IGNORECASE)

#: The conversation plus the requested reply no longer fit the context window.
#: Every tool result is appended to the history, and structure and scoring
#: results are large, so a productive turn grows the prompt fast.  The
#: endpoint reports the numbers it used, which is enough to ask again for a
#: reply that does fit.
#:
#: vLLM: "You passed 28673 input tokens and requested 4096 output tokens.
#: However, the model's context length is only 32768 tokens".
_CONTEXT_OVERFLOW_VLLM_RE = re.compile(
    r"passed\s+(\d+)\s+input tokens.*?requested\s+(\d+)\s+output tokens" r".*?context length is only\s+(\d+)",
    re.IGNORECASE | re.DOTALL,
)

#: OpenAI and Azure: "This model's maximum context length is 8192 tokens.
#: However, you requested 8500 tokens (7500 in the messages, 1000 in the
#: completion)".  The same endpoints drop the bracketed split when the
#: messages alone are too long, which leaves no completion size to read.
_CONTEXT_OVERFLOW_OPENAI_RE = re.compile(
    r"maximum context length is\s+(\d+)\s+tokens" r".*?\(\s*(\d+)\s+in the messages,\s*(\d+)\s+in the completion",
    re.IGNORECASE | re.DOTALL,
)

#: Below this a reply is not worth asking for: a budget of a few dozen
#: tokens turns a clear "the conversation is too long" error into a
#: truncated sentence.
MIN_USEFUL_OUTPUT_TOKENS = 512

#: Not every OpenAI-compatible server takes ``parallel_tool_calls``.  One that
#: does not names it in the rejection, so the parameter can be dropped and the
#: request sent again rather than failing the turn over a hint.
_UNKNOWN_PARALLEL_PARAM_RE = re.compile(r"parallel_tool_calls", re.IGNORECASE)

#: Held back from the room the endpoint reports, because its numbers do not
#: agree to the token: the same conversation can be counted one token larger
#: on the retry.  A retry sized to the exact remainder then fails again.
CONTEXT_SAFETY_MARGIN = 64

#: How many times a rejected request may be adapted and sent again.  One is
#: not enough: the endpoint can count the same conversation larger on the
#: retry, and a rejection can call for a second, different adaptation.  Each
#: repeat adapts to the rejection in hand, so it uses the newer numbers.
#: Three halvings take a 4096-token reply down to MIN_USEFUL_OUTPUT_TOKENS.
#: The bound stops a server that rejects everything from being asked forever.
MAX_REJECTION_ADAPTATIONS = 3

#: How many times one request may shorten the history and be sent again when
#: the prompt alone does not fit.  The second pass corrects the estimate with
#: the numbers of the second rejection.
MAX_HISTORY_COMPACTIONS = 2

#: Characters per token for estimating a prompt the endpoint has not measured.
CHARS_PER_TOKEN = 3.3

#: A tool result at least this long is shortened before the smaller ones.
LARGE_TOOL_RESULT_CHARS = 2000

#: A tool result this short is not worth replacing by a stub.
MIN_COMPACTED_RESULT_CHARS = 300

#: The arguments of an old tool call longer than this are shortened.
MAX_KEPT_ARGUMENTS_CHARS = 1500

#: A string argument longer than this is replaced when its call is shortened.
MAX_KEPT_ARGUMENT_STRING_CHARS = 200

#: The newest exchanges (an assistant reply and its tool results) that are
#: never shortened: the model is working from them.
KEPT_EXCHANGES = 2


def _reported_room(used: int, requested: int, context: int) -> int | None:
    """Room the rejection leaves for a reply, or None when it cannot be read.

    vLLM does not always report the prompt it measured.  It can report the
    largest prompt that would have fitted the requested cap, plus one: a
    38-token prompt sent with ``max_tokens=32760`` against a 32768-token
    context is rejected as "You passed 9 input tokens", because
    ``32768 - 32760 + 1 == 9``.  Such a report always sums with the requested
    cap to one over the context, so a reply sized from it shrinks by a fixed
    amount however large the real overflow is.  A report like that is refused
    here, and the caller halves the reply instead.
    """
    if used + requested == context + 1:
        return None
    return context - used - CONTEXT_SAFETY_MARGIN


def _context_overflow(message: str) -> tuple[int, int, int] | None:
    """Read (prompt tokens, reply tokens asked for, context size) from a 400.

    Returns None when the message is about something else, so the caller
    can try the other adaptations.
    """
    vllm = _CONTEXT_OVERFLOW_VLLM_RE.search(message)
    if vllm is not None:
        used, requested, context = (int(value) for value in vllm.groups())
        return used, requested, context

    openai_style = _CONTEXT_OVERFLOW_OPENAI_RE.search(message)
    if openai_style is not None:
        context, used, requested = (int(value) for value in openai_style.groups())
        return used, requested, context

    return None


class OpenAIBackend(LLMBackend):
    """OpenAI Chat Completions API backend.

    Parameters
    ----------
    model:
        Model name, or the deployment id on an Azure-style endpoint
        (e.g. ``gpt-5-mini``, ``GPT-4.1-mini``, ``o1``).
    base_url:
        API endpoint.  On a gateway this is the root
        (``https://llm-gateway.example.com``), since the deployment path
        is appended.  ``None`` → default ``api.openai.com``.
    api_key:
        API key / bearer token.  Falls back to ``gateway_key``.
    gateway_key:
        Gateway subscription key.  The gateway authenticates on the
        ``Ocp-Apim-Subscription-Key`` header; it is also passed as the
        bearer token because the SDK requires a key.
    api_version:
        Azure ``api-version``.  Defaults to :data:`DEFAULT_API_VERSION`
        whenever the Azure route is used.
    verify_ssl:
        Whether to verify TLS certificates.
    reasoning_effort:
        ``"low"``/``"medium"``/``"high"`` for reasoning models.  Reasoning
        models take their token cap as ``max_completion_tokens`` whether
        or not this is set, and that cap has to cover the reasoning
        tokens too — see :data:`MIN_REASONING_TOKEN_CAP`.
    model_choice:
        Called before every request for the model to address and what it
        needs sent with it, for an endpoint whose model can change under
        a running conversation.  Ignored on the Azure deployments route,
        where the model is part of the URL the client was built with.
    system_prompt:
        System prompt for the conversation.
    """

    def __init__(
        self,
        *,
        model: str,
        base_url: str | None = None,
        api_key: str | None = None,
        gateway_key: str | None = None,
        api_version: str | None = None,
        verify_ssl: bool = True,
        reasoning_effort: str | None = None,
        model_choice: Callable[[], ModelChoice] | None = None,
        system_prompt: str,
    ) -> None:
        self._model_choice = model_choice
        self._choice = ModelChoice(model=model)
        self.reasoning_effort = reasoning_effort
        self._verify_ssl = verify_ssl
        # gpt-5 and the o-series reject max_tokens, so send the parameter
        # they want up front: a proxy in front of the model may quietly
        # translate max_tokens instead of rejecting it, in which case
        # there is no error to adapt to.  complete() still switches either
        # way round if the endpoint disagrees.
        self._token_param = "max_completion_tokens" if reasoning_effort or _is_reasoning_model(model) else "max_tokens"

        default_headers: dict[str, str] = {}
        if gateway_key:
            default_headers["Ocp-Apim-Subscription-Key"] = gateway_key
            default_headers["user"] = _get_username()

        kwargs: dict[str, Any] = {"timeout": REQUEST_TIMEOUT}
        if default_headers:
            kwargs["default_headers"] = default_headers
        if not verify_ssl:
            # Must come from the SDK: it type-checks http_client against the
            # httpx distribution it was built against, which newer releases
            # ship as `httpx2`, so a plain `httpx.Client` is rejected.
            kwargs["http_client"] = openai.DefaultHttpxClient(verify=False)

        if _use_azure_route(base_url, gateway_key, api_version):
            if not base_url:
                raise ValueError(
                    "An Azure-style endpoint (api_version) requires a base "
                    "URL, e.g. https://llm-gateway.example.com — set "
                    "REINVENT4_AGENT_BASE_URL or --base-url."
                )
            # The Azure samples authenticate purely through the gateway
            # headers and send a placeholder key.
            self.api_version = api_version or DEFAULT_API_VERSION
            self.base_url = _deployment_url(base_url, model)
            self.client: openai.OpenAI = openai.AzureOpenAI(
                api_key=api_key or "dummy",
                api_version=self.api_version,
                base_url=self.base_url,
                **kwargs,
            )
        else:
            self.api_version = None
            self.base_url = base_url
            if base_url:
                kwargs["base_url"] = base_url
            self.client = openai.OpenAI(
                api_key=api_key or gateway_key or "dummy",
                **kwargs,
            )

        self._system_prompt = system_prompt
        self._messages: list[dict[str, Any]] = [
            {"role": "system", "content": system_prompt},
        ]
        # Set once an endpoint rejects a history that holds a tool call --
        # see _TEMPLATE_CONCAT_RE.
        self._quote_tool_arguments = False
        # Prompt tokens the endpoint counted per estimated token, from the
        # last reply.  Used to size a shortened history.
        self._token_ratio = 1.0

    @property
    def model(self) -> str:
        """The model this backend is addressing, as of its last request."""
        return self._choice.model

    def _resolve_model(self) -> ModelChoice:
        """The model for the request about to be sent.

        The conversation is kept here and the model is chosen outside, so a
        model swapped between two turns continues the same history.  A chooser
        that fails leaves the last choice standing rather than the turn.
        """
        if self._model_choice is None or self.api_version:
            return self._choice
        try:
            self._choice = self._model_choice()
        except Exception:
            logger.warning("Could not read the current model; keeping %s", self._choice.model)
        return self._choice

    # ------------------------------------------------------------------
    # LLMBackend interface
    # ------------------------------------------------------------------

    def complete(
        self,
        tools: list[dict[str, Any]],
        max_tokens: int,
        *,
        force_tool_use: bool = False,
    ) -> ChatResult:
        self.repair_dangling_tool_use()
        openai_tools = self._convert_tools(tools)
        choice = self._resolve_model()

        kwargs: dict[str, Any] = {
            "model": choice.model,
            "messages": self._history_messages(),
            self._token_param: self._token_cap(max_tokens),
        }
        if choice.extra_body:
            kwargs["extra_body"] = dict(choice.extra_body)
        if self.reasoning_effort and choice.supports_reasoning_effort:
            kwargs["reasoning_effort"] = self.reasoning_effort
        if openai_tools:
            kwargs["tools"] = openai_tools
            # DeepSeek-V3.1 (and some other OpenAI-compatible servers)
            # ignore tool_choice=auto and print a fake call as markdown.
            # Force a real tool_calls payload on the first round of a turn.
            kwargs["tool_choice"] = "required" if force_tool_use else "auto"
            # One call per round.  The agent runs calls in sequence anyway, and
            # some servers refuse a history that holds a reply with more than
            # one: vLLM's llama3_json parser answers "This model only supports
            # single tool-calls at once!" on the NEXT request, after the calls
            # have run.  _adapt_to_rejection drops it where it is not accepted.
            kwargs["parallel_tool_calls"] = False

        reply_cap = kwargs[self._token_param]
        response = None
        rejection: openai.BadRequestError | None = None
        adaptations = compactions = 0
        while True:
            try:
                response = self._request(kwargs)
                break
            except openai.BadRequestError as exc:
                rejection = exc
                if adaptations < MAX_REJECTION_ADAPTATIONS and self._adapt_to_rejection(exc, kwargs):
                    adaptations += 1
                    continue
                if compactions < MAX_HISTORY_COMPACTIONS and self._compact_history(
                    exc, kwargs, reply_cap, again=compactions > 0
                ):
                    compactions += 1
                    continue
                break
        if response is None:
            raise EndpointError(
                rejected_request_report(
                    rejection,
                    self._endpoint_label(),
                    hints=self._route_hints(),
                )
            ) from rejection

        prompt_tokens = getattr(getattr(response, "usage", None), "prompt_tokens", 0) or 0
        if isinstance(prompt_tokens, int) and prompt_tokens > 0:
            self._token_ratio = prompt_tokens / max(_estimate_tokens(kwargs["messages"], kwargs.get("tools")), 1.0)

        choice = response.choices[0]
        message = choice.message

        tool_calls: list[ToolCall] = []
        for tc in message.tool_calls or []:
            args = _parse_tool_arguments(tc.function.arguments)
            tool_calls.append(ToolCall(id=tc.id, name=tc.function.name, arguments=args))

        text = _message_content_for_history(message.content)
        recovered = malformed = False
        malformed_error: str | None = None
        if not tool_calls and _has_text_tool_call(text):
            tool_calls, text = _recover_text_tool_calls(text or "", truncated=choice.finish_reason == "length")
            recovered = bool(tool_calls)
            malformed = not recovered
            if malformed:
                malformed_error = _text_tool_call_error(text or "")
                logger.warning("%s wrote a tool call as text that is not valid JSON (%s)", self.model, malformed_error)
            if recovered:
                logger.warning(
                    "%s returned %d tool call(s) as text; the endpoint's "
                    "tool-call parser did not convert them. Reading them "
                    "from the message content.",
                    self.model,
                    len(tool_calls),
                )

        # Go by the tool calls themselves rather than the finish reason:
        # proxies in front of a model do not all report "tool_calls", and
        # ignoring the calls would strand the turn with nothing to say.
        needs_tool = len(tool_calls) > 0
        if needs_tool and choice.finish_reason != "tool_calls":
            logger.debug(
                "Endpoint reported finish_reason=%r alongside %d tool " "call(s); running them anyway.",
                choice.finish_reason,
                len(tool_calls),
            )

        usage = getattr(response, "usage", None)
        output_tokens = getattr(usage, "completion_tokens", 0) or 0
        reasoning_tokens = _reasoning_tokens(usage)

        # An empty turn would otherwise read as "the model is done", and
        # the agent loop would end the turn with nothing to show.  Leave
        # it out of the history too: a content-less assistant message
        # carries no information and some endpoints reject it.
        if not (text or "").strip() and not tool_calls:
            raise EndpointError(
                self._empty_response_report(
                    choice.finish_reason,
                    kwargs,
                    output_tokens,
                    reasoning_tokens,
                )
            )

        if choice.finish_reason == "length":
            logger.warning(
                "Response truncated at the token cap (%s=%s); the reply is " "incomplete.",
                self._token_param,
                kwargs.get(self._token_param),
            )

        if recovered:
            self._messages.append(_recovered_message_dict(text, tool_calls, _reasoning_text(message)))
        else:
            self._messages.append(_message_to_dict(message))

        return ChatResult(
            text=text,
            tool_calls=tool_calls,
            thinking=_reasoning_text(message),
            needs_tool_response=needs_tool,
            input_tokens=getattr(usage, "prompt_tokens", 0) or 0,
            output_tokens=output_tokens,
            reasoning_tokens=reasoning_tokens,
            malformed_tool_call=malformed,
            malformed_tool_call_error=malformed_error,
        )

    def add_user_message(self, content: str) -> None:
        self._messages.append({"role": "user", "content": content})

    def add_tool_results(self, results: list[ToolResult]) -> None:
        for r in results:
            self._messages.append(
                {
                    "role": "tool",
                    "tool_call_id": r.tool_call_id,
                    "content": _message_content_for_history(r.content) or "",
                }
            )

    def repair_dangling_tool_use(self) -> None:
        if not self._messages or self._messages[-1].get("role") != "assistant":
            return
        tool_calls = self._messages[-1].get("tool_calls") or []
        for tc in tool_calls:
            self._messages.append(
                {
                    "role": "tool",
                    "tool_call_id": tc["id"],
                    "content": "Tool call aborted.",
                }
            )

    def reset(self, system_prompt: str) -> None:
        self._system_prompt = system_prompt
        self._messages = [
            {"role": "system", "content": system_prompt},
        ]

    # ------------------------------------------------------------------
    # Helpers
    # ------------------------------------------------------------------

    def _endpoint_label(self) -> str:
        return self.base_url or "https://api.openai.com"

    def _route_hints(self) -> list[str]:
        """Advice for errors that point at the URL rather than the payload."""
        if self.api_version:
            return [
                f"'{self.model}' must be the Azure deployment id, and the "
                "request goes to "
                f"<base-url>{_DEPLOYMENTS_PATH}{self.model}/chat/completions"
                f"?api-version={self.api_version}.",
                "Drop --api-version to use the standard " f"{_GATEWAY_OPENAI_PATH} route instead.",
            ]
        return [
            "'Resource not found' means the endpoint serves neither this "
            f"route nor this model. List what it does serve with: curl -H "
            f"'Ocp-Apim-Subscription-Key: $LLM_GATEWAY_KEY' -H 'user: "
            f"{_get_username()}' {self._endpoint_label()}/models",
            "If that 404s too, the endpoint only exposes Azure "
            "deployments: set REINVENT4_AGENT_API_VERSION (e.g. "
            f"{DEFAULT_API_VERSION}) to switch to "
            f"<base-url>{_DEPLOYMENTS_PATH}<model>/chat/completions.",
            "A 'deployment not found' reply instead means part of the URL "
            "path was read as a deployment name — check "
            "REINVENT4_AGENT_BASE_URL.",
        ]

    def _history_messages(self) -> list[dict[str, Any]]:
        """The conversation in the shape this endpoint has accepted so far."""
        return [_history_message(m, quote_tool_arguments=self._quote_tool_arguments) for m in self._messages]

    def _adapt_to_rejection(
        self,
        exc: openai.BadRequestError,
        kwargs: dict[str, Any],
    ) -> bool:
        """Rewrite ``kwargs`` for a retry, or report that nothing applies."""

        swapped = self._swap_token_param(exc)
        if swapped is not None:
            old, new = swapped
            kwargs[new] = self._token_cap(kwargs.pop(old))
            return True

        # parallel_tool_calls is a hint, not a requirement: drop it and send
        # the request again.
        if "parallel_tool_calls" in kwargs and _UNKNOWN_PARALLEL_PARAM_RE.search(str(exc)):
            logger.info(
                "%s does not accept parallel_tool_calls; sending the request without it.",
                self._endpoint_label(),
            )
            kwargs.pop("parallel_tool_calls")
            return True

        # The conversation plus the reply no longer fit.  The context size is
        # read from the rejection, so any context size is handled the same way.
        overflow = _context_overflow(str(exc))
        if overflow is not None:
            used, requested, context = overflow
            # Shrink what was actually sent, not what the rejection says was
            # sent: only the first is certain to get smaller.
            sent_cap = kwargs.get(self._token_param) or requested
            room = _reported_room(used, requested, context)
            if room is not None and room < sent_cap:
                # The endpoint measured the prompt, so it knows what fits.
                target = room
            else:
                # It did not, or it left no less than was already asked for.
                # Halving needs no numbers and converges either way.
                target = sent_cap // 2

            if target < MIN_USEFUL_OUTPUT_TOKENS:
                # A request with so little room can only come back truncated.
                logger.error(
                    "%s cannot answer within its %d-token context: a reply "
                    "small enough to fit would be under %d tokens. The history "
                    "has to be shortened.",
                    self._endpoint_label(),
                    context,
                    MIN_USEFUL_OUTPUT_TOKENS,
                )
                return False

            logger.warning(
                "%s rejected a %d-token reply against its %d-token context. "
                "Asking for %d instead. The conversation is near the limit; a "
                "longer one will need the history trimmed.",
                self._endpoint_label(),
                requested,
                context,
                target,
            )
            kwargs[self._token_param] = target
            return True

        # The server could not read the reply as a list of tool calls.  The
        # same request fails again, but without forcing a call the endpoint
        # reads tool calls out of the text and returns plain text when it
        # finds none, instead of rejecting the whole request.
        if kwargs.get("tool_choice") == "required" and _TOOL_CALL_NOT_JSON_RE.search(str(exc)):
            logger.warning(
                "%s could not parse the reply as a tool-call list. This is "
                "what a reasoning model does when its thinking fills the "
                "token budget before the call is written. Retrying with "
                "tool_choice=auto.",
                self._endpoint_label(),
            )
            kwargs["tool_choice"] = "auto"
            return True

        if self._quote_tool_arguments or not _TEMPLATE_CONCAT_RE.search(str(exc)):
            return False

        logger.info(
            "%s rejected a history containing a tool call because its chat "
            "template concatenates the decoded arguments; sending them as a "
            "JSON string instead.",
            self._endpoint_label(),
        )
        self._quote_tool_arguments = True
        kwargs["messages"] = self._history_messages()
        return True

    def _compact_history(
        self, exc: openai.BadRequestError, kwargs: dict[str, Any], reply_cap: int, *, again: bool = False
    ) -> bool:
        """Shorten old tool results and calls so the prompt fits, or report that it cannot.

        Used when the prompt alone is too long, so a smaller reply cannot help.
        Old tool results are replaced by a stub, the large ones first, then the
        long arguments of old tool calls.  The system prompt, the last user
        message and the newest exchanges are kept as they are.  The history
        stays shortened for later requests.

        The prompt size is estimated from its length, scaled up by what the
        endpoint counted for an earlier prompt and by what this rejection
        reports.  When a second pass finds nothing left to shorten, the reply
        is halved.  ``again`` marks that second pass.
        """
        overflow = _context_overflow(str(exc))
        if overflow is None:
            return False
        used, requested, context = overflow
        sent_cap = kwargs.get(self._token_param) or reply_cap
        measured = _reported_room(used, requested, context) is not None
        prompt_alone = (
            used + MIN_USEFUL_OUTPUT_TOKENS > context if measured else sent_cap // 2 < MIN_USEFUL_OUTPUT_TOKENS
        )
        if not (again or prompt_alone):
            return False
        sent = _estimate_tokens(kwargs["messages"], kwargs.get("tools"))
        # A derived report (see _reported_room) is only a lower bound, so
        # nothing here scales the estimate down.
        ratio = max(1.0, self._token_ratio, used / sent if sent else 1.0)
        reply = min(reply_cap, max(MIN_USEFUL_OUTPUT_TOKENS, reply_cap // 2))
        wanted = max(context - CONTEXT_SAFETY_MARGIN - reply, 0)

        def estimate() -> float:
            return _estimate_tokens(self._history_messages(), kwargs.get("tools")) * ratio

        compacted = 0
        for index, shorten in self._compaction_steps():
            if compacted and estimate() <= wanted:
                break
            if shorten(index):
                compacted += 1
        kwargs["messages"] = self._history_messages()
        cap = min(reply_cap, int(context - CONTEXT_SAFETY_MARGIN - estimate()))
        if not compacted:
            cap = min(cap, sent_cap // 2)
        if cap < MIN_USEFUL_OUTPUT_TOKENS:
            logger.error(
                "%s: the conversation does not fit the %d-token context, also after "
                "shortening %d old message(s) of the history. Start a new conversation.",
                self._endpoint_label(),
                context,
                compacted,
            )
            return False
        logger.warning(
            "%s: the prompt alone did not fit the %d-token context. Shortened %d old "
            "message(s) of the history; asking for a reply of up to %d tokens.",
            self._endpoint_label(),
            context,
            compacted,
            cap,
        )
        kwargs[self._token_param] = cap
        return True

    def _compaction_steps(self) -> list[tuple[int, Callable[[int], bool]]]:
        """The messages that may be shortened, in the order to shorten them."""
        kept = {0}
        users = [i for i, m in enumerate(self._messages) if m.get("role") == "user"]
        if users:
            kept.add(users[-1])
        assistants = [i for i, m in enumerate(self._messages) if m.get("role") == "assistant"]
        tail = assistants[-KEPT_EXCHANGES] if len(assistants) >= KEPT_EXCHANGES else 0
        free = [i for i in range(tail) if i not in kept]
        results = [i for i in free if self._messages[i].get("role") == "tool"]
        large = [i for i in results if len(self._messages[i].get("content") or "") >= LARGE_TOOL_RESULT_CHARS]
        small = [i for i in results if i not in large]
        calls = [
            i for i in free if self._messages[i].get("role") == "assistant" and self._messages[i].get("tool_calls")
        ]
        return [(i, self._stub_tool_result) for i in large + small] + [(i, self._shorten_tool_call) for i in calls]

    def _stub_tool_result(self, index: int) -> bool:
        message = self._messages[index]
        content = message.get("content") or ""
        if len(content) < MIN_COMPACTED_RESULT_CHARS:
            return False
        name = self._tool_name(message.get("tool_call_id"))
        message["content"] = f"[result of {name} omitted to fit the context: {len(content)} characters]"
        return True

    def _shorten_tool_call(self, index: int) -> bool:
        changed = False
        for call in self._messages[index].get("tool_calls") or []:
            function = call.get("function") or {}
            arguments = _json_string(function.get("arguments") or "{}")
            if len(arguments) <= MAX_KEPT_ARGUMENTS_CHARS:
                continue
            function["arguments"] = _shortened_arguments(function.get("name") or "tool", arguments)
            changed = True
        return changed

    def _tool_name(self, tool_call_id: str | None) -> str:
        for message in self._messages:
            for call in message.get("tool_calls") or []:
                if call.get("id") == tool_call_id:
                    return (call.get("function") or {}).get("name") or "a tool"
        return "a tool"

    def _request(self, kwargs: dict[str, Any]) -> Any:
        """Send one request, translating transport errors into hints."""
        try:
            return self.client.chat.completions.create(**kwargs)
        except openai.APIConnectionError as exc:
            # Also covers APITimeoutError, which the SDK derives from it.
            raise TransientEndpointError(
                connection_failure_report(
                    exc,
                    self._endpoint_label(),
                    verify_ssl=self._verify_ssl,
                    hints=[
                        "A gateway typically serves OpenAI models under "
                        "/openai/v1; Azure deployments need "
                        "--api-version instead.",
                        "If the endpoint uses a private CA, retry with " "--no-verify-ssl.",
                    ],
                )
            ) from exc
        except openai.AuthenticationError as exc:
            raise EndpointError(
                rejected_request_report(
                    exc,
                    self._endpoint_label(),
                    hints=[
                        "Check LLM_GATEWAY_KEY / REINVENT4_AGENT_API_KEY.",
                        "A gateway may require the 'user' header to be "
                        "your own account id for service-application "
                        f"keys; it is currently sent as "
                        f"'{_get_username()}'.",
                    ],
                )
            ) from exc
        except openai.NotFoundError as exc:
            raise EndpointError(
                rejected_request_report(
                    exc,
                    self._endpoint_label(),
                    hints=self._route_hints(),
                )
            ) from exc

    def _token_cap(self, max_tokens: int) -> int:
        """The token cap to send, floored for reasoning models.

        On a reasoning model the cap bounds hidden reasoning *and* the
        reply, so a value sized for a plain chat model can be spent
        entirely on reasoning — the turn then comes back empty, and the
        longer the conversation grows the more reliably it does.
        """
        if self._token_param != "max_completion_tokens":
            return max_tokens
        if max_tokens >= MIN_REASONING_TOKEN_CAP:
            return max_tokens
        logger.info(
            "Raising the token cap from %d to %d for %s: the cap also has "
            "to cover the model's hidden reasoning tokens.",
            max_tokens,
            MIN_REASONING_TOKEN_CAP,
            self.model,
        )
        return MIN_REASONING_TOKEN_CAP

    def _empty_response_report(
        self,
        finish_reason: str | None,
        kwargs: dict[str, Any],
        output_tokens: int,
        reasoning_tokens: int,
    ) -> str:
        """Explain a turn that carried neither text nor a tool call."""
        cap = kwargs.get(self._token_param)
        hints: list[str] = []
        if finish_reason == "length":
            hints.append(
                "The turn hit the token cap. On a reasoning model that cap "
                "covers the hidden reasoning as well as the reply, so raise "
                "it well above the reply length you expect: --max-tokens "
                "65536 (or REINVENT4_AGENT_MAX_TOKENS)."
            )
            hints.append(
                "Spend fewer tokens on reasoning with --reasoning-effort " "low, and shorten the history with /reset."
            )
        elif finish_reason == "content_filter":
            hints.append("The endpoint's content filter suppressed the reply; " "rephrase the request.")
        else:
            hints.append(
                "The endpoint accepted the request but returned no content. "
                "If it proxies the model, check whether it supports "
                f"tool/function calling for '{self.model}'."
            )
        return empty_response_report(
            self._endpoint_label(),
            model=self.model,
            stop_reason=finish_reason,
            token_cap=f"{self._token_param}={cap}",
            output_tokens=output_tokens,
            reasoning_tokens=reasoning_tokens,
            hints=hints,
        )

    def _swap_token_param(
        self,
        exc: openai.BadRequestError,
    ) -> tuple[str, str] | None:
        """The token parameter to retry with, or ``None`` to give up.

        Which models take ``max_tokens`` and which take
        ``max_completion_tokens`` is endpoint-specific, so trust the
        rejection over the model name and switch in whichever direction
        it asks for.
        """
        detail = str(exc)
        swaps = {
            "max_tokens": "max_completion_tokens",
            "max_completion_tokens": "max_tokens",
        }
        wanted = swaps[self._token_param]
        if wanted not in detail:
            return None
        logger.info(
            "%s rejects %s; retrying with %s",
            self.model,
            self._token_param,
            wanted,
        )
        old, self._token_param = self._token_param, wanted
        return old, wanted

    @staticmethod
    def _convert_tools(
        mcp_tools: list[dict[str, Any]],
    ) -> list[dict[str, Any]]:
        """MCP tool defs → OpenAI function-calling tool format."""
        return [
            {
                "type": "function",
                "function": {
                    "name": t["name"],
                    "description": t["description"],
                    "parameters": t["input_schema"],
                },
            }
            for t in mcp_tools
        ]


def _estimate_tokens(messages: list[dict[str, Any]], tools: Any) -> float:
    """A rough token count of a prompt, from its length."""
    return (len(json.dumps(messages)) + len(json.dumps(tools or []))) / CHARS_PER_TOKEN


def _shortened_arguments(name: str, arguments: str) -> str:
    """Tool-call arguments with long strings replaced, still a JSON object."""
    try:
        decoded = json.loads(arguments)
    except ValueError:
        decoded = None

    def shorten(value: Any) -> Any:
        if isinstance(value, str) and len(value) > MAX_KEPT_ARGUMENT_STRING_CHARS:
            return f"[{len(value)} characters omitted to fit the context]"
        if isinstance(value, dict):
            return {key: shorten(item) for key, item in value.items()}
        if isinstance(value, list):
            return [shorten(item) for item in value]
        return value

    if isinstance(decoded, dict):
        shortened = json.dumps(shorten(decoded))
        if len(shortened) <= MAX_KEPT_ARGUMENTS_CHARS:
            return shortened
    return json.dumps({"omitted": f"[arguments of {name} omitted to fit the context: {len(arguments)} characters]"})


def _is_reasoning_model(model: str) -> bool:
    """Whether ``model`` names a reasoning model (gpt-5, o-series)."""
    return bool(_REASONING_MODEL_RE.search(model))


def _reasoning_tokens(usage: Any) -> int:
    """Hidden reasoning tokens from a usage object, 0 if not reported."""
    details = getattr(usage, "completion_tokens_details", None)
    return getattr(details, "reasoning_tokens", 0) or 0


def _use_azure_route(
    base_url: str | None,
    gateway_key: str | None,
    api_version: str | None,
) -> bool:
    """Whether to address the endpoint as Azure deployments.

    An explicit ``api_version`` always selects it.  Otherwise it is
    implied by a gateway key (a gateway fronting Azure publishes OpenAI
    models as deployments) or by an Azure OpenAI hostname — unless the
    URL names the OpenAI-compatible route, which wins.
    """
    if api_version:
        return True
    parts = urlsplit(base_url or "")
    if _GATEWAY_OPENAI_PATH in parts.path:
        return False
    return bool(gateway_key) or (parts.hostname or "").endswith(_AZURE_HOST_SUFFIX)


def _deployment_url(base_url: str, model: str) -> str:
    """Build the Azure deployments URL for a single deployment."""
    url = base_url.rstrip("/")
    if _DEPLOYMENTS_PATH.rstrip("/") in url:
        return url
    return f"{url}{_DEPLOYMENTS_PATH}{model}"


def _has_text_tool_call(content: str | None) -> bool:
    """Whether a reply looks like it carries a tool call the server missed.

    Three layouts are recognised: Mistral's ``[TOOL_CALLS]`` block, the
    ``<tool_call>`` tags of the Hermes template, and the bare JSON object
    Llama 3.3 writes.
    """
    if not content:
        return False
    if _MISTRAL_BOT_TOKEN in content or "<tool_call>" in content.lower():
        return True
    return _looks_like_bare_tool_call(content)


def _looks_like_bare_tool_call(content: str) -> bool:
    """Whether a reply is a JSON tool call with nothing around it.

    Kept narrow: the reply has to name a tool and carry its arguments, or
    ordinary JSON in an answer would be run as a call.
    """
    stripped = content.lstrip()
    if not stripped.startswith(("{", "[")):
        return False
    head = stripped[:400]
    return '"name"' in head and ('"arguments"' in head or '"parameters"' in head)


def _recover_text_tool_calls(content: str, *, truncated: bool = False) -> tuple[list[ToolCall], str | None]:
    """Tool calls a server left in message text, plus the prose around them.

    A server whose tool-call parser fails returns the model's raw
    ``[TOOL_CALLS]`` block as content, so the turn arrives with no
    structured calls and the agent has nothing to run.  The call itself
    is well formed in that text, so read it instead of dropping the turn.
    Both Mistral layouts are accepted::

        [TOOL_CALLS]name{"arg": 1}          # tokenizer v11+
        [TOOL_CALLS][{"name": ..., "arguments": {...}}]   # earlier

    Without ``[TOOL_CALLS]``, Hermes ``<tool_call>`` blocks and then a bare
    JSON call are read.

    A Hermes or bare JSON call with unbalanced brackets is repaired (see
    :func:`_repair_brackets`), unless ``truncated`` says the reply hit the
    token cap.  A reply in which a repaired call names a tool outside
    :data:`TOOLS_RUN_AFTER_REPAIR` gives no calls.

    Returns no calls when nothing parses, leaving the text untouched.
    """
    prose, marker, rest = content.partition(_MISTRAL_BOT_TOKEN)
    if not marker:
        try:
            hermes, notes = _recover_hermes_tool_calls(content, repair=not truncated)
            if hermes:
                return hermes, notes
            return _recover_bare_tool_calls(content, repair=not truncated)
        except _RefusedRepairError:
            return [], content
    tool_calls: list[ToolCall] = []
    for chunk in rest.split(_MISTRAL_BOT_TOKEN):
        tool_calls.extend(_chunk_tool_calls(chunk))
    if not tool_calls:
        return [], content
    return tool_calls, prose.strip() or None


def _recover_bare_tool_calls(content: str, *, repair: bool = True) -> tuple[list[ToolCall], str | None]:
    """A tool call written as plain JSON, with no marker around it.

    Llama 3.3 writes a call as ``{"type": "function", "name": ...,
    "parameters": {...}}`` when the server's parser does not convert it.  A
    list of such objects is also accepted.  Anything that does not decode,
    such as a call cut off in the middle, is left as text.
    """
    if not _looks_like_bare_tool_call(content):
        return [], content

    tool_calls = _tool_calls_from_json(content)
    if not tool_calls and repair:
        tool_calls = _repaired_tool_calls(content)
    if not tool_calls:
        return [], content
    return tool_calls, None


def _recover_hermes_tool_calls(content: str, *, repair: bool = True) -> tuple[list[ToolCall], str | None]:
    """Tool calls a Hermes-template model left between ``<tool_call>`` tags.

    Several calls in one reply are read in order.  A block that does not
    parse is skipped, and when nothing parses the text is returned
    untouched so the caller can show it as-is.
    """
    tool_calls: list[ToolCall] = []
    for body in _HERMES_TOOL_CALL_RE.findall(content):
        call = _entry_tool_call(_decode_json_prefix(body))
        if call is None and repair:
            repaired = _repaired_tool_calls(body)
            call = repaired[0] if len(repaired) == 1 else None
        if call is not None:
            tool_calls.append(call)

    if not tool_calls:
        return [], content
    return tool_calls, _HERMES_TOOL_CALL_RE.sub("", content).strip() or None


def _tool_calls_from_json(text: str) -> list[ToolCall]:
    """The calls in a JSON call object, or a list of them, at the start of ``text``."""
    decoded = _decode_json_prefix(text)
    if decoded is None:
        return []
    entries = decoded if isinstance(decoded, list) else [decoded]
    return [call for entry in entries if (call := _entry_tool_call(entry)) is not None]


def _repaired_tool_calls(text: str) -> list[ToolCall]:
    """The calls in ``text`` once its brackets are balanced, else none.

    Raises :class:`_RefusedRepairError` when a call names a tool outside
    :data:`TOOLS_RUN_AFTER_REPAIR`.
    """
    repaired = _repair_brackets(text)
    if repaired is None:
        return []
    tool_calls = _tool_calls_from_json(repaired)
    refused = sorted({call.name for call in tool_calls} - TOOLS_RUN_AFTER_REPAIR)
    if refused:
        logger.warning(
            "Not running a tool call written as text whose brackets do not balance: %s",
            ", ".join(refused),
        )
        raise _RefusedRepairError
    if tool_calls:
        logger.warning(
            "Repaired the brackets of %d tool call(s) written as text: %s",
            len(tool_calls),
            ", ".join(call.name for call in tool_calls),
        )
    return tool_calls


def _repair_brackets(text: str) -> str | None:
    """``text`` with its JSON brackets balanced, or None when that cannot help.

    Only closers are changed: a closer that does not match the innermost
    open bracket is dropped, and the closers still missing are added at the
    end.  Quotes, commas and the like are not touched.  The text must end
    with a closer, so a reply cut off in a value or a string is not
    completed into a call, and the outermost bracket must close at the end,
    or the repair has put keys at the wrong level.
    """
    stripped = text.strip()
    if not stripped.startswith(("{", "[")) or not stripped.endswith(("}", "]")):
        return None
    opener_of = {"}": "{", "]": "["}
    closer_of = {"{": "}", "[": "]"}
    out: list[str] = []
    stack: list[str] = []
    in_string = escaped = changed = False
    for index, char in enumerate(stripped):
        if in_string:
            out.append(char)
            if escaped:
                escaped = False
            elif char == "\\":
                escaped = True
            elif char == '"':
                in_string = False
            continue
        if char == '"':
            in_string = True
        elif char in closer_of:
            stack.append(char)
        elif char in opener_of:
            if not stack or stack[-1] != opener_of[char]:
                changed = True
                continue
            stack.pop()
            if not stack and index + 1 < len(stripped):
                # The outermost bracket closed before the end: a stray closer
                # closed the wrong level, so later keys would land elsewhere.
                return None
        out.append(char)
    if in_string:
        return None
    if stack:
        changed = True
        out.extend(closer_of[opener] for opener in reversed(stack))
    return "".join(out) if changed else None


def _text_tool_call_error(content: str) -> str:
    """Why the JSON of a tool call written as text does not decode."""
    match = _HERMES_TOOL_CALL_RE.search(content)
    if match is not None:
        body = match.group(1)
    else:
        _, _, after = content.partition(_MISTRAL_BOT_TOKEN)
        body = after or content
        starts = [i for i in (body.find("{"), body.find("[")) if i >= 0]
        body = body[min(starts) :] if starts else body
    try:
        json.JSONDecoder().raw_decode(body.strip())
    except json.JSONDecodeError as exc:
        return f"{exc.msg} at character {exc.pos}"
    return "the call does not name a tool with an object of arguments"


def _chunk_tool_calls(chunk: str) -> list[ToolCall]:
    """Tool calls from one ``[TOOL_CALLS]``-delimited chunk of text."""
    decoded = _decode_json_prefix(chunk)
    if decoded is not None:
        entries = decoded if isinstance(decoded, list) else [decoded]
        return [call for entry in entries if (call := _entry_tool_call(entry)) is not None]

    name, brace, arguments = chunk.partition("{")
    if not brace:
        return []
    name = name.replace(_MISTRAL_ARGS_TOKEN, "").strip()
    decoded = _decode_json_prefix(brace + arguments)
    if not name or not isinstance(decoded, dict):
        return []
    return [ToolCall(id=_tool_call_id(), name=name, arguments=decoded)]


def _entry_tool_call(entry: Any) -> ToolCall | None:
    """One ``{"name": ..., "arguments": ...}`` entry as a tool call.

    ``parameters`` is accepted for ``arguments``: Llama 3.3 uses that name.
    """
    if not isinstance(entry, dict):
        return None
    name = entry.get("name")
    arguments = entry.get("arguments")
    if arguments is None:
        arguments = entry.get("parameters")
    if isinstance(arguments, str):
        arguments = _decode_json_prefix(arguments)
    if not isinstance(name, str) or not name or not isinstance(arguments, dict):
        return None
    return ToolCall(id=_tool_call_id(), name=name, arguments=arguments)


def _decode_json_prefix(text: str) -> Any | None:
    """The JSON object or array ``text`` starts with, else ``None``.

    Decoding only the prefix keeps whatever follows the arguments — a
    second call, a trailing sentence — from failing the parse.
    """
    stripped = text.lstrip()
    if not stripped.startswith(("{", "[")):
        return None
    try:
        value, _ = json.JSONDecoder().raw_decode(stripped)
    except json.JSONDecodeError:
        return None
    return value


def _tool_call_id() -> str:
    """An id for a recovered call, in the shape Mistral requires."""
    return uuid.uuid4().hex[:_MISTRAL_TOOL_CALL_ID_LEN]


def _recovered_message_dict(
    text: str | None,
    tool_calls: list[ToolCall],
    reasoning: str | None = None,
) -> dict[str, Any]:
    """History entry for tool calls recovered from message text.

    The raw ``[TOOL_CALLS]`` text is replaced by the structured calls:
    sending it back as content would have the model read its own
    unparsed output as conversation.
    """
    d: dict[str, Any] = {
        "role": "assistant",
        "content": text,
        "tool_calls": [
            {
                "id": tc.id,
                "type": "function",
                "function": {
                    "name": tc.name,
                    "arguments": json.dumps(tc.arguments),
                },
            }
            for tc in tool_calls
        ],
    }
    if reasoning:
        d["reasoning_content"] = reasoning
    return d


def _parse_tool_arguments(raw: Any) -> dict[str, Any]:
    """Decode tool-call arguments from a string or an already-parsed object."""
    if isinstance(raw, dict):
        return raw
    if raw is None:
        return {}
    if not isinstance(raw, str):
        raw = json.dumps(raw)
    try:
        parsed = json.loads(raw)
    except json.JSONDecodeError:
        logger.warning("Malformed tool-call arguments: %r", raw)
        return {}
    if isinstance(parsed, dict):
        return parsed
    logger.warning("Tool-call arguments were JSON %s, not an object", type(parsed).__name__)
    return {}


def _json_string(value: Any) -> str:
    """JSON object the OpenAI chat template expects as a string."""
    if isinstance(value, str):
        return value
    return json.dumps(value)


def _message_content_for_history(content: Any) -> str | None:
    """Coerce message content to a string.

    OpenAI-compatible servers (vLLM / AIM / DeepSeek) concatenate content
    into the chat template. A dict there raises
    ``can only concatenate str (not "dict") to str`` as HTTP 400.
    """
    if content is None:
        return None
    if isinstance(content, str):
        return content
    if isinstance(content, list):
        parts: list[str] = []
        for part in content:
            if isinstance(part, str):
                parts.append(part)
            elif isinstance(part, dict):
                text = part.get("text")
                if text is None:
                    continue
                parts.append(text if isinstance(text, str) else json.dumps(text))
        return "".join(parts) or None
    if isinstance(content, dict):
        text = content.get("text")
        if isinstance(text, str):
            return text
        return json.dumps(content)
    return str(content)


def _history_message(
    message: dict[str, Any],
    *,
    quote_tool_arguments: bool = False,
) -> dict[str, Any]:
    """Copy one history entry with string content and tool arguments.

    ``quote_tool_arguments`` encodes the arguments JSON as a JSON string,
    so an endpoint that decodes them before rendering its chat template
    (see :data:`_TEMPLATE_CONCAT_RE`) is left with a string to render.
    """
    out = dict(message)
    if "content" in out:
        out["content"] = _message_content_for_history(out["content"])
    tool_calls = out.get("tool_calls")
    if tool_calls:
        coerced: list[dict[str, Any]] = []
        for tc in tool_calls:
            entry = dict(tc)
            function = dict(entry.get("function") or {})
            if "arguments" in function:
                arguments = _json_string(function["arguments"])
                function["arguments"] = json.dumps(arguments) if quote_tool_arguments else arguments
            entry["function"] = function
            coerced.append(entry)
        out["tool_calls"] = coerced
    return out


def _message_to_dict(message: ChatCompletionMessage) -> dict[str, Any]:
    """Convert an SDK message object to a plain dict for the history."""
    d: dict[str, Any] = {
        "role": message.role,
        "content": _message_content_for_history(message.content),
    }
    if message.tool_calls:
        d["tool_calls"] = [
            {
                "id": tc.id,
                "type": "function",
                "function": {
                    "name": tc.function.name,
                    "arguments": _json_string(tc.function.arguments),
                },
            }
            for tc in message.tool_calls
        ]
    reasoning = _reasoning_text(message)
    if reasoning:
        # Chat templates with preserved thinking (Qwen3.x) read it back from here.
        d["reasoning_content"] = reasoning
    return d


def _reasoning_text(message: ChatCompletionMessage) -> str | None:
    """Visible reasoning from an OpenAI-compatible server, if it sent any.

    vLLM and SGLang return it outside the OpenAI schema, as ``reasoning``
    or ``reasoning_content``; api.openai.com never does.
    """
    extra = getattr(message, "model_extra", None) or {}
    text = extra.get("reasoning") or extra.get("reasoning_content")
    if not isinstance(text, str):
        return None
    return text.strip() or None


def _get_username() -> str:
    """Get the current username, safe for non-interactive environments."""
    import getpass

    try:
        return getpass.getuser()
    except Exception:
        return os.environ.get("USER", "unknown")
