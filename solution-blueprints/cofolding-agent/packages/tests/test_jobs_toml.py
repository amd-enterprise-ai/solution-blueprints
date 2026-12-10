# Copyright © Advanced Micro Devices, Inc., or its affiliates.
#
# SPDX-License-Identifier: MIT

"""Termination keys in the REINVENT4 stage config and the job metadata.

``toml_generator._emit_stage``: a ``termination`` key that repeats an
explicit stage key (``max_score``, ``max_steps``, ``chkpt_file``) overrides
it and is written once. TOML forbids duplicate keys, so REINVENT4 cannot
read a config that has the key twice.

``manager.JobManager.create_and_start``: the job metadata keeps the
``max_steps`` that the TOML uses, as the reported progress is based on it.
"""

from __future__ import annotations

import tomllib

from reinvent4_mcp.jobs.manager import JobManager
from reinvent4_mcp.jobs.toml_generator import generate_reinvent_toml


def _make_scorer_config():
    """A minimal but valid scorer config, just enough to render a [[stage.scoring.component]]."""
    return {"type": "arithmetic_mean", "component": []}


def _render(termination=None, max_steps=300, max_score=1.0, chkpt_file="stage.chkpt"):
    return generate_reinvent_toml(
        scorer_config=_make_scorer_config(),
        prior_file="prior.model",
        max_steps=max_steps,
        max_score=max_score,
        chkpt_file=chkpt_file,
        termination=termination,
    )


# -- One stage key when a termination value overrides it -----------------


def test_termination_overriding_max_steps_renders_the_key_once_and_wins():
    # With two "max_steps =" lines, tomllib raises on the duplicate key.
    rendered = _render(max_steps=300, termination={"max_steps": 50})

    assert rendered.count("max_steps = ") == 1

    parsed = tomllib.loads(rendered)
    stage = parsed["stage"][0]
    assert stage["max_steps"] == 50


def test_termination_overriding_max_score_renders_the_key_once_and_wins():
    rendered = _render(max_score=1.0, termination={"max_score": 0.8})

    assert rendered.count("max_score = ") == 1

    parsed = tomllib.loads(rendered)
    stage = parsed["stage"][0]
    assert stage["max_score"] == 0.8


def test_termination_overriding_chkpt_file_renders_the_key_once_and_wins():
    rendered = _render(chkpt_file="explicit.chkpt", termination={"chkpt_file": "custom.chkpt"})

    assert rendered.count("chkpt_file = ") == 1

    parsed = tomllib.loads(rendered)
    stage = parsed["stage"][0]
    assert stage["chkpt_file"] == "custom.chkpt"


def test_a_non_overlapping_termination_key_is_still_emitted():
    # A termination key that does not shadow an explicit stage key is kept.
    rendered = _render(termination={"min_steps": 10})

    parsed = tomllib.loads(rendered)
    stage = parsed["stage"][0]
    assert stage["min_steps"] == 10
    # The explicit keys are untouched when nothing overrides them.
    assert stage["max_steps"] == 300
    assert stage["max_score"] == 1.0


def test_no_termination_still_renders_the_three_explicit_stage_keys():
    rendered = _render(termination=None, chkpt_file="explicit.chkpt")

    parsed = tomllib.loads(rendered)
    stage = parsed["stage"][0]
    assert stage["max_score"] == 1.0
    assert stage["max_steps"] == 300
    assert stage["chkpt_file"] == "explicit.chkpt"


def test_stage_key_order_is_preserved_for_diffable_output():
    # Downstream tooling and reviewers diff config.toml between runs; keeping
    # a stable key order (max_score, max_steps, chkpt_file) keeps that diff
    # small even when termination overrides one of the values.
    rendered = _render(termination={"max_steps": 50})

    stage_start = rendered.index("[[stage]]")
    scoring_start = rendered.index("[stage.scoring]")
    stage_block = rendered[stage_start:scoring_start]

    keys_in_order = [line.split(" = ")[0] for line in stage_block.splitlines() if " = " in line]
    assert keys_in_order == ["max_score", "max_steps", "chkpt_file"]


# -- max_steps in the job metadata -----------------------------------------


def test_create_and_start_lifts_terminations_max_steps_into_job_metadata(tmp_path, monkeypatch):
    """job.max_steps must match the value REINVENT4 actually runs with.

    This runs the real ``JobManager.create_and_start``. Only the spawn of
    the REINVENT4 worker subprocess is replaced. get_optimization_status
    divides the observed step count by job.max_steps, so a stale 300 with a
    50-step run would cap the reported progress at about 17%.
    """

    from reinvent4_mcp.config import JobsConfig, ProcessConfig

    config = ProcessConfig(jobs=JobsConfig(working_dir=str(tmp_path)))
    manager = JobManager(config=config)

    started_jobs = []
    monkeypatch.setattr(manager, "_start_process", lambda job: started_jobs.append(job) or True)

    result = manager.create_and_start(
        ttp_id="ttp-1",
        ttp_version=1,
        scorer_config=_make_scorer_config(),
        model="/tmp/prior.model",
        max_steps=300,
        termination={"max_steps": 50},
    )

    assert result["max_steps"] == 50

    job = manager._jobs[result["job_id"]]
    assert job.max_steps == 50

    # The value in REINVENT4's config must agree with the metadata.
    with open(job.toml_path, "rb") as toml_file:
        rendered_toml = tomllib.load(toml_file)
    assert rendered_toml["stage"][0]["max_steps"] == 50
    assert job.max_steps == rendered_toml["stage"][0]["max_steps"]
