# Copyright © Advanced Micro Devices, Inc., or its affiliates.
#
# SPDX-License-Identifier: MIT

import pydantic
import pytest


@pytest.fixture(autouse=True)
def _clean_env(monkeypatch):
    for key in (
        "GRAPH_ENABLED",
        "NEO4J_URI",
        "NEO4J_USERNAME",
        "NEO4J_PASSWORD",
        "KG_TRAVERSAL_MAX_HINTS",
        "DIAGNOSIS_GROUNDING_BOOST",
        "SUFFICIENCY_GATE_ENABLED",
        "SUFFICIENCY_GATE_TIMEOUT",
        "LANGFUSE_TRACING_ENABLED",
    ):
        monkeypatch.delenv(key, raising=False)


def test_graph_settings_defaults():
    from app.config import Settings

    s = Settings()
    assert s.graph_enabled is True
    assert s.neo4j_uri == "bolt://localhost:7687"
    assert s.neo4j_username == "neo4j"
    assert s.kg_traversal_max_hints == 50


def test_graph_settings_from_env(monkeypatch):
    monkeypatch.setenv("GRAPH_ENABLED", "false")
    monkeypatch.setenv("NEO4J_URI", "bolt://neo4j:7687")
    monkeypatch.setenv("NEO4J_PASSWORD", "secret")

    from app.config import Settings

    s = Settings()
    assert s.graph_enabled is False
    assert s.neo4j_uri == "bolt://neo4j:7687"
    assert s.neo4j_password == "secret"


def test_diagnosis_grounding_boost_default():
    from app.config import Settings

    s = Settings()
    assert s.diagnosis_grounding_boost == 0.05


def test_diagnosis_grounding_boost_from_env(monkeypatch):
    monkeypatch.setenv("DIAGNOSIS_GROUNDING_BOOST", "0.1")

    from app.config import Settings

    s = Settings()
    assert s.diagnosis_grounding_boost == 0.1


def test_diagnosis_grounding_boost_rejects_negative(monkeypatch):
    # step14_diagnosis_grounding.py's design is "boost-only, never a penalty" -- a
    # negative value would silently invert that guarantee, so it must be caught loudly
    # at startup (Settings construction), not allowed to corrupt every request.
    monkeypatch.setenv("DIAGNOSIS_GROUNDING_BOOST", "-0.1")

    from app.config import Settings

    with pytest.raises(pydantic.ValidationError):
        Settings()


def test_sufficiency_gate_enabled_default():
    from app.config import Settings

    s = Settings()
    assert s.sufficiency_gate_enabled is True


def test_sufficiency_gate_enabled_from_env(monkeypatch):
    monkeypatch.setenv("SUFFICIENCY_GATE_ENABLED", "false")

    from app.config import Settings

    s = Settings()
    assert s.sufficiency_gate_enabled is False


def test_sufficiency_gate_timeout_default():
    from app.config import Settings

    s = Settings()
    assert s.sufficiency_gate_timeout == 15.0


def test_sufficiency_gate_timeout_from_env(monkeypatch):
    monkeypatch.setenv("SUFFICIENCY_GATE_TIMEOUT", "30")

    from app.config import Settings

    s = Settings()
    assert s.sufficiency_gate_timeout == 30.0


def test_langfuse_tracing_enabled_default():
    from app.config import Settings

    s = Settings()
    assert s.langfuse_tracing_enabled is True


def test_langfuse_tracing_enabled_from_env(monkeypatch):
    monkeypatch.setenv("LANGFUSE_TRACING_ENABLED", "false")

    from app.config import Settings

    s = Settings()
    assert s.langfuse_tracing_enabled is False
