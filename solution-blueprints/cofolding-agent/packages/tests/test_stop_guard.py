# Copyright © Advanced Micro Devices, Inc., or its affiliates.
#
# SPDX-License-Identifier: MIT

"""Tests for the guard that keeps a healthy young job from being stopped.

Run from ``packages/``::

    python -m pytest tests/test_stop_guard.py
"""

from __future__ import annotations

from datetime import datetime, timedelta, timezone
from unittest.mock import MagicMock, patch

import pytest
from reinvent4_mcp.jobs.manager import STOP_GRACE_SECONDS, STOP_NO_PROGRESS_LIMIT, JobInfo, JobManager, JobState


@pytest.fixture
def manager(tmp_path) -> JobManager:
    from reinvent4_mcp.config import JobsConfig, ProcessConfig

    return JobManager(config=ProcessConfig(jobs=JobsConfig(working_dir=str(tmp_path))))


def running_job(manager, tmp_path, age_seconds: float, steps: int = 0) -> JobInfo:
    """A running job that started ``age_seconds`` ago and wrote ``steps`` steps of results."""
    started = datetime.now(timezone.utc) - timedelta(seconds=age_seconds)
    job = JobInfo(
        job_id="e8a11e0d",
        ttp_id="brd4-lead-opt",
        ttp_version=1,
        model=".reinvent",
        working_dir=str(tmp_path),
        toml_path=str(tmp_path / "config.toml"),
        state=JobState.RUNNING,
        started_at=started.isoformat(),
        pid=4242,
    )
    if steps:
        rows = [f"1.0,1.0,0.0,0.5,CCO,1,{step}" for step in range(steps)]
        job.csv_path.write_text("Agent,Prior,Target,Score,SMILES,SMILES_state,step\n" + "\n".join(rows) + "\n")
    process = MagicMock()
    process.poll.return_value = None
    process.returncode = -2
    job._process = process
    manager._jobs[job.job_id] = job
    return job


OLD = STOP_GRACE_SECONDS + 60
STALLED = STOP_NO_PROGRESS_LIMIT + 60
YOUNG = 4


def test_a_young_job_with_no_progress_is_refused(manager, tmp_path):
    job = running_job(manager, tmp_path, YOUNG)

    with patch("os.kill") as kill:
        result = manager.stop_job(job.job_id)

    kill.assert_not_called()
    assert job.state == JobState.RUNNING
    assert "start-up period" in result["error"]
    assert "get_job_alerts" in result["error"]
    assert "force=true" not in result["error"]
    assert "seconds" in result["error"]


def test_an_old_job_with_no_progress_is_refused(manager, tmp_path):
    job = running_job(manager, tmp_path, OLD)

    with patch("os.kill") as kill:
        result = manager.stop_job(job.job_id)

    kill.assert_not_called()
    assert "not finished its first step" in result["error"]
    assert "force=true" not in result["error"]


def test_a_job_past_the_no_progress_limit_is_stopped_without_force(manager, tmp_path):
    job = running_job(manager, tmp_path, STALLED)

    with patch("os.kill") as kill:
        result = manager.stop_job(job.job_id)

    kill.assert_called_once()
    assert job.state == JobState.STOPPED
    assert result["message"].startswith("Job stopped")


def test_the_refusal_text_differs_between_the_two_branches(manager, tmp_path):
    young = manager.stop_job(running_job(manager, tmp_path, YOUNG).job_id)["error"]
    early = manager.stop_job(running_job(manager, tmp_path, OLD).job_id)["error"]

    assert "start-up period" in young and "start-up period" not in early
    assert "first step" in early and "first step" not in young


def test_a_young_job_with_progress_is_refused(manager, tmp_path):
    job = running_job(manager, tmp_path, YOUNG, steps=3)

    with patch("os.kill") as kill:
        result = manager.stop_job(job.job_id)

    kill.assert_not_called()
    assert "start-up period" in result["error"]


def test_force_stops_a_young_job(manager, tmp_path):
    job = running_job(manager, tmp_path, YOUNG)

    with patch("os.kill") as kill:
        result = manager.stop_job(job.job_id, force=True)

    kill.assert_called_once()
    assert job.state == JobState.STOPPED
    assert result["message"].startswith("Job stopped")


def test_an_old_job_with_progress_is_stopped_without_force(manager, tmp_path):
    job = running_job(manager, tmp_path, OLD, steps=3)

    with patch("os.kill") as kill:
        result = manager.stop_job(job.job_id)

    kill.assert_called_once()
    assert job.state == JobState.STOPPED
    assert result["state"] == "stopped"
    assert result["message"].startswith("Job stopped")


def test_a_queued_job_can_still_be_dropped_at_once(manager, tmp_path):
    job = running_job(manager, tmp_path, YOUNG)
    job.state = JobState.QUEUED

    result = manager.stop_job(job.job_id)

    assert job.state == JobState.STOPPED
    assert "never started" in result["message"]


def test_the_tool_passes_force_to_the_manager():
    from reinvent4_mcp.tools.optimization import stop_optimization

    with patch("reinvent4_mcp.jobs.manager.get_job_manager") as get_manager:
        stop_optimization("abc", force=True)

    get_manager.return_value.stop_job.assert_called_once_with("abc", force=True)
