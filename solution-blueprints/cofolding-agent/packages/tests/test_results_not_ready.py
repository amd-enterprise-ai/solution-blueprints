# Copyright © Advanced Micro Devices, Inc., or its affiliates.
#
# SPDX-License-Identifier: MIT

"""Tests for reading results from a job that has not produced any yet.

REINVENT4 creates its results file before it writes a header, so a run that
has not finished its first batch has either no file or an empty one. An error
for that makes the agent read a healthy run as broken and stop it.

Run from ``packages/``::

    python -m pytest tests/test_results_not_ready.py
"""

from __future__ import annotations

import pytest
from reinvent4_mcp.jobs.manager import JobInfo, JobManager, JobState


@pytest.fixture
def manager(tmp_path) -> JobManager:
    from reinvent4_mcp.config import JobsConfig, ProcessConfig

    return JobManager(config=ProcessConfig(jobs=JobsConfig(working_dir=str(tmp_path))))


@pytest.fixture
def job(tmp_path, manager) -> JobInfo:
    """A job known to *manager* whose working directory holds no results."""
    job = JobInfo(
        job_id="e8a11e0d",
        ttp_id="brd4-lead-opt",
        ttp_version=7,
        model=".reinvent",
        working_dir=str(tmp_path),
        toml_path=str(tmp_path / "config.toml"),
        max_steps=300,
    )
    manager._jobs[job.job_id] = job
    return job


@pytest.fixture
def read(manager):
    """Read results for a job through the public JobManager call."""
    return lambda job: manager.get_top_candidates(job.job_id, top_n=50)


# -- a running job -----------------------------------------------------------


def test_a_running_job_with_no_results_file_is_not_ready_rather_than_failed(job, read):
    job.state = JobState.RUNNING

    result = read(job)

    assert result["status"] == "not_ready"
    assert result["state"] == "running"
    assert "error" not in result


def test_a_running_job_with_an_empty_results_file_is_not_ready(job, read):
    """The file exists but pandas finds no columns in it."""
    job.state = JobState.RUNNING
    job.csv_path.write_text("")

    result = read(job)

    assert result["status"] == "not_ready"
    assert "error" not in result


def test_a_running_job_with_a_header_and_no_rows_is_not_ready(job, read):
    job.state = JobState.RUNNING
    job.csv_path.write_text("SMILES,total_score\n")

    result = read(job)

    assert result["status"] == "not_ready"
    assert "error" not in result


def test_the_reply_tells_the_agent_to_wait_rather_than_stop_the_job(job, read):
    """An agent may stop a job it thinks is broken. Say plainly not to."""
    job.state = JobState.RUNNING

    result = read(job)

    assert "get_optimization_status" in result["next_step"]
    assert "not stop" in result["next_step"].lower()


# -- a job that will never produce results ----------------------------------


def test_a_finished_job_with_no_results_reports_an_error(job, read):
    """Waiting for a job that has stopped would hang the agent forever."""
    job.state = JobState.STOPPED
    job.error = "TypeError: unexpected keyword argument 'threshold'"

    result = read(job)

    assert "error" in result
    assert "threshold" in result["error"]
    assert result["state"] == "stopped"


def test_a_completed_job_with_an_empty_file_returns_no_candidates(job, read):
    """A finished run that generated nothing is an answer, not an error."""
    job.state = JobState.COMPLETED
    job.csv_path.write_text("SMILES,total_score\n")

    result = read(job)

    assert result == {"candidates": [], "n_total": 0}


# -- real results still work ------------------------------------------------


def test_results_are_returned_once_the_file_holds_rows(job, read):
    job.state = JobState.RUNNING
    job.csv_path.write_text("SMILES,total_score,SMILES_state\nCCO,0.87,1\nCCC,0.42,1\n")

    result = read(job)

    assert "status" not in result
    assert result["n_total"] == 2
    assert [c["smiles"] for c in result["candidates"]] == ["CCO", "CCC"]
