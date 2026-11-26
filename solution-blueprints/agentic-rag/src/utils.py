# Copyright © Advanced Micro Devices, Inc., or its affiliates.
#
# SPDX-License-Identifier: MIT

import hashlib
import json
import logging
import os
import re
import time
from typing import Any, AsyncGenerator, Dict, List, Literal, Mapping, Optional, Sequence, TypedDict

import requests
from langchain_community.document_loaders import TextLoader
from pypdf import PdfReader

# This module is the single source of truth for shared utilities, prompt templates,
# and reusable components used across the entire Agentic RAG system.

# LOGGING:


def setup_logging(name: str):
    """Millisecond-precision logging for async TaskGroup debugging."""
    logger = logging.getLogger(name)
    if not logger.handlers:
        handler = logging.StreamHandler()
        formatter = logging.Formatter(
            "%(asctime)s.%(msecs)03d | %(levelname)s | [%(name)s] %(message)s",
            datefmt="%Y-%m-%d %H:%M:%S",
        )
        handler.setFormatter(formatter)
        logger.addHandler(handler)
        logger.setLevel(logging.INFO)
    return logger


logger = setup_logging("utils")

# HEALTH CHECK:


def get_service_health(mcp_url: str) -> bool:
    """Returns True if the MCP server process is reachable."""
    try:
        # Strip /mcp to hit the root endpoint; 404 is acceptable (the MCP
        # process is up even though it has no root route).
        health_url = mcp_url.replace("/mcp", "")
        response = requests.get(health_url, timeout=2)
        return response.status_code in [200, 404]
    except Exception:
        return False


# TEXT PROCESSING:

# Common English stop words filtered out during keyword extraction to improve retrieval quality.
# Not exhaustive - the `len(w) > 2` check in extract_key_terms() also filters short words
# like "a", "an", "as", "at", "be", "by", "do", "go", "if", "in", "is", "it", "no", "of",
# "on", "or", "so", "to", "up", "we".
STOP_WORDS = frozenset(
    {
        "the",
        "and",
        "for",
        "are",
        "can",
        "will",
        "have",
        "has",
        "had",
        "not",
        "but",
        "that",
        "this",
        "with",
        "from",
        "was",
        "were",
        "been",
        "what",
        "where",
        "when",
        "how",
        "who",
        "why",
        "your",
        "mine",
        "they",
        "them",
        "their",
        "about",
        "which",
        "after",
        "before",
        "each",
        "every",
        "some",
        "than",
        "then",
        "into",
        "also",
        "does",
        "did",
        "its",
        "our",
        "out",
        "would",
        "could",
        "should",
        "these",
        "those",
        "there",
        "here",
        "other",
        "more",
        "most",
        "only",
        "over",
        "such",
        "very",
        "just",
        "any",
        "all",
    }
)


def extract_key_terms(text: str) -> List[str]:
    """
    Extracts deduplicated, meaningful keywords from text.
    Used by the retrieval pipeline for logging and query analysis.
    """
    clean = "".join(c if c.isalnum() else " " for c in text.lower())  # Remove punctuation
    words = clean.split()
    important = [w for w in words if len(w) > 2 and w not in STOP_WORDS]  # Skip short/common words
    return list(dict.fromkeys(important))  # Deduplicate while preserving insertion order


def content_hash(text: str) -> str:
    """MD5 hash of text content - used for chunk deduplication in the DB."""
    return hashlib.md5(text.encode()).hexdigest()


# DOCUMENT LOADING:


def citation_id(
    source: str,
    page: Optional[int],
    chunk_index: int,
    text: str,
    page_start: Optional[int] = None,
    page_end: Optional[int] = None,
) -> str:
    """Return a deterministic citation identifier for a document chunk."""
    identity = (
        f"{source}\0{page if page is not None else ''}\0"
        f"{page_start if page_start is not None else ''}\0"
        f"{page_end if page_end is not None else ''}\0{chunk_index}\0{text}"
    )
    return f"CIT-{hashlib.sha1(identity.encode('utf-8')).hexdigest()[:12]}"


def load_docs(file_paths: List[str]) -> List[Dict[str, Any]]:
    """Load files while retaining their source and page metadata."""
    records: List[Dict[str, Any]] = []
    for path in file_paths:
        try:
            source = os.path.basename(path)
            if path.lower().endswith(".pdf"):
                reader = PdfReader(path)
                for page_index, page in enumerate(reader.pages):
                    records.append(
                        {
                            "text": page.extract_text() or "",
                            "metadata": {"source": source, "page": page_index},
                        }
                    )
            else:
                for document in TextLoader(path).load():
                    records.append(
                        {
                            "text": document.page_content,
                            "metadata": {"source": source},
                        }
                    )
            loaded_chars = sum(len(record["text"]) for record in records if record["metadata"]["source"] == source)
            logger.info("Loaded: %s (%d chars)", path, loaded_chars)
        except Exception as e:
            logger.error(f"IO Error on {path}: {e}")
    return records


def parse_retrieval_records(content: str) -> List[Dict[str, Any]]:
    """Decode MCP retrieval output, with a fallback for legacy plain text."""
    try:
        payload = json.loads(content)
        if isinstance(payload, list):
            records = []
            for item in payload:
                if isinstance(item, Mapping) and item.get("text") is not None:
                    records.append(dict(item))
            if records:
                return records
    except (TypeError, ValueError, json.JSONDecodeError) as exc:
        logger.debug("Failed to parse retrieval records as JSON; falling back to legacy text format: %s", exc)
    if not content or content.startswith("No relevant documents"):
        return []
    return [{"text": content, "metadata": {"source": "unknown"}, "citation_id": "CIT-legacy"}]


def format_retrieval_records(records: Sequence[Mapping[str, Any]]) -> str:
    """Format records for prompts while keeping citation and provenance visible."""
    formatted = []
    for record in records:
        metadata = record.get("metadata") or {}
        citation = record.get("citation_id", "CIT-unknown")
        source = metadata.get("source", "unknown")
        page_start = metadata.get("page_start")
        page_end = metadata.get("page_end")
        page = metadata.get("page")
        if page_start is not None and page_end is not None:
            start = int(page_start) + 1
            end = int(page_end) + 1
            page_text = f"page {start}" if start == end else f"pages {start}-{end}"
            location = f"{source}, {page_text}"
        elif page is not None:
            location = f"{source}, page {int(page) + 1}"
        else:
            location = str(source)
        formatted.append(f"[{citation} | {location}]\n{record.get('text', '')}")
    return "\n\n---\n\n".join(formatted)


class AgentEvent(TypedDict):
    """JSON-compatible event emitted by the agent stream."""

    type: Literal["trace", "final", "error"]
    data: Dict[str, Any]


def make_agent_event(event_type: Literal["trace", "final", "error"], data: Dict[str, Any]) -> AgentEvent:
    """Create the stable event envelope shared by the API and its clients."""
    return {"type": event_type, "data": data}


def distance_to_relevance(score: Any) -> Optional[float]:
    """Convert a retrieval distance (lower is better) into a 0-100 relevance score."""
    if score is None:
        return None
    try:
        distance = float(score)
    except (TypeError, ValueError):
        return None
    return round(max(0.0, min(100.0, 100.0 / (1.0 + max(0.0, distance)))), 1)


def _extract_cited_ids(answer: str) -> set[str]:
    return set(re.findall(r"\[CIT-[^\]]+\]", answer or ""))


def _strip_sources_footer(answer: str) -> str:
    """Remove a trailing 'Sources: ...' line so the UI can own citation display."""
    return re.sub(r"\n*Sources:\s*(?:\[CIT-[^\]]+\](?:,\s*)?)+\s*$", "", answer or "", flags=re.IGNORECASE).rstrip()


def final_event(
    answer: str,
    records: List[Mapping[str, Any]],
    searches: int,
    retrieved_records: int,
    top_k: int = 0,
) -> AgentEvent:
    """Build the terminal event; keep the answer readable and cap citation cards."""
    clean_answer = _strip_sources_footer(answer)
    clean_answer = re.sub(r"\s*\[CIT-[^\]]+\]", "", clean_answer).rstrip()

    ranked: List[Mapping[str, Any]] = []
    seen = set()
    for record in records:
        citation = str(record.get("citation_id", "CIT-unknown"))
        if citation in seen:
            continue
        seen.add(citation)
        ranked.append(record)

    def sort_key(record: Mapping[str, Any]) -> float:
        relevance = distance_to_relevance(record.get("score"))
        if relevance is None:
            return float("inf")
        return -relevance

    ranked.sort(key=sort_key)
    limit = top_k if top_k and top_k > 0 else len(ranked)
    ranked = ranked[:limit]

    citations = []
    for record in ranked:
        citation = str(record.get("citation_id", "CIT-unknown"))
        metadata = record.get("metadata") or {}
        text = record.get("text", "")
        citations.append(
            {
                "id": citation,
                "citation_id": citation,
                "source": metadata.get("source", "unknown"),
                "document": metadata.get("source", "unknown"),
                "page": metadata.get("page"),
                "page_start": metadata.get("page_start"),
                "page_end": metadata.get("page_end"),
                "chunk": text,
                "text": text,
                "score": distance_to_relevance(record.get("score")),
                "distance": record.get("score"),
                "metadata": metadata,
            }
        )
    return make_agent_event(
        "final",
        {
            "answer": clean_answer,
            "citations": citations,
            "retrieval_stats": {
                "searches": searches,
                "retrieved_records": retrieved_records,
                "relevant_records": len(records),
                "chunks": len(citations),
            },
        },
    )


# EMBEDDING (reusable across DB backends):


class RemoteEmbeddingFunction:
    """
    Calls an OpenAI-compatible embedding endpoint (e.g. vLLM).
    Implements both the ChromaDB EmbeddingFunction protocol and
    the LangChain Embeddings interface.
    """

    def __init__(self, url: str, model: str):
        self.url = url  # OpenAI-compatible /embeddings endpoint
        self.model = model  # Model name served by the endpoint (e.g. "intfloat/multilingual-e5-large-instruct")

    # ChromaDB protocol - called when Chroma needs to embed documents internally
    def __call__(self, input: List[str]) -> List[List[float]]:
        return self._embed(input)

    # LangChain protocol - called by LangChain's Chroma wrapper during add/search
    def embed_documents(self, texts: List[str]) -> List[List[float]]:
        return self._embed(texts)

    def embed_query(self, text: str) -> List[float]:
        # E5-instruct queries require a task instruction; passages stay raw.
        # See https://huggingface.co/intfloat/multilingual-e5-large-instruct
        if "e5" in self.model.lower() and "instruct" in self.model.lower():
            text = (
                "Instruct: Given a question, retrieve passages from the "
                "knowledge base that answer it\nQuery: " + text
            )
        return self._embed([text])[0]

    def _embed(self, texts: List[str]) -> List[List[float]]:
        from rag_config import BACKOFF_FACTOR, INITIAL_DELAY, MAX_RETRIES, get_embed_tokenizer

        # Defensive truncation: caps each input under the embedding model's max
        # tokens so a single oversize string can't crash the whole batch.
        tok = get_embed_tokenizer()
        if tok is not None:
            from rag_config import EMBED_MAX_TOKENS

            budget = EMBED_MAX_TOKENS - 16  # margin for special / instruction tokens
            truncated: List[str] = []
            for t in texts:
                ids = tok.encode(t, add_special_tokens=False)
                if len(ids) > budget:
                    t = tok.decode(ids[:budget], skip_special_tokens=True)
                truncated.append(t)
            texts = truncated

        payload = {"model": self.model, "input": texts}
        delay = INITIAL_DELAY
        for attempt in range(1, MAX_RETRIES + 1):
            try:
                resp = requests.post(self.url, json=payload, timeout=60)
                resp.raise_for_status()
                return [item["embedding"] for item in resp.json()["data"]]
            except requests.RequestException:
                if attempt == MAX_RETRIES:
                    raise
                logger.warning(
                    "Embedding request failed (attempt %d/%d), retrying in %.1fs", attempt, MAX_RETRIES, delay
                )
                time.sleep(delay)
                delay *= BACKOFF_FACTOR
        raise RuntimeError("Unreachable")


# TIMEOUT CONSTANTS (seconds):

SESSION_INIT_TIMEOUT = 30.0
LLM_REQUEST_TIMEOUT = 60.0
COMPLETENESS_CHECK_TIMEOUT = 10.0
GRADER_TIMEOUT = 15.0
RETRIEVAL_TIMEOUT = 20.0

# TRUNCATION LIMITS (characters):

COMPLETENESS_CONTEXT_LIMIT = 4000
GRADER_TEXT_LIMIT = 8000
GRADER_CHUNK_LIMIT = 2000  # Per-chunk character limit when grading individual passages
FOUND_PREVIEW_LIMIT = 300
RETRIEVAL_PREVIEW_LIMIT = 75


# LLM RESPONSE HELPERS (used by rag_agent.py):


def strip_tool_calls(response) -> None:
    """Remove accidental tool_calls from an LLM response (defensive).

    Sometimes the LLM emits tool_calls alongside a text answer.
    If we don't strip them, LangGraph routes to 'retrieve' instead of END,
    causing an infinite loop.
    """
    if hasattr(response, "tool_calls"):
        response.tool_calls = []
    if hasattr(response, "additional_kwargs") and "tool_calls" in response.additional_kwargs:
        del response.additional_kwargs["tool_calls"]


# STREAM DISPATCH (used by rag_agent.py):


async def stream_agent_events(
    agent_app, initial_input: Dict[str, Any], recursion_limit: int
) -> AsyncGenerator[AgentEvent, None]:
    """Stream graph execution events as JSON-compatible typed envelopes.

    Handles both "values" events (state snapshots for tracking search_count)
    and "updates" events (per-node diffs for trace display).
    """
    search_count = 0
    latest_state: Dict[str, Any] = dict(initial_input)

    async for mode, event in agent_app.astream(
        initial_input, stream_mode=["updates", "values"], config={"recursion_limit": recursion_limit}
    ):
        if mode == "values":
            latest_state = event
            search_count = event.get("search_count", 0)
            continue

        if mode == "updates":
            node_name = list(event.keys())[0]
            update_data = event[node_name]

            if node_name == "reasoner":
                # Surface the completeness check verdict if present
                verdict = update_data.get("completeness_verdict", "")
                if verdict:
                    yield make_agent_event(
                        "trace",
                        {"event": "completeness", "data": {"verdict": verdict}},
                    )

                if "messages" in update_data:
                    msg = update_data["messages"][-1]

                    if msg.content and hasattr(msg, "tool_calls") and msg.tool_calls:
                        yield make_agent_event(
                            "trace",
                            {
                                "event": "reflection",
                                "data": {"suggestion": msg.content, "failed_attempts": search_count},
                            },
                        )

                    if not (hasattr(msg, "tool_calls") and msg.tool_calls):
                        yield final_event(
                            str(msg.content),
                            latest_state.get("relevant_contexts", []),
                            latest_state.get("search_count", search_count),
                            len(latest_state.get("context_pool", [])),
                            top_k=int(latest_state.get("top_k") or 0),
                        )
                    else:
                        yield make_agent_event(
                            "trace",
                            {
                                "event": "status",
                                "data": {"message": f"Executing search... (Attempt {search_count + 1})"},
                            },
                        )

            elif node_name == "tool_executor":
                if "messages" in update_data:
                    content = update_data["messages"][0].content
                    preview = (
                        (content[:RETRIEVAL_PREVIEW_LIMIT] + "...")
                        if len(content) > RETRIEVAL_PREVIEW_LIMIT
                        else content
                    )
                    yield make_agent_event(
                        "trace",
                        {
                            "event": "retrieval",
                            "data": {"query": f"Fetched {len(content)} chars: {preview}"},
                        },
                    )

            elif node_name == "grader":
                relevance = update_data.get("relevance", "unknown")
                is_rel = relevance == "yes"
                yield make_agent_event(
                    "trace",
                    {
                        "event": "grader",
                        "data": {"is_relevant": is_rel, "reason": f"Verdict: {relevance.upper()}"},
                    },
                )
