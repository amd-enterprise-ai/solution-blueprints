# Copyright © Advanced Micro Devices, Inc., or its affiliates.
#
# SPDX-License-Identifier: MIT

"""Tests for the artifact route of the UI mock gateway (services/ui/mock/mock_gateway.py)."""

from __future__ import annotations

import importlib.util
from pathlib import Path

import pytest

pytest.importorskip("fastapi")

from fastapi.testclient import TestClient  # noqa: E402

MOCK_PATH = Path(__file__).resolve().parents[2] / "services" / "ui" / "mock" / "mock_gateway.py"


@pytest.fixture
def client(tmp_path, monkeypatch):
    spec = importlib.util.spec_from_file_location("mock_gateway_app", MOCK_PATH)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    shared = tmp_path / "shared"
    shared.mkdir()
    monkeypatch.setattr(module, "SHARED", shared)
    (shared / "a.pdb").write_text("END\n")
    (tmp_path / "secret.pdb").write_text("secret\n")
    (shared / "link.pdb").symlink_to(tmp_path / "secret.pdb")
    return TestClient(module.make_app())


def test_a_file_in_the_shared_directory_is_served(client):
    assert client.get("/api/artifacts/a.pdb").text == "END\n"


@pytest.mark.parametrize("path", ["../secret.pdb", "%2e%2e/secret.pdb", "link.pdb", "missing.pdb"])
def test_artifacts_outside_the_shared_directory_are_not_served(client, path):
    assert client.get(f"/api/artifacts/{path}").status_code == 404
