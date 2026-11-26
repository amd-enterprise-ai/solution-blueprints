# Copyright © Advanced Micro Devices, Inc., or its affiliates.
#
# SPDX-License-Identifier: MIT

from unittest.mock import AsyncMock, MagicMock

import pytest


def _make_record(**kwargs):
    record = MagicMock()
    record.__getitem__.side_effect = kwargs.__getitem__
    record.get = kwargs.get
    return record


@pytest.mark.asyncio
async def test_neighbors_2hop_groups_by_start_cui():
    from app.clients.neo4j_client import Neighbor, Neo4jClient

    fake_records = [
        _make_record(
            start_cui="A", related_cui="B", related_name="finding B", relationship_type="ASSOCIATED_WITH", hop=1
        ),
        _make_record(start_cui="A", related_cui="C", related_name="disorder C", relationship_type="DUE_TO", hop=2),
        _make_record(start_cui="D", related_cui="B", related_name="finding B", relationship_type="IS_A", hop=1),
    ]

    fake_result = AsyncMock()
    fake_result.__aiter__.return_value = iter(fake_records)

    fake_session = AsyncMock()
    fake_session.run.return_value = fake_result
    fake_session.__aenter__.return_value = fake_session
    fake_session.__aexit__.return_value = False

    fake_driver = MagicMock()
    fake_driver.session.return_value = fake_session

    client = Neo4jClient("bolt://x", "neo4j", "pw")
    client._driver = fake_driver  # bypass real driver construction

    result = await client.neighbors_2hop(["A", "D"])

    assert result["A"] == [
        Neighbor(cui="B", name="finding B", relationship_type="ASSOCIATED_WITH", hops=1),
        Neighbor(cui="C", name="disorder C", relationship_type="DUE_TO", hops=2),
    ]
    assert result["D"] == [Neighbor(cui="B", name="finding B", relationship_type="IS_A", hops=1)]

    fake_session.run.assert_awaited_once()
    call_args = fake_session.run.call_args
    assert call_args.kwargs["cuis"] == ["A", "D"]


@pytest.mark.asyncio
async def test_neighbors_2hop_empty_input_skips_query():
    from app.clients.neo4j_client import Neo4jClient

    client = Neo4jClient("bolt://x", "neo4j", "pw")
    client._driver = MagicMock()  # would raise if .session() were called

    result = await client.neighbors_2hop([])

    assert result == {}
    client._driver.session.assert_not_called()


@pytest.mark.asyncio
async def test_concepts_exist_returns_only_found_cuis():
    from app.clients.neo4j_client import Neo4jClient

    fake_records = [_make_record(cui="A"), _make_record(cui="D")]

    fake_result = AsyncMock()
    fake_result.__aiter__.return_value = iter(fake_records)

    fake_session = AsyncMock()
    fake_session.run.return_value = fake_result
    fake_session.__aenter__.return_value = fake_session
    fake_session.__aexit__.return_value = False

    fake_driver = MagicMock()
    fake_driver.session.return_value = fake_session

    client = Neo4jClient("bolt://x", "neo4j", "pw")
    client._driver = fake_driver

    # "A" and "D" exist, "MISSING" doesn't -- the query only returns rows for matches
    result = await client.concepts_exist(["A", "D", "MISSING"])

    assert result == {"A", "D"}


@pytest.mark.asyncio
async def test_concepts_exist_empty_input_skips_query():
    from app.clients.neo4j_client import Neo4jClient

    client = Neo4jClient("bolt://x", "neo4j", "pw")
    client._driver = MagicMock()

    result = await client.concepts_exist([])

    assert result == set()
    client._driver.session.assert_not_called()


@pytest.mark.asyncio
async def test_get_concept_returns_metadata_when_found():
    from app.clients.neo4j_client import ConceptInfo, Neo4jClient

    fake_records = [
        _make_record(cui="A", preferred_name="Pneumonia", synonyms=["Lung infection"]),
    ]

    fake_result = AsyncMock()
    fake_result.__aiter__.return_value = iter(fake_records)

    fake_session = AsyncMock()
    fake_session.run.return_value = fake_result
    fake_session.__aenter__.return_value = fake_session
    fake_session.__aexit__.return_value = False

    fake_driver = MagicMock()
    fake_driver.session.return_value = fake_session

    client = Neo4jClient("bolt://x", "neo4j", "pw")
    client._driver = fake_driver

    result = await client.get_concept("A")

    assert result == ConceptInfo(cui="A", preferred_name="Pneumonia", synonyms=["Lung infection"])
    fake_session.run.assert_awaited_once()
    call_args = fake_session.run.call_args
    assert call_args.kwargs["cui"] == "A"


@pytest.mark.asyncio
async def test_get_concept_returns_none_when_not_found():
    from app.clients.neo4j_client import Neo4jClient

    fake_result = AsyncMock()
    fake_result.__aiter__.return_value = iter([])

    fake_session = AsyncMock()
    fake_session.run.return_value = fake_result
    fake_session.__aenter__.return_value = fake_session
    fake_session.__aexit__.return_value = False

    fake_driver = MagicMock()
    fake_driver.session.return_value = fake_session

    client = Neo4jClient("bolt://x", "neo4j", "pw")
    client._driver = fake_driver

    result = await client.get_concept("MISSING")

    assert result is None


@pytest.mark.asyncio
async def test_get_concept_defaults_null_synonyms_to_empty_list():
    from app.clients.neo4j_client import Neo4jClient

    fake_records = [_make_record(cui="A", preferred_name="Pneumonia", synonyms=None)]

    fake_result = AsyncMock()
    fake_result.__aiter__.return_value = iter(fake_records)

    fake_session = AsyncMock()
    fake_session.run.return_value = fake_result
    fake_session.__aenter__.return_value = fake_session
    fake_session.__aexit__.return_value = False

    fake_driver = MagicMock()
    fake_driver.session.return_value = fake_session

    client = Neo4jClient("bolt://x", "neo4j", "pw")
    client._driver = fake_driver

    result = await client.get_concept("A")

    assert result.synonyms == []


@pytest.mark.asyncio
async def test_verify_connectivity_calls_driver():
    from app.clients.neo4j_client import Neo4jClient

    fake_driver = MagicMock()
    fake_driver.verify_connectivity = AsyncMock()

    client = Neo4jClient("bolt://x", "neo4j", "pw")
    client._driver = fake_driver

    await client.verify_connectivity()

    fake_driver.verify_connectivity.assert_awaited_once()


@pytest.mark.asyncio
async def test_verify_connectivity_propagates_errors():
    from app.clients.neo4j_client import Neo4jClient

    fake_driver = MagicMock()
    fake_driver.verify_connectivity = AsyncMock(side_effect=RuntimeError("boom"))

    client = Neo4jClient("bolt://x", "neo4j", "pw")
    client._driver = fake_driver

    with pytest.raises(RuntimeError):
        await client.verify_connectivity()


@pytest.mark.asyncio
async def test_neighbors_1hop_uses_bounded_direct_neighbor_query():
    from app.clients.neo4j_client import _QUERY_1HOP, Neighbor, Neo4jClient

    fake_records = [
        _make_record(start_cui="A", related_cui="B", related_name="finding B", relationship_type="IS_A", hop=1),
    ]
    fake_result = AsyncMock()
    fake_result.__aiter__.return_value = iter(fake_records)

    fake_session = AsyncMock()
    fake_session.run.return_value = fake_result
    fake_session.__aenter__.return_value = fake_session
    fake_session.__aexit__.return_value = False

    fake_driver = MagicMock()
    fake_driver.session.return_value = fake_session

    client = Neo4jClient("bolt://x", "neo4j", "pw")
    client._driver = fake_driver

    result = await client.neighbors_1hop(["A", "Z"], limit_per_cui=150)

    assert result == {"A": [Neighbor(cui="B", name="finding B", relationship_type="IS_A", hops=1)], "Z": []}
    query = fake_session.run.call_args.args[0]
    assert query == _QUERY_1HOP
    assert "LIMIT $limit" in query
    assert "-[]-(:Concept)-" not in query  # no 2-hop expansion
    assert fake_session.run.call_args.kwargs == {"cuis": ["A", "Z"], "limit": 150}


@pytest.mark.asyncio
async def test_neighbors_1hop_empty_input_skips_query():
    from app.clients.neo4j_client import Neo4jClient

    client = Neo4jClient("bolt://x", "neo4j", "pw")
    client._driver = MagicMock()

    assert await client.neighbors_1hop([], limit_per_cui=150) == {}
    client._driver.session.assert_not_called()
