# Copyright © Advanced Micro Devices, Inc., or its affiliates.
#
# SPDX-License-Identifier: MIT

"""
Search providers for the research stage.

Two providers, both returning Tavily-shaped results so the rest of the
pipeline is agnostic to which one is active:

- OfflineSearchProvider serves the bundled corpus in offline_sources.yaml and
  needs no account or network access.
- TavilySearchProvider calls the Tavily web-search API and falls back to the
  offline provider if the API fails.
"""

import logging
import re
import time
from pathlib import Path
from typing import Any, Dict, List, Optional

import yaml

logger = logging.getLogger(__name__)

MODE_TAVILY = "tavily"
MODE_OFFLINE = "offline"
MODE_TAVILY_DEGRADED = "tavily-degraded"

# Seconds to serve the bundled corpus after a Tavily failure before retrying.
DEGRADED_RETRY_SECONDS = 180

# Minimum length for a query token to count.
MIN_TOKEN_LENGTH = 2

# Field weights when scoring a corpus entry against a query.
WEIGHT_KEYWORD = 3
WEIGHT_TITLE = 2
WEIGHT_CONTENT = 1

# Minimum number of shared keyword tokens for a corpus entry to match.
MIN_KEYWORD_HITS = 2

# Minimum normalised score for a corpus entry to match.
RELEVANCE_FLOOR = 0.10


def _tokenize(text: str) -> set:
    """Lowercase alphanumeric tokens of at least MIN_TOKEN_LENGTH characters."""
    return {t for t in re.findall(r"[a-z0-9]+", text.lower()) if len(t) >= MIN_TOKEN_LENGTH}


def mode_status(mode: str) -> str:
    """Short status line for the UI, following the repo's status-chip convention."""
    return {
        MODE_TAVILY: "🟢 Live web search (Tavily)",
        MODE_OFFLINE: "🔵 Offline demo mode, bundled sample sources",
        MODE_TAVILY_DEGRADED: "🟠 Tavily unavailable, fell back to bundled sample sources",
    }.get(mode, mode)


def research_note(mode: str) -> Optional[str]:
    """Provenance line embedded in the compiled report; None in live mode."""
    if mode == MODE_OFFLINE:
        return (
            "Generated in offline demo mode. Research for this report came from a small "
            "bundled set of AMD sources, not live web search. Configure a Tavily API key "
            "for current, broader results."
        )
    if mode == MODE_TAVILY_DEGRADED:
        return (
            "Generated in offline demo mode after live web search failed. Research for this "
            "report came from a small bundled set of AMD sources. Check the Tavily API key "
            "and network access."
        )
    return None


def run_research_note(provider: "SearchProvider", fallback_uses_at_start: int) -> Optional[str]:
    """
    Provenance line for one completed report.

    Reports the degraded note when the bundled corpus served any query during
    the run, including when the provider has since recovered to live search.
    """
    if provider.mode == MODE_OFFLINE:
        return research_note(MODE_OFFLINE)
    if provider.fallback_uses > fallback_uses_at_start:
        return research_note(MODE_TAVILY_DEGRADED)
    return None


class SearchProvider:
    """Interface for a research backend."""

    mode: str = MODE_OFFLINE

    # Number of queries this provider has served from the bundled corpus after a
    # live search failed.
    fallback_uses: int = 0

    async def search(
        self,
        query: str,
        topic: str = "general",
        days: Optional[int] = None,
        max_results: int = 5,
    ) -> Dict[str, Any]:
        raise NotImplementedError


class OfflineSearchProvider(SearchProvider):
    """
    Serves a bundled corpus of pre-captured sources, matched by keyword overlap.

    Results use the same {"results": [{"title", "url", "content"}]} shape as the
    Tavily API so downstream formatting is identical in both modes.
    """

    mode = MODE_OFFLINE

    def __init__(self, corpus_path: Optional[Path] = None):
        if corpus_path is None:
            corpus_path = Path(__file__).parent / "offline_sources.yaml"
        self.corpus_path = corpus_path
        self.sources = self._load_corpus(corpus_path)

    @staticmethod
    def _load_corpus(corpus_path: Path) -> List[dict]:
        if not corpus_path.exists():
            logger.error("Offline corpus not found at %s - offline research will return no results", corpus_path)
            return []

        with open(corpus_path, "r") as f:
            data = yaml.safe_load(f) or {}

        sources = data.get("sources") or []
        for source in sources:
            # str() because YAML parses bare numeric keywords (e.g. 9005) as ints.
            source["_keyword_tokens"] = _tokenize(" ".join(str(k) for k in source.get("keywords", [])))
            source["_title_tokens"] = _tokenize(source.get("title", ""))
            source["_content_tokens"] = _tokenize(source.get("content", ""))

        logger.info("Loaded %d offline sources from %s", len(sources), corpus_path)
        return sources

    @staticmethod
    def _score(query_tokens: set, source: dict) -> float:
        """
        Normalised 0..1 relevance of a corpus entry to a query.

        Each query token scores once, at the weight of the strongest field it
        appears in, then the total is divided by the best achievable score.
        """
        if not query_tokens:
            return 0.0

        total = 0
        for token in query_tokens:
            if token in source["_keyword_tokens"]:
                total += WEIGHT_KEYWORD
            elif token in source["_title_tokens"]:
                total += WEIGHT_TITLE
            elif token in source["_content_tokens"]:
                total += WEIGHT_CONTENT

        return total / (len(query_tokens) * WEIGHT_KEYWORD)

    async def search(
        self,
        query: str,
        topic: str = "general",
        days: Optional[int] = None,
        max_results: int = 5,
    ) -> Dict[str, Any]:
        query_tokens = _tokenize(query)

        scored = []
        for source in self.sources:
            score = self._score(query_tokens, source)
            keyword_hits = len(query_tokens & source["_keyword_tokens"])
            if score >= RELEVANCE_FLOOR and keyword_hits >= MIN_KEYWORD_HITS:
                scored.append((score, source))

        scored.sort(key=lambda pair: pair[0], reverse=True)
        top = scored[:max_results]

        if not top:
            logger.info("Offline search: no corpus entry above relevance floor for %r", query)
            return {"results": []}

        logger.info("Offline search: %d/%d corpus entries matched %r", len(top), len(self.sources), query)
        return {
            "results": [
                {
                    "title": source.get("title", "Untitled"),
                    "url": source.get("url", ""),
                    "content": source.get("content", ""),
                }
                for _, source in top
            ]
        }


class TavilySearchProvider(SearchProvider):
    """
    Calls the Tavily web-search API, falling back to the bundled corpus.

    On a failure the provider switches to the offline corpus and sets `mode` to
    MODE_TAVILY_DEGRADED. After DEGRADED_RETRY_SECONDS it tries Tavily again and
    returns to MODE_TAVILY once a call succeeds.
    """

    def __init__(self, api_key: str, fallback: OfflineSearchProvider):
        from tavily import AsyncTavilyClient

        self.client = AsyncTavilyClient(api_key=api_key)
        self.fallback = fallback
        self.mode = MODE_TAVILY
        self.fallback_uses = 0
        self._degraded_since: Optional[float] = None

    def _should_retry(self) -> bool:
        """True once the cool-off since the last failure has elapsed."""
        if self._degraded_since is None:
            return True
        return (time.monotonic() - self._degraded_since) >= DEGRADED_RETRY_SECONDS

    async def search(
        self,
        query: str,
        topic: str = "general",
        days: Optional[int] = None,
        max_results: int = 5,
    ) -> Dict[str, Any]:
        if self.mode == MODE_TAVILY_DEGRADED and not self._should_retry():
            self.fallback_uses += 1
            return await self.fallback.search(query, topic=topic, days=days, max_results=max_results)

        params: Dict[str, Any] = {"topic": topic, "max_results": max_results}
        if topic == "news" and days is not None:
            params["days"] = days

        try:
            results = await self.client.search(query=query, **params)
        except Exception as e:
            first_failure = self.mode != MODE_TAVILY_DEGRADED
            self.mode = MODE_TAVILY_DEGRADED
            self._degraded_since = time.monotonic()
            logger.log(
                logging.ERROR if first_failure else logging.WARNING,
                "Tavily search failed (%s): %s. Serving the bundled offline corpus and "
                "retrying Tavily in %ds. Check config.tavily.apiKey and network egress.",
                type(e).__name__,
                e,
                DEGRADED_RETRY_SECONDS,
            )
            self.fallback_uses += 1
            return await self.fallback.search(query, topic=topic, days=days, max_results=max_results)

        if self.mode == MODE_TAVILY_DEGRADED:
            logger.info("Tavily reachable again - resuming live web search")
            self.mode = MODE_TAVILY
            self._degraded_since = None
        return results
