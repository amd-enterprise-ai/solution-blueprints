# Copyright © Advanced Micro Devices, Inc., or its affiliates.
#
# SPDX-License-Identifier: MIT

"""Tests for the one actionable error each of create_ttp and run_optimization returns.

Run from ``packages/``::

    python -m pytest tests/test_tool_errors.py
"""

from __future__ import annotations

import pytest
from reinvent4_mcp.tools import ttp as ttp_tools
from reinvent4_mcp.tools.optimization import run_optimization
from reinvent4_mcp.ttp.store import TTPStore

GOOD_TTP = {
    "id": "brd4-lead-opt",
    "name": "BRD4",
    "scoring": {"objectives": [{"name": "SA Score", "type": "native", "component": "SAScore"}]},
}


@pytest.fixture
def store(monkeypatch, tmp_path) -> TTPStore:
    ttp_tools.reset_store()
    store = TTPStore(tmp_path / "ttps")
    monkeypatch.setattr(ttp_tools, "_get_store", lambda: store)
    return store


def test_a_malformed_ttp_names_the_field_that_failed(store):
    bad = {**GOOD_TTP, "scoring": {"objectives": [{"name": "SA Score", "type": "native", "weight": "heavy"}]}}

    error = ttp_tools.create_ttp(bad)["error"]

    assert "scoring.objectives.0.weight" in error
    assert "valid number" in error
    assert "'heavy'" in error
    assert "1 validation error for TTP" not in error


def test_a_missing_field_is_named(store):
    error = ttp_tools.create_ttp({"id": "x", "scoring": GOOD_TTP["scoring"]})["error"]

    assert "name: Field required" in error


def test_a_long_list_of_faults_is_cut_short(store):
    objectives = [{"type": "native"} for _ in range(8)]

    error = ttp_tools.create_ttp({**GOOD_TTP, "scoring": {"objectives": objectives}})["error"]

    assert "more" in error
    assert error.count("\n  - ") <= 6


def test_an_inline_ttp_reports_its_fields_too(store):
    resolved = ttp_tools.resolve_ttp(ttp_data={"scoring": {"objectives": [{"type": "native"}]}})

    assert "Invalid inline TTP" in resolved["error"]
    assert "scoring.objectives.0.name" in resolved["error"]


def test_creating_an_existing_ttp_names_the_update_call(store):
    assert ttp_tools.create_ttp(GOOD_TTP)["status"] == "created"

    error = ttp_tools.create_ttp(GOOD_TTP)["error"]

    assert "'brd4-lead-opt' already exists" in error
    assert "update_ttp(ttp_id='brd4-lead-opt'" in error


def test_run_optimization_with_an_unknown_ttp_lists_the_existing_ids(store):
    ttp_tools.create_ttp(GOOD_TTP)
    ttp_tools.create_ttp({**GOOD_TTP, "id": "jak2-lead-opt"})

    error = run_optimization(ttp_id="nope")["error"]

    assert "'nope' not found" in error
    assert "'brd4-lead-opt'" in error
    assert "'jak2-lead-opt'" in error


def test_an_unknown_ttp_with_no_stored_ttps_says_to_create_one(store):
    error = run_optimization(ttp_id="nope")["error"]

    assert "No TTPs are stored" in error
    assert "create_ttp" in error
