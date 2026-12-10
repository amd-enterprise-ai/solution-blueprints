# Copyright © Advanced Micro Devices, Inc., or its affiliates.
#
# SPDX-License-Identifier: MIT

"""Forced tool use in the Anthropic backend."""

from __future__ import annotations

from types import SimpleNamespace
from typing import Any

from reinvent4_agent.backends.anthropic_backend import AnthropicBackend

TOOLS = [{"name": "get_ttp", "description": "", "input_schema": {"type": "object"}}]


def _sent_kwargs(thinking_budget: int | None, force_tool_use: bool) -> dict[str, Any]:
    backend = AnthropicBackend(model="x", api_key="dummy", system_prompt="sp", thinking_budget=thinking_budget)
    sent: dict[str, Any] = {}

    def create(**kwargs: Any) -> Any:
        sent.update(kwargs)
        return SimpleNamespace(
            content=[SimpleNamespace(type="text", text="Done.")],
            stop_reason="end_turn",
            usage=SimpleNamespace(input_tokens=1, output_tokens=1),
        )

    backend.client = SimpleNamespace(messages=SimpleNamespace(create=create))  # type: ignore[assignment]
    backend.add_user_message("design")
    backend.complete(TOOLS, 100, force_tool_use=force_tool_use)
    return sent


def test_tool_choice_any_when_forced() -> None:
    assert _sent_kwargs(None, True)["tool_choice"] == {"type": "any"}


def test_tool_choice_automatic_when_not_forced() -> None:
    assert "tool_choice" not in _sent_kwargs(None, False)


def test_extended_thinking_keeps_automatic_tool_choice() -> None:
    sent = _sent_kwargs(1024, True)
    assert "thinking" in sent
    assert "tool_choice" not in sent
