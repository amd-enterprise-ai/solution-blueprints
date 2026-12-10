# Copyright © Advanced Micro Devices, Inc., or its affiliates.
#
# SPDX-License-Identifier: MIT

"""A target that names both a protein sequence and a structure file.

The schema accepts only one of the two.  The model often copies the sequence
next to the structure it uploaded, so the TTP tools keep ``structure_path``
and drop ``protein_sequence``: the sequence is read from the structure.
"""

from __future__ import annotations

import pytest
from reinvent4_mcp import config as config_module
from reinvent4_mcp.config import ProcessConfig
from reinvent4_mcp.tools import ttp as ttp_tools
from reinvent4_mcp.ttp.schema import TTP
from reinvent4_mcp.ttp.store import TTPStore

SEQUENCE = "MNPPPPETSNPNKPKRQTNQLQYLLRVVLKTLWKHQFAWPFQQPVDAVKLNLPDYYKIIKTPMDMGTIKKRLE"
STRUCTURE = "uploads/agent/4ZC9.cif"


@pytest.fixture(autouse=True)
def _isolated(tmp_path, monkeypatch):
    monkeypatch.setattr(config_module, "_process_config", ProcessConfig())
    monkeypatch.setattr(ttp_tools, "_store", TTPStore(tmp_path / "ttps"))
    # The structure file is not on disk here; its sequence is not under test.
    monkeypatch.setattr(ttp_tools, "target_sequence", lambda target: SEQUENCE)


def _both() -> dict:
    return {"protein_sequence": SEQUENCE, "structure_path": STRUCTURE, "structure_chain": "A"}


def _ttp(target: dict) -> dict:
    return {
        "id": "brd4",
        "name": "BRD4 BD1",
        "target": target,
        "scoring": {"objectives": [{"name": "QED", "type": "native", "component": "QED"}]},
    }


def test_an_inline_ttp_with_both_keeps_the_structure():
    resolved = ttp_tools.resolve_ttp(ttp_data=_ttp(_both()))

    assert isinstance(resolved, TTP), resolved
    assert resolved.target.structure_path == STRUCTURE
    assert resolved.target.structure_chain == "A"
    assert resolved.target.protein_sequence is None


def test_create_ttp_with_both_keeps_the_structure():
    result = ttp_tools.create_ttp(_ttp(_both()))

    assert "error" not in result, result
    stored = ttp_tools._get_store().get("brd4").target
    assert (stored.protein_sequence, stored.structure_path) == (None, STRUCTURE)


def test_update_ttp_with_both_keeps_the_structure():
    assert "error" not in ttp_tools.create_ttp(_ttp({"protein_sequence": SEQUENCE}))

    result = ttp_tools.update_ttp("brd4", {"target": _both()})

    assert "error" not in result, result
    assert result["ttp"]["target"]["protein_sequence"] is None
    assert result["ttp"]["target"]["structure_path"] == STRUCTURE


def test_update_ttp_refuses_a_null_target_field_without_target():
    assert "error" not in ttp_tools.create_ttp(_ttp({"protein_sequence": SEQUENCE, "pdb_id": "3MXF"}))

    result = ttp_tools.update_ttp("brd4", {"pdb_id": None})

    assert "['pdb_id'] are fields of the target" in result.get("error", ""), result
    assert 'inside "target"' in result["error"]
    stored = ttp_tools._get_store().get("brd4")
    assert (stored.version, stored.target.pdb_id) == (1, "3MXF")
