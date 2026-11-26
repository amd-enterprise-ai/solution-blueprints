# Copyright © Advanced Micro Devices, Inc., or its affiliates.
#
# SPDX-License-Identifier: MIT

import json
import logging

from analysis import get_llm
from fsi_prompts import CHAT_SYSTEM_PROMPT
from observability import timed_operation, token_count

LOGGER = logging.getLogger("financial_stock_intelligence.chat")


def context_summary(context):
    if not context:
        return "No completed analysis is available. Run an analysis to enable financial chat."
    symbols = ", ".join(context.get("symbols", []))
    return (
        f"Active context: {symbols} | {context.get('start_date')} to {context.get('end_date')} | "
        f"{context.get('investor_type')} investor"
    )


def _context_prompt(context):
    return json.dumps(context, ensure_ascii=True, default=str)


def chat_reply(message, history, context):
    history = list(history or [])
    if not message or not message.strip():
        yield "", history
        return
    if not context:
        history.extend(
            [
                {"role": "user", "content": message},
                {"role": "assistant", "content": "Run a stock analysis first so I have financial context to discuss."},
            ]
        )
        yield "", history
        return

    user_message = message.strip()
    history.append({"role": "user", "content": user_message})
    assistant_message = {"role": "assistant", "content": ""}
    history.append(assistant_message)
    prompt = (
        f"{CHAT_SYSTEM_PROMPT}\n\n"
        f"{context_summary(context)}\n"
        f"Supplied analysis context:\n{_context_prompt(context)}\n\n"
        f"Conversation:\n{json.dumps(history[:-1], ensure_ascii=True)}\n\n"
        f"User question:\n{user_message}"
    )
    content = ""
    last_chunk = None
    try:
        with timed_operation("model_chat"):
            for chunk in get_llm().stream(prompt):
                last_chunk = chunk
                chunk_content = getattr(chunk, "content", chunk)
                if isinstance(chunk_content, list):
                    chunk_content = "".join(
                        item.get("text", "") if isinstance(item, dict) else str(item) for item in chunk_content
                    )
                content += str(chunk_content)
                assistant_message["content"] = content
                yield "", history
        LOGGER.info("model_chat_tokens token_count=%d", token_count(last_chunk) if last_chunk else 0)
    except Exception:
        LOGGER.exception("model_chat_failed")
        assistant_message["content"] = (
            "The chat response could not be generated. Confirm that the language model is ready and try again."
        )
        yield "", history


def clear_chat():
    return [], ""
