# Copyright © Advanced Micro Devices, Inc., or its affiliates.
#
# SPDX-License-Identifier: MIT

from unittest.mock import AsyncMock

import pytest


def _entity(canonical, negated=False):
    from app.schemas import NormalizedEntity

    return NormalizedEntity(canonical=canonical, label="x", variants=[canonical], mention_count=1, negated=negated)


@pytest.mark.asyncio
async def test_categorize_entities_uses_floor_max_tokens_for_small_lists():
    from app.pipeline.step5_categorize import categorize_entities

    entities = [_entity("cough")]
    client = AsyncMock()
    client.chat_json.return_value = {
        "symptoms": ["cough"],
        "diseases": [],
        "findings": [],
        "procedures": [],
        "irrelevant": [],
    }

    await categorize_entities(entities, client)

    _, kwargs = client.chat_json.call_args
    assert kwargs["max_tokens"] >= 2048


@pytest.mark.asyncio
async def test_categorize_entities_scales_max_tokens_up_for_large_lists_but_caps_it():
    from app.pipeline.step5_categorize import categorize_entities

    # Regression test: a note with ~120+ extracted entities overflows a flat
    # max_tokens=1024, truncating the LLM's JSON response mid-array.
    entities = [_entity(f"entity-{i}") for i in range(200)]
    client = AsyncMock()
    client.chat_json.return_value = {
        "symptoms": [],
        "diseases": [],
        "findings": [],
        "procedures": [],
        "irrelevant": [],
    }

    await categorize_entities(entities, client)

    _, kwargs = client.chat_json.call_args
    assert kwargs["max_tokens"] > 2048
    assert kwargs["max_tokens"] <= 4096


@pytest.mark.asyncio
async def test_categorize_entities_falls_back_to_other_on_parse_error():
    from app.pipeline.step5_categorize import categorize_entities

    entities = [_entity("cough"), _entity("fever")]
    client = AsyncMock()
    client.chat_json.side_effect = ValueError("boom")

    result = await categorize_entities(entities, client)

    assert set(result.other) == {"cough", "fever"}
    assert result.symptoms == []
    assert result.diseases == []


@pytest.mark.asyncio
async def test_categorize_entities_returns_empty_for_no_entities():
    from app.pipeline.step5_categorize import categorize_entities

    client = AsyncMock()
    result = await categorize_entities([], client)

    assert result.symptoms == []
    assert result.other == []
    client.chat_json.assert_not_awaited()
