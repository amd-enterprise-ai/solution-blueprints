# Copyright © Advanced Micro Devices, Inc., or its affiliates.
#
# SPDX-License-Identifier: MIT

import json
import sys
import types
from pathlib import Path

sys.path.insert(0, str(Path(__file__).parents[1] / "src"))

# The contract helpers do not need document loading. Avoid importing optional
# native loader dependencies during this focused unit test.
loaders = types.ModuleType("langchain_community.document_loaders")
loaders.TextLoader = object  # type: ignore[attr-defined]
community = types.ModuleType("langchain_community")
community.document_loaders = loaders  # type: ignore[attr-defined]
sys.modules["langchain_community"] = community
sys.modules["langchain_community.document_loaders"] = loaders

from langchain_core.messages import AIMessage  # noqa: E402

from utils import (  # noqa: E402
    distance_to_relevance,
    final_event,
    format_retrieval_records,
    parse_retrieval_records,
    stream_agent_events,
)


def test_final_event_preserves_markdown_and_exposes_citations_and_stats():
    records = [
        {
            "citation_id": "CIT-abc123",
            "text": "The answer is supported.",
            "metadata": {"source": "guide.md", "page": 1},
            "score": 0.12,
        }
    ]

    event = final_event(
        "## Answer\n\n**Supported**\n\nSources: [CIT-abc123]",
        records,
        searches=2,
        retrieved_records=3,
        top_k=6,
    )

    assert event["type"] == "final"
    assert event["data"]["answer"] == "## Answer\n\n**Supported**"
    assert event["data"]["citations"] == [
        {
            "id": "CIT-abc123",
            "citation_id": "CIT-abc123",
            "source": "guide.md",
            "document": "guide.md",
            "page": 1,
            "page_start": None,
            "page_end": None,
            "chunk": "The answer is supported.",
            "text": "The answer is supported.",
            "score": distance_to_relevance(0.12),
            "distance": 0.12,
            "metadata": {"source": "guide.md", "page": 1},
        }
    ]
    assert event["data"]["retrieval_stats"] == {
        "searches": 2,
        "retrieved_records": 3,
        "relevant_records": 1,
        "chunks": 1,
    }
    json.dumps(event)


def test_final_event_caps_citations_to_top_k():
    records = [
        {
            "citation_id": f"CIT-{index:012x}",
            "text": f"chunk {index}",
            "metadata": {"source": "doc.txt", "page": index},
            "score": 0.1 * index,
        }
        for index in range(1, 11)
    ]
    event = final_event("Answer", records, searches=3, retrieved_records=10, top_k=6)
    assert len(event["data"]["citations"]) == 6
    assert event["data"]["citations"][0]["citation_id"] == "CIT-000000000001"


def test_retrieval_parser_keeps_legacy_plain_text_compatible():
    records = parse_retrieval_records("legacy retrieval text")

    assert records == [
        {
            "text": "legacy retrieval text",
            "metadata": {"source": "unknown"},
            "citation_id": "CIT-legacy",
        }
    ]


def test_page_range_provenance_is_prompt_and_final_event_compatible():
    records = [
        {
            "citation_id": "CIT-cross-page",
            "text": "continued across the page boundary",
            "metadata": {"source": "manual.pdf", "page_start": 1, "page_end": 2},
        },
        {
            "citation_id": "CIT-single-page",
            "text": "one page",
            "metadata": {"source": "manual.pdf", "page": 3, "page_start": 3, "page_end": 3},
        },
    ]

    formatted = format_retrieval_records(records)
    assert "manual.pdf, pages 2-3" in formatted
    assert "manual.pdf, page 4" in formatted

    event = final_event("Answer [CIT-cross-page]", records, searches=1, retrieved_records=2, top_k=6)
    assert event["data"]["citations"][0]["page_start"] == 1
    assert event["data"]["citations"][0]["page_end"] == 2
    assert "[CIT-cross-page]" not in event["data"]["answer"]


def test_stream_emits_typed_final_event_without_marker():
    class FakeGraph:
        async def astream(self, *_args, **_kwargs):
            yield "values", {
                "search_count": 1,
                "top_k": 6,
                "context_pool": [{"text": "fact", "citation_id": "CIT-1", "metadata": {}}],
                "relevant_contexts": [{"text": "fact", "citation_id": "CIT-1", "metadata": {}}],
            }
            yield "updates", {"reasoner": {"messages": [AIMessage(content="**Fact** [CIT-1]")]}}

    async def collect():
        return [event async for event in stream_agent_events(FakeGraph(), {"top_k": 6}, recursion_limit=5)]

    import asyncio

    events = asyncio.run(collect())
    assert events[-1]["type"] == "final"
    assert events[-1]["data"]["answer"] == "**Fact**"
    assert "**Final Answer:**" not in json.dumps(events)
