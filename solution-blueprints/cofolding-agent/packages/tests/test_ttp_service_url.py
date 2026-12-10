# Copyright © Advanced Micro Devices, Inc., or its affiliates.
#
# SPDX-License-Identifier: MIT

"""create_ttp and update_ttp fill in the configured URL of an enabled external service."""

from __future__ import annotations

import pytest
from reinvent4_mcp import config as config_module
from reinvent4_mcp.config import ProcessConfig
from reinvent4_mcp.tools import ttp as ttp_tools
from reinvent4_mcp.ttp.store import TTPStore


@pytest.fixture(autouse=True)
def _isolated(tmp_path, monkeypatch):
    monkeypatch.setattr(config_module, "_process_config", ProcessConfig())
    monkeypatch.setattr(ttp_tools, "_store", TTPStore(tmp_path / "ttps"))


def _ttp(objective: dict) -> dict:
    return {"id": "svc-url", "name": "Service URL", "scoring": {"objectives": [objective]}}


def _stored_objective() -> dict:
    return ttp_tools._get_store().get("svc-url").scoring.objectives[0]


def test_known_service_without_url_gets_configured_url():
    result = ttp_tools.create_ttp(_ttp({"name": "Pose", "type": "external", "service": "posebusters"}))

    assert "error" not in result, result
    expected = config_module.get_config().enabled_external_services["posebusters"]
    assert _stored_objective().service_url == expected


def test_custom_service_without_url_still_rejected():
    result = ttp_tools.create_ttp(_ttp({"name": "Custom", "type": "external", "service": "my_service"}))

    assert "service_url" in result["error"]


def test_disabled_known_service_without_url_rejected():
    config_module.get_config().scoring.posebusters.enabled = False

    result = ttp_tools.create_ttp(_ttp({"name": "Pose", "type": "external", "service": "posebusters"}))

    assert "service_url" in result["error"]


def test_explicit_url_kept():
    url = "http://custom-host:9000/score"
    result = ttp_tools.create_ttp(
        _ttp({"name": "Custom", "type": "external", "service": "my_service", "service_url": url})
    )

    assert "error" not in result, result
    assert _stored_objective().service_url == url


def test_explicit_url_of_known_service_kept():
    url = "http://posebusters-alt:9000/score"
    assert config_module.get_config().enabled_external_services["posebusters"] != url

    result = ttp_tools.create_ttp(
        _ttp({"name": "Pose", "type": "external", "service": "posebusters", "service_url": url})
    )

    assert "error" not in result, result
    assert _stored_objective().service_url == url


def test_native_objective_gets_no_url():
    result = ttp_tools.create_ttp(_ttp({"name": "QED", "type": "native", "component": "QED", "service": "posebusters"}))

    assert "error" not in result, result
    assert _stored_objective().service_url is None


def test_caller_data_not_modified():
    data = _ttp({"name": "Pose", "type": "external", "service": "posebusters"})

    ttp_tools.create_ttp(data)

    assert "service_url" not in data["scoring"]["objectives"][0]


def _stored_without_external_objective() -> None:
    ttp_tools.create_ttp(_ttp({"name": "QED", "type": "native", "component": "QED"}))


def test_update_adds_a_known_service_with_the_configured_url():
    _stored_without_external_objective()
    objectives = [
        {"name": "QED", "type": "native", "component": "QED"},
        {"name": "Pose", "type": "external", "service": "posebusters"},
    ]

    result = ttp_tools.update_ttp("svc-url", {"scoring": {"objectives": objectives}})

    assert "error" not in result, result
    expected = config_module.get_config().enabled_external_services["posebusters"]
    assert ttp_tools._get_store().get("svc-url").scoring.objectives[1].service_url == expected


def test_update_keeps_an_explicit_url_and_rejects_a_custom_service_without_one():
    _stored_without_external_objective()
    url = "http://custom-host:9000/score"
    kept = ttp_tools.update_ttp(
        "svc-url",
        {"scoring": {"objectives": [{"name": "C", "type": "external", "service": "my_service", "service_url": url}]}},
    )
    assert "error" not in kept, kept
    assert ttp_tools._get_store().get("svc-url").scoring.objectives[0].service_url == url

    refused = ttp_tools.update_ttp(
        "svc-url", {"scoring": {"objectives": [{"name": "C", "type": "external", "service": "my_service"}]}}
    )
    assert "service_url" in refused["error"]


def test_an_update_without_scoring_still_works():
    _stored_without_external_objective()

    result = ttp_tools.update_ttp("svc-url", {"name": "Renamed"})

    assert "error" not in result, result
    assert ttp_tools._get_store().get("svc-url").name == "Renamed"
