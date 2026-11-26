# Copyright © Advanced Micro Devices, Inc., or its affiliates.
#
# SPDX-License-Identifier: MIT

from unittest.mock import AsyncMock

import pytest


def _entity(canonical, cui):
    from app.schemas import NormalizedEntity

    return NormalizedEntity(canonical=canonical, label="x", variants=[canonical], mention_count=1, cui=cui)


@pytest.mark.asyncio
async def test_build_graph_context_resolves_cuis_and_queries():
    from app.clients.neo4j_client import Neighbor
    from app.pipeline.step6_graph_context import build_graph_context
    from app.schemas import CategorizedEntities

    categorized = CategorizedEntities(symptoms=["cough"], diseases=[], findings=[], procedures=[])
    normalized = [_entity("cough", "C123")]

    client = AsyncMock()
    client.neighbors_2hop.return_value = {
        "C123": [Neighbor(cui="C456", name="Pneumonia", relationship_type="ASSOCIATED_WITH", hops=1)],
    }

    hints = await build_graph_context(categorized, normalized, client)

    client.neighbors_2hop.assert_awaited_once_with(["C123"])
    assert len(hints) == 1
    assert hints[0].source_name == "cough"
    assert hints[0].related_name == "Pneumonia"
    assert hints[0].relationship_type == "ASSOCIATED_WITH"


@pytest.mark.asyncio
async def test_build_graph_context_includes_other_bucket_entities():
    # step5's own docstring documents `other` as real clinical entities that
    # just don't fit the first four buckets (comorbidities, risk factors,
    # etc.) -- not junk. They must take part in the CUI lookup, so they can
    # contribute graph hints whenever a real CUI match exists for them.
    from app.clients.neo4j_client import Neighbor
    from app.pipeline.step6_graph_context import build_graph_context
    from app.schemas import CategorizedEntities

    categorized = CategorizedEntities(symptoms=["cough"], other=["diabetes mellitus"])
    normalized = [_entity("cough", "C123"), _entity("diabetes mellitus", "C999")]

    client = AsyncMock()
    client.neighbors_2hop.return_value = {
        "C123": [Neighbor(cui="C456", name="Pneumonia", relationship_type="ASSOCIATED_WITH", hops=1)],
        "C999": [Neighbor(cui="C789", name="Nephropathy", relationship_type="CAUSES", hops=1)],
    }

    hints = await build_graph_context(categorized, normalized, client)

    client.neighbors_2hop.assert_awaited_once_with(["C123", "C999"])
    related_names = {h.related_name for h in hints}
    assert related_names == {"Pneumonia", "Nephropathy"}


@pytest.mark.asyncio
async def test_build_graph_context_returns_empty_when_client_is_none():
    from app.pipeline.step6_graph_context import build_graph_context
    from app.schemas import CategorizedEntities

    hints = await build_graph_context(CategorizedEntities(symptoms=["cough"]), [], None)

    assert hints == []


@pytest.mark.asyncio
async def test_build_graph_context_truncates_with_warning(caplog):
    from app.clients.neo4j_client import Neighbor
    from app.pipeline.step6_graph_context import build_graph_context
    from app.schemas import CategorizedEntities

    categorized = CategorizedEntities(symptoms=["cough"])
    normalized = [_entity("cough", "C123")]

    many_neighbors = [
        Neighbor(cui=f"C{i}", name=f"concept {i}", relationship_type="ASSOCIATED_WITH", hops=1) for i in range(100)
    ]
    client = AsyncMock()
    client.neighbors_2hop.return_value = {"C123": many_neighbors}

    with caplog.at_level("WARNING"):
        hints = await build_graph_context(categorized, normalized, client, max_hints=50)

    assert len(hints) == 50
    assert any("exceeded" in r.message for r in caplog.records)


@pytest.mark.asyncio
async def test_build_graph_context_swallows_query_errors():
    from app.pipeline.step6_graph_context import build_graph_context
    from app.schemas import CategorizedEntities

    categorized = CategorizedEntities(symptoms=["cough"])
    normalized = [_entity("cough", "C123")]

    client = AsyncMock()
    client.neighbors_2hop.side_effect = ConnectionError("neo4j unreachable")

    hints = await build_graph_context(categorized, normalized, client)

    assert hints == []
