# Copyright © Advanced Micro Devices, Inc., or its affiliates.
#
# SPDX-License-Identifier: MIT

"""Tests for completing a TTP that is supplied inline instead of stored.

Without completion, an inline TTP that names an external service is refused::

    {"error": "Invalid inline TTP: 3 validation errors for TTP
       id     Field required
       name   Field required
       scoring.objectives.0
              Value error, External objective 'Binding Affinity'
              requires a 'service_url' field"}

All three fields are ones the caller cannot supply:

* the tool descriptions and the system prompt both tell the model to name the
  service and NEVER to write a ``service_url``, because the server holds the
  correct host and port;
* ``id`` and ``name`` identify a TTP in the store, and an inline TTP is never
  stored.

``create_ttp`` fills the service URL in. ``resolve_ttp``, which is the path
``score_molecules`` and the optimization launch both take, must do the same.

Run from ``packages/``::

    python -m pytest tests/test_inline_ttp_resolution.py
"""

from __future__ import annotations

import pytest
from reinvent4_mcp.tools import ttp as ttp_tools
from reinvent4_mcp.ttp.schema import TTP

#: A real BRD4 bromodomain fragment. The schema requires at least 10 residues,
#: so a placeholder string would fail for an unrelated reason.
BRD4_SEQUENCE = (
    "MSAESGPGTRLRNLPVMGDGLETSQMSTTQAQAQPQPANAASTNPPPPETSNPNKPKRQTNQLQYLLRVVLKTLWKHQFAWPFQQPVDAVKLNLPDYYKII"
    "KTPMDMGTIKKRLENNYYWNAQECIQDFNTMFTNCYIYNKPGDDIVLMAEALEKLFLQKINELPTEE"
)

BOLTZ_URL = "http://boltz:8080/score"


@pytest.fixture(autouse=True)
def configured_services(monkeypatch):
    """Report boltz as enabled, the way a running server does."""

    class Config:
        enabled_external_services = {"boltz": BOLTZ_URL}

    monkeypatch.setattr(ttp_tools, "get_config", lambda: Config())


def inline_ttp(**objective_overrides) -> dict:
    """The payload the model sends: the service named, no URL, no id or name."""
    objective = {
        "name": "Binding Affinity",
        "type": "external",
        "service": "boltz",
        "weight": 1.0,
    }
    objective.update(objective_overrides)
    return {
        "target": {"protein_sequence": BRD4_SEQUENCE},
        "scoring": {"objectives": [objective]},
    }


# -- the payload the model sends ---------------------------------------------


def test_the_payload_the_model_sends_is_accepted():
    resolved = ttp_tools.resolve_ttp(ttp_data=inline_ttp())

    assert isinstance(resolved, TTP), resolved
    assert resolved.scoring.objectives[0].service_url == BOLTZ_URL


def test_the_schema_alone_still_rejects_that_payload():
    """
    Guards against the test passing because the schema was loosened. The
    completion has to happen in the tool, so a stored TTP still has to carry an
    id and a name of its own.
    """
    with pytest.raises(Exception) as caught:
        TTP.model_validate(inline_ttp())

    message = str(caught.value)
    assert "service_url" in message
    assert "id" in message and "name" in message


# -- the server supplies the URL, it is never invented ------------------------


def test_the_url_comes_from_the_configuration(monkeypatch):
    """A different deployment must get its own host and port, not a default."""

    class Config:
        enabled_external_services = {"boltz": "http://boltz.other:9999/score"}

    monkeypatch.setattr(ttp_tools, "get_config", lambda: Config())

    resolved = ttp_tools.resolve_ttp(ttp_data=inline_ttp())

    assert isinstance(resolved, TTP), resolved
    assert resolved.scoring.objectives[0].service_url == "http://boltz.other:9999/score"


def test_a_service_that_is_not_enabled_is_still_reported():
    """
    Naming a service the server does not run must fail with the schema's own
    message, not be papered over with a guessed URL.
    """
    resolved = ttp_tools.resolve_ttp(ttp_data=inline_ttp(service="posebusters"))

    assert isinstance(resolved, dict)
    assert "service_url" in resolved["error"]


# -- what the caller does send is kept ---------------------------------------


def test_an_identifier_the_caller_supplied_is_not_replaced():
    payload = dict(inline_ttp(), id="jak2-oral-lead", name="JAK2 oral lead")

    resolved = ttp_tools.resolve_ttp(ttp_data=payload)

    assert isinstance(resolved, TTP), resolved
    assert resolved.id == "jak2-oral-lead"
    assert resolved.name == "JAK2 oral lead"


def test_a_url_the_caller_supplied_is_not_replaced():
    """``create_ttp`` leaves a supplied URL alone, so this path must too."""
    resolved = ttp_tools.resolve_ttp(ttp_data=inline_ttp(service_url="http://custom:8080/score"))

    assert isinstance(resolved, TTP), resolved
    assert resolved.scoring.objectives[0].service_url == "http://custom:8080/score"


def test_a_native_objective_is_left_alone():
    """Only external objectives need a URL; a native one must not gain one."""
    payload = {
        "target": {"protein_sequence": BRD4_SEQUENCE},
        "scoring": {"objectives": [{"name": "QED", "type": "native", "component": "QED", "weight": 1.0}]},
    }

    resolved = ttp_tools.resolve_ttp(ttp_data=payload)

    assert isinstance(resolved, TTP), resolved
    assert resolved.scoring.objectives[0].service_url is None


def test_an_inline_transform_is_completed_too():
    """The service URL and the transform parameters are both filled in."""
    payload = inline_ttp(transform={"type": "sigmoid", "low": 0.0, "high": 1.0})

    resolved = ttp_tools.resolve_ttp(ttp_data=payload)

    assert isinstance(resolved, TTP), resolved
    objective = resolved.scoring.objectives[0]
    assert objective.service_url == BOLTZ_URL
    assert objective.transform.model_dump()["k"] == 0.5


# -- real mistakes are still reported ----------------------------------------


def test_a_genuinely_invalid_inline_ttp_still_reports_an_error():
    """Completing the payload must not hide a fault the caller can fix."""
    payload = {
        "target": {"protein_sequence": "TOOSHORT"},
        "scoring": {"objectives": [{"name": "Binding Affinity", "type": "external", "service": "boltz"}]},
    }

    resolved = ttp_tools.resolve_ttp(ttp_data=payload)

    assert isinstance(resolved, dict)
    assert "Invalid inline TTP" in resolved["error"]


def test_asking_for_both_an_id_and_inline_data_is_still_refused():
    resolved = ttp_tools.resolve_ttp(ttp_id="stored", ttp_data=inline_ttp())

    assert isinstance(resolved, dict)
    assert "not both" in resolved["error"]


def test_asking_for_neither_is_still_refused():
    resolved = ttp_tools.resolve_ttp()

    assert isinstance(resolved, dict)
    assert "Provide either" in resolved["error"]
