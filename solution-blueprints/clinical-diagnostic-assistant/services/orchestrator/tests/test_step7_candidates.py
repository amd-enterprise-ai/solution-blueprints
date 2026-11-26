# Copyright © Advanced Micro Devices, Inc., or its affiliates.
#
# SPDX-License-Identifier: MIT

from unittest.mock import AsyncMock

import pytest


@pytest.mark.asyncio
async def test_generate_candidates_passes_graph_hints_to_prompt(monkeypatch):
    from app.pipeline import step7_candidates
    from app.pipeline.step6_graph_context import GraphHint
    from app.schemas import CategorizedEntities

    captured = {}

    def fake_build_messages(symptoms, findings, diseases_mentioned, other=None, graph_hints=None):
        captured["graph_hints"] = graph_hints
        return [{"role": "system", "content": "x"}, {"role": "user", "content": "y"}]

    monkeypatch.setattr(step7_candidates.cand_prompt, "build_messages", fake_build_messages)

    client = AsyncMock()
    client.chat_json.return_value = [{"name": "Pneumonia", "initial_rationale": "cough"}]

    hints = [GraphHint(source_name="cough", related_name="Pneumonia", relationship_type="ASSOCIATED_WITH")]
    categorized = CategorizedEntities(symptoms=["cough"])

    result = await step7_candidates.generate_candidates(categorized, client, graph_hints=hints)

    assert captured["graph_hints"] == hints
    assert result == [{"name": "Pneumonia", "initial_rationale": "cough"}]


@pytest.mark.asyncio
async def test_generate_candidates_defaults_to_no_hints():
    from app.pipeline import step7_candidates
    from app.schemas import CategorizedEntities

    client = AsyncMock()
    client.chat_json.return_value = []

    result = await step7_candidates.generate_candidates(CategorizedEntities(diseases=["Flu"]), client)

    assert result == [{"name": "Flu", "initial_rationale": "Explicitly mentioned in note."}]


@pytest.mark.asyncio
async def test_generate_candidates_does_not_skip_when_only_other_bucket_has_entities():
    # Regression test: when step 5's categorization fails (e.g. a truncated LLM
    # response), everything lands in `other` -- candidate generation must still
    # run instead of collapsing to zero candidates just because
    # symptoms/findings/diseases are all empty.
    from app.pipeline import step7_candidates
    from app.schemas import CategorizedEntities

    client = AsyncMock()
    client.chat_json.return_value = [{"name": "Chronic kidney disease", "initial_rationale": "from other bucket"}]

    categorized = CategorizedEntities(other=["reduced appetite", "generalized fatigue"])
    result = await step7_candidates.generate_candidates(categorized, client)

    client.chat_json.assert_awaited_once()
    assert result == [{"name": "Chronic kidney disease", "initial_rationale": "from other bucket"}]


@pytest.mark.asyncio
async def test_generate_candidates_passes_other_bucket_to_prompt(monkeypatch):
    from app.pipeline import step7_candidates
    from app.schemas import CategorizedEntities

    captured = {}

    def fake_build_messages(symptoms, findings, diseases_mentioned, other=None, graph_hints=None):
        captured["other"] = other
        return [{"role": "system", "content": "x"}, {"role": "user", "content": "y"}]

    monkeypatch.setattr(step7_candidates.cand_prompt, "build_messages", fake_build_messages)

    client = AsyncMock()
    client.chat_json.return_value = []

    categorized = CategorizedEntities(other=["diabetes mellitus"])
    await step7_candidates.generate_candidates(categorized, client)

    assert captured["other"] == ["diabetes mellitus"]


@pytest.mark.asyncio
async def test_generate_candidates_still_skips_when_truly_nothing_available():
    from app.pipeline import step7_candidates
    from app.schemas import CategorizedEntities

    client = AsyncMock()
    result = await step7_candidates.generate_candidates(CategorizedEntities(), client)

    client.chat_json.assert_not_awaited()
    assert result == []
