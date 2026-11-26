# Copyright © Advanced Micro Devices, Inc., or its affiliates.
#
# SPDX-License-Identifier: MIT

from unittest.mock import AsyncMock, MagicMock, patch

from app.orchestrator_client import AnalyzeResult
from app.runner import RunSummary
from app.wiring import run_evaluation_from_config


async def test_run_evaluation_from_config_wires_real_components(monkeypatch):
    monkeypatch.setattr("app.wiring.settings.rubric_path", "/dev/null")

    fake_dataset = MagicMock()
    fake_langfuse_client = MagicMock()
    fake_langfuse_client.get_dataset.return_value = fake_dataset

    with (
        patch("app.wiring.LangfuseRunClient", return_value=fake_langfuse_client),
        patch("app.wiring.OrchestratorClient", autospec=True) as mock_orch_cls,
        patch("app.wiring.RubricJudge", autospec=True) as mock_rubric_cls,
        patch("app.wiring.DdxPrecisionScorer") as mock_ddx_cls,
        patch("app.wiring.InsufficientDegradationScorer") as mock_degradation_cls,
        patch("app.wiring.IntakeGateScorer") as mock_intake_cls,
        patch("app.wiring._load_rubric", return_value={"ddx_axes": {}}),
        patch(
            "app.wiring.run_evaluation",
            new=AsyncMock(
                return_value=RunSummary(
                    run_name="run-1", total_items=1, succeeded=1, failed=0, dataset_run_url="https://example/run-1"
                )
            ),
        ) as mock_run,
    ):
        mock_orch_cls.return_value.analyze = AsyncMock(return_value=AnalyzeResult(diagnoses=[], raw={}))

        summary = await run_evaluation_from_config(dataset_name="ddx-benchmark", run_name="run-1")

    assert summary.succeeded == 1
    assert summary.dataset_run_url == "https://example/run-1"
    fake_langfuse_client.get_dataset.assert_called_once_with("ddx-benchmark")
    mock_run.assert_awaited_once()
    assert mock_run.call_args.args[0] is fake_dataset

    # Exactly one RubricJudge is constructed for the whole run...
    mock_rubric_cls.assert_called_once()
    shared_judge = mock_rubric_cls.return_value

    # ...and that SAME instance -- not two separately-constructed judges -- is
    # handed to both scorers that need it.
    assert mock_ddx_cls.call_args.kwargs["judge"] is shared_judge
    assert mock_degradation_cls.call_args.kwargs["judge"] is shared_judge

    # Both HTTP-backed clients are actually awaited-closed in the `finally` block,
    # not just closed "on paper".
    mock_orch_cls.return_value.close.assert_awaited_once()
    mock_rubric_cls.return_value.close.assert_awaited_once()

    # The Langfuse SDK client is flushed (not shut down -- LangfuseResourceManager
    # is a process-wide singleton keyed by public_key, so calling .shutdown()
    # here would permanently kill data export for every later run in this process).
    fake_langfuse_client.flush.assert_called_once()

    # IntakeGateScorer takes no judge -- constructed with no arguments.
    mock_intake_cls.assert_called_once_with()

    # And its instance is actually included in the scorers list run_evaluation receives.
    scorers_arg = mock_run.call_args.args[2]
    assert mock_intake_cls.return_value in scorers_arg


async def test_run_evaluation_from_config_rewrites_dataset_run_url_to_public_host(monkeypatch):
    # The SDK builds dataset_run_url from langfuse_host, which is the internal
    # Docker hostname (e.g. http://langfuse-web:3000) the evaluator needs to
    # actually reach the API -- not something a human outside the Docker
    # network can click. When langfuse_public_url is configured, the internal
    # prefix must be swapped for it before the summary is returned.
    monkeypatch.setattr("app.wiring.settings.rubric_path", "/dev/null")
    monkeypatch.setattr("app.wiring.settings.langfuse_host", "http://langfuse-web:3000")
    monkeypatch.setattr("app.wiring.settings.langfuse_public_url", "https://langfuse.example.com")

    fake_dataset = MagicMock()
    fake_langfuse_client = MagicMock()
    fake_langfuse_client.get_dataset.return_value = fake_dataset

    with (
        patch("app.wiring.LangfuseRunClient", return_value=fake_langfuse_client),
        patch("app.wiring.OrchestratorClient", autospec=True),
        patch("app.wiring.RubricJudge", autospec=True),
        patch("app.wiring.DdxPrecisionScorer"),
        patch("app.wiring.InsufficientDegradationScorer"),
        patch("app.wiring.IntakeGateScorer"),
        patch("app.wiring._load_rubric", return_value={"ddx_axes": {}}),
        patch(
            "app.wiring.run_evaluation",
            new=AsyncMock(
                return_value=RunSummary(
                    run_name="run-1",
                    total_items=1,
                    succeeded=1,
                    failed=0,
                    dataset_run_url="http://langfuse-web:3000/project/abc/datasets/def/runs/xyz",
                )
            ),
        ),
    ):
        summary = await run_evaluation_from_config(dataset_name="ddx-benchmark", run_name="run-1")

    assert summary.dataset_run_url == "https://langfuse.example.com/project/abc/datasets/def/runs/xyz"


async def test_run_evaluation_from_config_leaves_dataset_run_url_untouched_when_no_public_url_configured(monkeypatch):
    monkeypatch.setattr("app.wiring.settings.rubric_path", "/dev/null")
    monkeypatch.setattr("app.wiring.settings.langfuse_host", "http://langfuse-web:3000")
    monkeypatch.setattr("app.wiring.settings.langfuse_public_url", "")

    fake_dataset = MagicMock()
    fake_langfuse_client = MagicMock()
    fake_langfuse_client.get_dataset.return_value = fake_dataset

    internal_url = "http://langfuse-web:3000/project/abc/datasets/def/runs/xyz"
    with (
        patch("app.wiring.LangfuseRunClient", return_value=fake_langfuse_client),
        patch("app.wiring.OrchestratorClient", autospec=True),
        patch("app.wiring.RubricJudge", autospec=True),
        patch("app.wiring.DdxPrecisionScorer"),
        patch("app.wiring.InsufficientDegradationScorer"),
        patch("app.wiring.IntakeGateScorer"),
        patch("app.wiring._load_rubric", return_value={"ddx_axes": {}}),
        patch(
            "app.wiring.run_evaluation",
            new=AsyncMock(
                return_value=RunSummary(
                    run_name="run-1",
                    total_items=1,
                    succeeded=1,
                    failed=0,
                    dataset_run_url=internal_url,
                )
            ),
        ),
    ):
        summary = await run_evaluation_from_config(dataset_name="ddx-benchmark", run_name="run-1")

    assert summary.dataset_run_url == internal_url


async def test_run_evaluation_from_config_still_flushes_when_orchestrator_close_raises_runtime_error(monkeypatch):
    # run_evaluation() drives task/evaluator closures via
    # asyncio.to_thread(dataset.run_experiment, ...), which runs them on its
    # own temporary event loop -- so orchestrator.close() (whose httpx client
    # made calls on that now-dead loop) always raises a RuntimeError in real
    # usage. The exact message varies by event-loop backend: plain asyncio
    # says "Event loop is closed"; uvicorn[standard]'s uvloop says something
    # else entirely ("unable to perform operation on <TCPTransport ...>; the
    # handler is closed") for the identical situation. This test uses a
    # made-up message deliberately, to prove the catch is by exception type,
    # not by matching specific wording that would miss another backend's
    # phrasing.
    #
    # Without isolating each cleanup step, this exception would abort the
    # `finally` block before judge.close()/langfuse.flush() ever run, so no
    # run's results would reach Langfuse.
    monkeypatch.setattr("app.wiring.settings.rubric_path", "/dev/null")

    fake_dataset = MagicMock()
    fake_langfuse_client = MagicMock()
    fake_langfuse_client.get_dataset.return_value = fake_dataset

    with (
        patch("app.wiring.LangfuseRunClient", return_value=fake_langfuse_client),
        patch("app.wiring.OrchestratorClient", autospec=True) as mock_orch_cls,
        patch("app.wiring.RubricJudge", autospec=True) as mock_rubric_cls,
        patch("app.wiring.DdxPrecisionScorer"),
        patch("app.wiring.InsufficientDegradationScorer"),
        patch("app.wiring.IntakeGateScorer"),
        patch("app.wiring._load_rubric", return_value={"ddx_axes": {}}),
        patch(
            "app.wiring.run_evaluation",
            new=AsyncMock(
                return_value=RunSummary(
                    run_name="run-1", total_items=1, succeeded=1, failed=0, dataset_run_url="https://example/run-1"
                )
            ),
        ),
    ):
        mock_orch_cls.return_value.close = AsyncMock(
            side_effect=RuntimeError("unable to perform operation on <TCPTransport closed=True>; the handler is closed")
        )

        summary = await run_evaluation_from_config(dataset_name="ddx-benchmark", run_name="run-1")

    assert summary.succeeded == 1
    mock_orch_cls.return_value.close.assert_awaited_once()
    # judge.close() and langfuse.flush() still ran despite orchestrator.close() raising.
    mock_rubric_cls.return_value.close.assert_awaited_once()
    fake_langfuse_client.flush.assert_called_once()


async def test_run_evaluation_from_config_reraises_non_runtime_error_close_failures(monkeypatch):
    # The catch is scoped to RuntimeError specifically (the category every
    # known cross-loop-close variant falls under) -- a completely
    # different exception type from close() must not be silently hidden.
    monkeypatch.setattr("app.wiring.settings.rubric_path", "/dev/null")

    fake_dataset = MagicMock()
    fake_langfuse_client = MagicMock()
    fake_langfuse_client.get_dataset.return_value = fake_dataset

    with (
        patch("app.wiring.LangfuseRunClient", return_value=fake_langfuse_client),
        patch("app.wiring.OrchestratorClient", autospec=True) as mock_orch_cls,
        patch("app.wiring.RubricJudge", autospec=True),
        patch("app.wiring.DdxPrecisionScorer"),
        patch("app.wiring.InsufficientDegradationScorer"),
        patch("app.wiring.IntakeGateScorer"),
        patch("app.wiring._load_rubric", return_value={"ddx_axes": {}}),
        patch(
            "app.wiring.run_evaluation",
            new=AsyncMock(
                return_value=RunSummary(
                    run_name="run-1", total_items=1, succeeded=1, failed=0, dataset_run_url="https://example/run-1"
                )
            ),
        ),
    ):
        mock_orch_cls.return_value.close = AsyncMock(side_effect=ValueError("not a cross-loop issue"))

        try:
            await run_evaluation_from_config(dataset_name="ddx-benchmark", run_name="run-1")
            raised = False
        except ValueError as exc:
            raised = "not a cross-loop issue" in str(exc)

    assert raised
