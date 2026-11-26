# Copyright © Advanced Micro Devices, Inc., or its affiliates.
#
# SPDX-License-Identifier: MIT

import asyncio
from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock

from app.orchestrator_client import AnalyzeResult, IntakeGateInfo, OrchestratorError, PredictedDiagnosis
from app.runner import RunConfig, RunSummary, TaskOutput, _build_evaluator, _build_task, run_evaluation
from app.scoring.base import CaseInput, CaseRecord, EvalTargets, ScoreResult, Sufficiency
from app.scoring.intake_gate import IntakeGateScorer


def _make_case_dict(case_id: str = "0001") -> dict:
    case = CaseRecord(
        id=case_id,
        input=CaseInput(text="note text", specialty=None, case_tag=None),
        sufficiency=Sufficiency(sufficient=True, soap_quality=4, rationale=None),
        ddx=None,
        eval_targets=EvalTargets(sufficiency_classification=True, ddx_precision=False, insufficient_degradation=False),
    )
    return case.model_dump()


class _AlwaysApplies:
    name = "fake_metric"

    def applies_to(self, case):
        return True

    async def score(self, case, output):
        return [ScoreResult(metric="fake_metric", value=True)]


class _NeverApplies:
    name = "never_metric"

    def applies_to(self, case):
        return False

    async def score(self, case, output):
        raise AssertionError("score() must not be called when applies_to() is False")


async def test_build_task_returns_ok_output_on_success():
    orchestrator = AsyncMock()
    orchestrator.analyze.return_value = AnalyzeResult(
        diagnoses=[PredictedDiagnosis(name="Lyme disease", cui="23502006", confidence=0.9)], raw={}
    )
    task = _build_task(orchestrator)
    item = SimpleNamespace(input=_make_case_dict())

    output = await task(item=item)

    assert output.status == "ok"
    assert output.error is None
    assert output.diagnoses[0].name == "Lyme disease"
    orchestrator.analyze.assert_awaited_once_with("note text")


async def test_build_task_returns_error_output_on_orchestrator_failure():
    orchestrator = AsyncMock()
    orchestrator.analyze.side_effect = OrchestratorError("boom")
    task = _build_task(orchestrator)
    item = SimpleNamespace(input=_make_case_dict())

    output = await task(item=item)

    assert output.status == "error"
    assert output.error == "boom"
    assert output.diagnoses == []


async def test_build_evaluator_skips_when_scorer_does_not_apply():
    evaluator = _build_evaluator(_NeverApplies())
    result = await evaluator(
        input=_make_case_dict(),
        output=TaskOutput(status="ok", diagnoses=[]),
        expected_output=None,
        metadata=None,
    )
    assert result == []


async def test_build_evaluator_emits_error_evaluation_when_task_failed():
    evaluator = _build_evaluator(_AlwaysApplies())
    result = await evaluator(
        input=_make_case_dict(),
        output=TaskOutput(status="error", error="boom"),
        expected_output=None,
        metadata=None,
    )
    assert result == [{"name": "fake_metric_error", "value": False, "comment": "boom"}]


async def test_build_evaluator_scores_successful_output():
    evaluator = _build_evaluator(_AlwaysApplies())
    result = await evaluator(
        input=_make_case_dict(),
        output=TaskOutput(status="ok", diagnoses=[]),
        expected_output=None,
        metadata=None,
    )
    assert result == [{"name": "fake_metric", "value": True, "comment": None}]


async def test_run_evaluation_calls_run_experiment_with_expected_arguments_and_builds_summary():
    orchestrator = AsyncMock()
    config = RunConfig(dataset_name="ddx-benchmark", run_name="run-1", concurrency=7)
    scorers = [_AlwaysApplies()]

    fake_item_results = [
        SimpleNamespace(output=TaskOutput(status="ok", diagnoses=[])),
        SimpleNamespace(output=TaskOutput(status="error", error="boom")),
    ]
    fake_result = SimpleNamespace(item_results=fake_item_results, dataset_run_url="https://example/run-1")
    dataset = MagicMock()
    dataset.run_experiment.return_value = fake_result

    summary = await run_evaluation(dataset, config, scorers, orchestrator)

    assert isinstance(summary, RunSummary)
    assert summary.run_name == "run-1"
    assert summary.total_items == 2
    assert summary.succeeded == 1
    assert summary.failed == 1
    assert summary.dataset_run_url == "https://example/run-1"

    dataset.run_experiment.assert_called_once()
    call_kwargs = dataset.run_experiment.call_args.kwargs
    assert call_kwargs["name"] == "run-1"
    assert call_kwargs["run_name"] == "run-1"
    assert callable(call_kwargs["task"])
    assert len(call_kwargs["evaluators"]) == 1
    assert call_kwargs["max_concurrency"] == 7


async def test_run_evaluation_end_to_end_drives_real_task_and_evaluator_closures():
    """Unlike the other run_evaluation test above (whose `dataset.run_experiment`
    is a bare MagicMock that never actually calls the `task=`/`evaluators=` it's
    given), this fake `run_experiment` actually awaits the real `_build_task`/
    `_build_evaluator` closures per item, the way the real langfuse SDK does --
    so it catches failures that only show up when the closures are driven
    together, such as a `scorer.score()` exception escaping `_evaluator`
    instead of being caught and reported, or a bad `item.input` raising out of
    `_task` instead of producing a `status="error"` TaskOutput."""

    async def analyze(text: str):
        if text == "fails":
            raise OrchestratorError("orchestrator boom")
        if text == "rejected":
            return AnalyzeResult(
                diagnoses=[], intake_gate=IntakeGateInfo(verdict="off_topic", reason="Not a clinical case."), raw={}
            )
        return AnalyzeResult(diagnoses=[PredictedDiagnosis(name="Flu", cui=None, confidence=0.8)], raw={})

    orchestrator = AsyncMock()
    orchestrator.analyze.side_effect = analyze

    config = RunConfig(dataset_name="ddx-benchmark", run_name="run-2", concurrency=2)
    scorers = [_AlwaysApplies(), IntakeGateScorer()]

    ok_case = _make_case_dict("0001")
    failing_case = _make_case_dict("0002")
    failing_case["input"]["text"] = "fails"
    rejected_case = _make_case_dict("0003")
    rejected_case["input"]["text"] = "rejected"
    items = [SimpleNamespace(input=ok_case), SimpleNamespace(input=failing_case), SimpleNamespace(input=rejected_case)]

    captured_results = []

    def fake_run_experiment(*, name, run_name, task, evaluators, max_concurrency):
        async def run_all():
            item_results = []
            for item in items:
                output = await task(item=item)
                evaluations = []
                for ev in evaluators:
                    evaluations.extend(await ev(input=item.input, output=output, expected_output=None, metadata=None))
                item_results.append(SimpleNamespace(output=output, evaluations=evaluations))
            captured_results.extend(item_results)
            return item_results

        item_results = asyncio.run(run_all())
        return SimpleNamespace(item_results=item_results, dataset_run_url="https://example/run-2")

    dataset = MagicMock()
    dataset.run_experiment.side_effect = fake_run_experiment

    summary = await run_evaluation(dataset, config, scorers, orchestrator)

    assert summary.total_items == 3
    assert summary.succeeded == 2  # 0001 (analyzed ok) and 0003 (gate-rejected, still status="ok")
    assert summary.failed == 1  # 0002 (orchestrator raised)

    # Verify intake_gate genuinely reached IntakeGateScorer through the REAL _task/_evaluator
    # closures the way the actual langfuse SDK drives them -- not just each function tested in
    # isolation.
    rejected_result = captured_results[2]
    assert rejected_result.output.intake_gate is not None
    assert {
        "name": "intake_gate_rejected",
        "value": True,
        "comment": "verdict=off_topic reason=Not a clinical case.",
    } in rejected_result.evaluations


async def test_build_task_threads_intake_gate_into_output():
    orchestrator = AsyncMock()
    orchestrator.analyze.return_value = AnalyzeResult(
        diagnoses=[], intake_gate=IntakeGateInfo(verdict="off_topic", reason="Not a clinical case."), raw={}
    )
    task = _build_task(orchestrator)
    item = SimpleNamespace(input=_make_case_dict())

    output = await task(item=item)

    assert output.status == "ok"
    assert output.intake_gate is not None
    assert output.intake_gate.verdict == "off_topic"


async def test_build_task_leaves_intake_gate_none_when_absent():
    orchestrator = AsyncMock()
    orchestrator.analyze.return_value = AnalyzeResult(diagnoses=[], raw={})
    task = _build_task(orchestrator)
    item = SimpleNamespace(input=_make_case_dict())

    output = await task(item=item)

    assert output.intake_gate is None


async def test_build_evaluator_passes_intake_gate_through_to_scorer():
    captured = {}

    class _CapturesOutput:
        name = "captures_output"

        def applies_to(self, case):
            return True

        async def score(self, case, output):
            captured["intake_gate"] = output.intake_gate
            return [ScoreResult(metric="captures_output", value=True)]

    evaluator = _build_evaluator(_CapturesOutput())
    gate_info = IntakeGateInfo(verdict="insufficient", reason="Too sparse.")

    await evaluator(
        input=_make_case_dict(),
        output=TaskOutput(status="ok", diagnoses=[], intake_gate=gate_info),
        expected_output=None,
        metadata=None,
    )

    assert captured["intake_gate"] == gate_info
