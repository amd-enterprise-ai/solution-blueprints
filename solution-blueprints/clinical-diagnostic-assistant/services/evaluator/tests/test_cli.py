# Copyright © Advanced Micro Devices, Inc., or its affiliates.
#
# SPDX-License-Identifier: MIT

from unittest.mock import AsyncMock, patch

from app.cli import _main
from app.runner import RunSummary


async def test_main_prints_summary_and_returns_zero_on_full_success(capsys):
    fake_summary = RunSummary(
        run_name="run-1", total_items=2, succeeded=2, failed=0, dataset_run_url="https://example/run-1"
    )
    with patch("app.cli.run_evaluation_from_config", new=AsyncMock(return_value=fake_summary)):
        exit_code = await _main("ddx-benchmark", "run-1", 5)

    assert exit_code == 0
    captured = capsys.readouterr()
    assert "2/2 succeeded" in captured.out
    assert "0 failed" in captured.out
    assert "https://example/run-1" in captured.out


async def test_main_returns_one_when_any_case_failed(capsys):
    fake_summary = RunSummary(run_name="run-1", total_items=2, succeeded=1, failed=1, dataset_run_url=None)
    with patch("app.cli.run_evaluation_from_config", new=AsyncMock(return_value=fake_summary)):
        exit_code = await _main("ddx-benchmark", "run-1", 5)

    assert exit_code == 1
    captured = capsys.readouterr()
    assert "1 failed" in captured.out
    assert "https://" not in captured.out
