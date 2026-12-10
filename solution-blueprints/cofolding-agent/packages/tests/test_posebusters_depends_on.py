# Copyright © Advanced Micro Devices, Inc., or its affiliates.
#
# SPDX-License-Identifier: MIT

"""A posebusters objective needs ``depends_on``.

PoseBusters receives its structures only from an upstream objective. Without
``depends_on`` the request has no ``structure_paths``, the service answers 422
and every score becomes NaN.
"""

from __future__ import annotations

from typing import Any, Optional
from unittest.mock import MagicMock, patch

import pytest
from reinvent4_agent import system_prompt
from reinvent4_mcp.tools.external import list_external_services
from reinvent4_mcp.ttp.mapper import ttp_to_scorer_config
from reinvent4_mcp.ttp.schema import TTP, ScoringObjective

PDB = "/shared/protein.pdb"
SEQUENCE = "MNPPPPETSNPNKPKRQTNQLQYLLRVVLKTLWKHQFAWPFQQPVDAVKLNLPDYYKIIKTPMDMGTIKKRLE"


def _ttp(depends_on: Optional[str], protein_pdb_path: Optional[str] = None) -> TTP:
    pose: dict[str, Any] = {
        "name": "Pose Quality",
        "type": "external",
        "service": "posebusters",
        "service_url": "http://posebusters:8080/score",
        "service_params": {"mode": "dock"},
    }
    if depends_on:
        pose["depends_on"] = depends_on
    data: dict[str, Any] = {
        "id": "pb",
        "name": "PoseBusters chaining",
        "scoring": {
            "objectives": [
                {
                    "name": "Binding Affinity",
                    "type": "external",
                    "service": "boltz",
                    "service_url": "http://boltz:8080/score",
                    "service_params": {"affinity_mode": "pred_value"},
                },
                pose,
            ]
        },
    }
    data["target"] = {"protein_sequence": SEQUENCE}
    if protein_pdb_path:
        data["target"]["protein_pdb_path"] = protein_pdb_path
    return TTP.model_validate(data)


def test_posebusters_without_depends_on_is_rejected():
    with pytest.raises(ValueError) as exc:
        ttp_to_scorer_config(_ttp(None))

    message = str(exc.value)
    assert "posebusters objective 'Pose Quality'" in message
    assert "depends_on" in message
    assert "list_external_services" in message


def test_posebusters_with_depends_on_builds():
    config = ttp_to_scorer_config(_ttp("Binding Affinity"))

    comps = [c for c in config["component"] if "ExternalRESTScorer" in c]
    pose = next(c for c in comps if c["ExternalRESTScorer"]["endpoint"][0]["name"] == "Pose Quality")
    assert pose["ExternalRESTScorer"]["endpoint"][0]["params"]["depends_on"] == "Binding Affinity"


def test_protein_pdb_path_does_not_replace_depends_on():
    """The service requires structure_paths, which only depends_on supplies."""
    with pytest.raises(ValueError, match="depends_on"):
        ttp_to_scorer_config(_ttp(None, protein_pdb_path=PDB))


def test_posebusters_with_depends_on_still_gets_the_target_protein():
    config = ttp_to_scorer_config(_ttp("Binding Affinity", protein_pdb_path=PDB))

    comps = [c for c in config["component"] if "ExternalRESTScorer" in c]
    pose = next(c for c in comps if c["ExternalRESTScorer"]["endpoint"][0]["name"] == "Pose Quality")
    assert pose["ExternalRESTScorer"]["endpoint"][0]["params"]["protein_pdb_path"] == PDB


def test_the_system_prompt_says_posebusters_needs_depends_on():
    text = " ".join(system_prompt.SYSTEM_PROMPT.replace("\\\n", "").split())

    assert "a posebusters objective MUST set `depends_on` to the name of the Boltz objective" in text
    assert "`service='posebusters'` and `depends_on` set to the name of the Boltz affinity objective (required)" in text


@patch("reinvent4_mcp.tools.external.requests.get")
def test_list_external_services_says_posebusters_needs_depends_on(mock_get):
    mock_get.return_value = MagicMock(ok=True, json=MagicMock(return_value={"status": "ok"}))

    with patch("reinvent4_mcp.tools.external.get_config") as cfg:
        cfg.return_value.enabled_external_services = {"posebusters": "http://posebusters:8080/score"}
        entry = list_external_services()["posebusters"]

    assert "depends_on" in entry["usage"]
    assert "mode" in entry["usage"]


def test_the_schema_descriptions_name_posebusters_depends_on():
    assert "posebusters:" in ScoringObjective.model_fields["service_params"].description
    assert "REQUIRED for service 'posebusters'" in ScoringObjective.model_fields["depends_on"].description
