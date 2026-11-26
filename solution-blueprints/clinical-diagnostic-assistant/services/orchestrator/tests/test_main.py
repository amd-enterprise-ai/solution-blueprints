# Copyright © Advanced Micro Devices, Inc., or its affiliates.
#
# SPDX-License-Identifier: MIT

from unittest.mock import AsyncMock, MagicMock, patch

import pytest


@pytest.mark.asyncio
async def test_pipeline_info_lists_intake_gate_as_step_zero():
    from app.main import pipeline_info

    info = await pipeline_info()

    assert info["stages"][0] == {"step": 0, "name": "intake_gate", "type": "llm", "service": "medgemma"}
    assert info["stages"][1] == {"step": 1, "name": "preprocess", "type": "deterministic", "service": "local"}
    assert len(info["stages"]) == 15


@pytest.mark.asyncio
async def test_pipeline_info_excludes_graph_steps_when_graph_disabled(monkeypatch):
    from app.config import settings
    from app.main import pipeline_info

    monkeypatch.setattr(settings, "graph_enabled", False)

    info = await pipeline_info()

    stage_names = [s["name"] for s in info["stages"]]
    assert "graph_context" not in stage_names
    assert "diagnosis_subgraph" not in stage_names
    assert len(info["stages"]) == 13


@pytest.mark.asyncio
async def test_pipeline_info_excludes_diagnosis_coding_when_medcat_disabled(monkeypatch):
    from app.config import settings
    from app.main import pipeline_info

    monkeypatch.setattr(settings, "medcat_enabled", False)

    info = await pipeline_info()

    assert "diagnosis_coding" not in [s["name"] for s in info["stages"]]
    assert len(info["stages"]) == 14


@pytest.mark.asyncio
async def test_sys_health_returns_the_configured_title(monkeypatch):
    from app.config import settings
    from app.main import sys_health

    monkeypatch.setattr(settings, "app_title", "Configured Title")

    with patch("app.main.httpx.AsyncClient", side_effect=Exception("offline")):
        health = await sys_health()

    assert health["title"] == "Configured Title"


async def test_analyze_applies_environment_override_when_header_present():
    from app.main import _run_with_optional_environment

    mock_cm = MagicMock()
    with (
        patch("app.main.propagate_attributes", return_value=mock_cm) as mock_propagate,
        patch("app.main._orchestrator") as mock_orch,
    ):
        mock_orch.run = AsyncMock(return_value="fake-response")

        result = await _run_with_optional_environment("some text", "evaluation")

        assert result == "fake-response"
        mock_propagate.assert_called_once_with(environment="evaluation", as_baggage=True)
        mock_cm.__enter__.assert_called_once()
        mock_cm.__exit__.assert_called_once()


async def test_analyze_skips_environment_override_when_header_absent():
    from app.main import _run_with_optional_environment

    with (
        patch("app.main.propagate_attributes") as mock_propagate,
        patch("app.main._orchestrator") as mock_orch,
    ):
        mock_orch.run = AsyncMock(return_value="fake-response")

        result = await _run_with_optional_environment("some text", None)

        assert result == "fake-response"
        mock_propagate.assert_not_called()


async def test_analyze_still_runs_pipeline_when_propagate_attributes_fails():
    from app.main import _run_with_optional_environment

    with (
        patch("app.main.propagate_attributes", side_effect=RuntimeError("boom")),
        patch("app.main._orchestrator") as mock_orch,
    ):
        mock_orch.run = AsyncMock(return_value="fake-response")

        result = await _run_with_optional_environment("some text", "evaluation")

        assert result == "fake-response"
        mock_orch.run.assert_awaited_once_with("some text")


async def test_analyze_propagates_pipeline_exception_and_still_exits_active_environment_scope():
    from app.main import _run_with_optional_environment

    mock_cm = MagicMock()
    with (
        patch("app.main.propagate_attributes", return_value=mock_cm),
        patch("app.main._orchestrator") as mock_orch,
    ):
        mock_orch.run = AsyncMock(side_effect=RuntimeError("pipeline boom"))

        with pytest.raises(RuntimeError, match="pipeline boom"):
            await _run_with_optional_environment("some text", "evaluation")

        mock_cm.__exit__.assert_called_once()
        mock_orch.run.assert_awaited_once()
