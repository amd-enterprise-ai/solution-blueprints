# Copyright © Advanced Micro Devices, Inc., or its affiliates.
#
# SPDX-License-Identifier: MIT

from unittest.mock import AsyncMock

import pytest


@pytest.mark.asyncio
async def test_reason_over_candidates_passes_graph_hints_to_prompt(monkeypatch):
    from app.pipeline import step8_reasoning
    from app.pipeline.step6_graph_context import GraphHint
    from app.schemas import CategorizedEntities

    captured = {}

    def fake_build_messages(original_note, categorized_entities, candidates, graph_hints=None):
        captured["graph_hints"] = graph_hints
        return [{"role": "system", "content": "x"}, {"role": "user", "content": "y"}]

    monkeypatch.setattr(step8_reasoning.reasoning_prompt, "build_messages", fake_build_messages)

    client = AsyncMock()
    client.chat_json.return_value = {"diagnoses": [{"name": "Pneumonia", "confidence": 0.7, "evidence": ["cough"]}]}

    hints = [GraphHint(source_name="cough", related_name="Pneumonia", relationship_type="ASSOCIATED_WITH")]

    result = await step8_reasoning.reason_over_candidates(
        "note", CategorizedEntities(symptoms=["cough"]), [{"name": "Pneumonia"}], client, graph_hints=hints
    )

    assert captured["graph_hints"] == hints
    assert result[0].name == "Pneumonia"


@pytest.mark.asyncio
async def test_reason_over_candidates_defaults_to_no_hints():
    from app.pipeline import step8_reasoning
    from app.schemas import CategorizedEntities

    client = AsyncMock()
    client.chat_json.return_value = {"diagnoses": []}

    result = await step8_reasoning.reason_over_candidates("note", CategorizedEntities(), [{"name": "Flu"}], client)

    assert result == []


@pytest.mark.parametrize("bad_name", ["", "   ", None])
def test_parse_diagnoses_skips_entries_without_a_name(bad_name):
    from app.pipeline.step8_reasoning import _parse_diagnoses

    raw = {
        "diagnoses": [
            {"name": bad_name, "confidence": 0.9},
            {"confidence": 0.8},
            {"name": "  Iron deficiency anaemia ", "confidence": 0.7},
        ]
    }

    diagnoses = _parse_diagnoses(raw)

    assert [d.name for d in diagnoses] == ["Iron deficiency anaemia"]
