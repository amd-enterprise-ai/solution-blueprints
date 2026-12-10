# Copyright © Advanced Micro Devices, Inc., or its affiliates.
#
# SPDX-License-Identifier: MIT

"""The Boltz affinity mode, and why a Boltz score is missing.

In a staging run the model sent ``service_params={"affinity_mode": "pKi"}``.
Boltz scores only by ``pred_value`` or ``probability_binary``, so every score
came back empty and the model reported NaN without a reason.
"""

from __future__ import annotations

from types import SimpleNamespace
from typing import Any
from unittest.mock import MagicMock, patch

import numpy as np
import pytest
import requests
from reinvent4_mcp import config as config_module
from reinvent4_mcp.config import ProcessConfig
from reinvent4_mcp.tools import ttp as ttp_tools
from reinvent4_mcp.tools.external import list_external_services
from reinvent4_mcp.tools.scoring import _format_results
from reinvent4_mcp.ttp.schema import TTP, ScoringObjective
from reinvent4_mcp.ttp.store import TTPStore
from reinvent_plugins.components.comp_external_rest import ExternalRESTScorer, Parameters

SEQUENCE = "MNPPPPETSNPNKPKRQTNQLQYLLRVVLKTLWKHQFAWPFQQPVDAVKLNLPDYYKIIKTPMDMGTIKKRLE"

#: The body FastAPI sends when a request field has a value its model refuses.
UNKNOWN_MODE_422 = {
    "detail": [
        {
            "type": "literal_error",
            "loc": ["body", "params", "affinity_mode"],
            "msg": "Input should be 'pred_value' or 'probability_binary'",
            "input": "pKi",
        }
    ]
}


@pytest.fixture(autouse=True)
def _isolated(tmp_path, monkeypatch):
    monkeypatch.setattr(config_module, "_process_config", ProcessConfig())
    monkeypatch.setattr(ttp_tools, "_store", TTPStore(tmp_path / "ttps"))


def _ttp(mode: str) -> dict:
    return {
        "id": "brd4",
        "name": "BRD4 BD1",
        "target": {"protein_sequence": SEQUENCE},
        "scoring": {
            "objectives": [
                {
                    "name": "Boltz",
                    "type": "external",
                    "service": "boltz",
                    "service_params": {"affinity_mode": mode},
                }
            ]
        },
    }


# -- the valid parameters are described -------------------------------------


def test_the_service_params_description_names_the_boltz_affinity_modes():
    description = ScoringObjective.model_fields["service_params"].description

    assert "boltz: {'affinity_mode': 'pred_value'}" in description
    assert "'probability_binary'" in description


@patch("reinvent4_mcp.tools.external.requests.get")
def test_list_external_services_names_the_boltz_affinity_modes(mock_get):
    mock_get.return_value = MagicMock(ok=True, json=MagicMock(return_value={"status": "ok"}))

    boltz = list_external_services()["boltz"]

    assert boltz["affinity_modes"] == ["pred_value", "probability_binary"]
    assert "affinity_mode" in boltz["usage"] and "probability_binary" in boltz["usage"]


# -- an unknown mode is refused when the TTP is validated -------------------


def test_create_ttp_refuses_an_unknown_affinity_mode():
    result = ttp_tools.create_ttp(_ttp("pKi"))

    assert "affinity_mode 'pKi'" in result["error"]
    assert "'pred_value'" in result["error"] and "'probability_binary'" in result["error"]
    assert "error" not in ttp_tools.create_ttp({**_ttp("probability_binary"), "id": "ok"})


def test_update_ttp_refuses_an_unknown_affinity_mode():
    assert "error" not in ttp_tools.create_ttp(_ttp("pred_value"))
    objectives = [{**_ttp("pKi")["scoring"]["objectives"][0], "service_url": "http://boltz:8080/score"}]

    result = ttp_tools.update_ttp("brd4", {"scoring": {"objectives": objectives}})

    assert "affinity_mode 'pKi'" in result["error"]


def test_an_inline_ttp_with_an_unknown_affinity_mode_is_refused():
    result = ttp_tools.resolve_ttp(ttp_data=_ttp("pKi"))

    assert isinstance(result, dict)
    assert "affinity_mode 'pKi'" in result["error"]
    assert isinstance(ttp_tools.resolve_ttp(ttp_data=_ttp("pred_value")), TTP)


# -- a rejected request reaches the model as a reason ------------------------


class _ComponentResult:
    """What REINVENT hands back: metadata values as text, one per molecule."""

    def __init__(self, results: Any) -> None:
        self.results = results

    def fetch_scores(self, smiles: list[str], transpose: bool = False) -> list:
        return [list(s) for s in self.results.scores]

    def fetch_metadata(self, smiles: list[str]) -> dict[str, list]:
        return {key: [str(v) for v in values] for key, values in (self.results.metadata or {}).items()}


def _score(scorer_results: Any, smiles: list[str]) -> dict[str, Any]:
    scores = np.array(scorer_results.scores[0], dtype=float)
    component = SimpleNamespace(
        component_result=_ComponentResult(scorer_results),
        component_names=["Boltz"],
        transformed_scores=[scores],
        transform_types=[None],
    )
    return _format_results(SimpleNamespace(completed_components=[component], total_scores=scores), smiles)


def _scorer() -> ExternalRESTScorer:
    return ExternalRESTScorer(
        Parameters(service_url=["http://boltz:8080/score"], service=["boltz"], affinity_mode=["pKi"])
    )


@pytest.mark.filterwarnings("ignore:Mean of empty slice", "ignore:All-NaN slice")
@patch("reinvent_plugins.components.comp_external_rest.requests.post")
def test_a_422_from_the_service_is_the_reason_of_the_missing_score(mock_post):
    mock_post.return_value = MagicMock(
        status_code=422,
        ok=False,
        json=MagicMock(return_value=UNKNOWN_MODE_422),
        raise_for_status=MagicMock(side_effect=requests.HTTPError("422 Client Error")),
    )
    smiles = ["CCO", "c1ccccc1"]

    result = _score(_scorer()(smiles), smiles)

    reason = result["molecules"][0]["failure_reasons"]["Boltz"]
    assert "HTTP 422" in reason
    assert "params.affinity_mode: Input should be 'pred_value' or 'probability_binary'" in reason
    assert result["molecules"][1]["failure_reasons"]["Boltz"] == reason
    assert reason in result["summary"]["warnings"][0]


@pytest.mark.filterwarnings("ignore:Mean of empty slice", "ignore:All-NaN slice")
@patch("reinvent_plugins.components.comp_external_rest.requests.post")
def test_an_unreachable_service_is_the_reason_of_the_missing_score(mock_post):
    mock_post.side_effect = ConnectionError("Connection refused")

    result = _score(_scorer()(["CCO"]), ["CCO"])

    assert result["molecules"][0]["failure_reasons"]["Boltz"] == "boltz request failed: Connection refused"


@pytest.mark.filterwarnings("ignore:Mean of empty slice", "ignore:All-NaN slice")
@patch("reinvent_plugins.components.comp_external_rest.requests.post")
def test_a_long_connection_error_is_cut_short(mock_post):
    mock_post.side_effect = ConnectionError("x" * 5000)

    result = _score(_scorer()(["CCO"]), ["CCO"])

    assert result["molecules"][0]["failure_reasons"]["Boltz"] == "boltz request failed: " + "x" * 500


def test_the_system_prompt_names_the_valid_boltz_modes():
    from reinvent4_agent import system_prompt

    text = system_prompt.SYSTEM_PROMPT
    assert "affinity_mode" in text
    assert "'pred_value'" in text and "'probability_binary'" in text
    assert "RetroDMTA endpoints only" in text
