# Copyright © Advanced Micro Devices, Inc., or its affiliates.
#
# SPDX-License-Identifier: MIT

# Utility functions for report generation

import asyncio
import json
import logging
import re
from typing import Any, List, Optional, Type

from pydantic import BaseModel, ValidationError

logger = logging.getLogger(__name__)


# Research context used when no sources were found.
NO_SOURCES_CONTEXT = (
    "No research sources are available for this section. Write it from general "
    "knowledge only. Do NOT include a Sources section, citations, or any URLs."
)


# ============================================
# JSON Extraction and Parsing
# ============================================


def extract_json_from_response(text: str) -> Optional[dict]:
    """
    Extract JSON from LLM response, handling markdown code blocks and mixed text.
    This is a workaround for models that don't reliably return pure JSON.

    Args:
        text: Response text that may contain JSON

    Returns:
        Parsed JSON dictionary, or None if extraction fails

    Example:
        >>> text = "Sure! Here's the JSON:\\n```json\\n{\\\"key\\\":\\\"value\\\"}\\n```"
        >>> extract_json_from_response(text)
        {'key': 'value'}
    """
    # Remove markdown code blocks if present
    if "```json" in text:
        start = text.find("```json") + 7
        end = text.find("```", start)
        if end != -1:
            text = text[start:end].strip()
    elif "```" in text:
        start = text.find("```") + 3
        end = text.find("```", start)
        if end != -1:
            text = text[start:end].strip()

    # Find JSON object in text
    if "{" in text and "}" in text:
        start = text.find("{")
        brace_count = 0
        end = start

        for i, char in enumerate(text[start:], start=start):
            if char == "{":
                brace_count += 1
            elif char == "}":
                brace_count -= 1
                if brace_count == 0:
                    end = i + 1
                    break

        if end > start:
            try:
                return json.loads(text[start:end])
            except json.JSONDecodeError as e:
                logger.warning(f"Failed to parse extracted JSON: {e}")

    # Try parsing whole text
    try:
        return json.loads(text)
    except json.JSONDecodeError:
        logger.warning("No valid JSON found in response")
        return None


def get_structured_output(llm: Any, prompt: str, schema: Type[BaseModel], max_retries: int = 3) -> Optional[BaseModel]:
    """
    Get structured output using prompt engineering workaround.
    This function works around the issue where `.with_structured_output()`
    returns None by using explicit prompting to force JSON output.

    Args:
        llm: LLM instance (ChatNVIDIA or similar)
        prompt: User prompt
        schema: Pydantic model class defining expected structure
        max_retries: Number of retry attempts

    Returns:
        Instance of schema, or None if parsing fails after all retries

    Example:
        >>> from di_models import Sections
        >>> llm = ChatNVIDIA(model="...", base_url="...")
        >>> result = get_structured_output(llm, "Generate sections...", Sections)
    """
    json_schema = schema.model_json_schema()
    system_prompt = f"""You are a helpful assistant that ALWAYS responds with valid JSON.

Your response MUST be a valid JSON object matching this exact schema:

{json.dumps(json_schema, indent=2)}

CRITICAL RULES:
1. Return ONLY the JSON object, no other text
2. Do not include markdown code fences (no ```)
3. All fields must match the schema exactly
4. Use the field descriptions to guide your output
5. Ensure the JSON is valid and parseable"""

    from langchain_core.messages import HumanMessage, SystemMessage

    messages = [SystemMessage(content=system_prompt), HumanMessage(content=prompt)]

    for attempt in range(max_retries):
        try:
            response = llm.invoke(messages)
            json_data = extract_json_from_response(response.content)

            if json_data is None:
                if attempt < max_retries - 1:
                    logger.warning(f"Attempt {attempt + 1}: No valid JSON, retrying...")
                    messages.append(response)
                    messages.append(
                        HumanMessage(content="Your response was not valid JSON. Please provide ONLY a JSON object.")
                    )
                    continue
                logger.error("Failed to get valid JSON after all retries")
                return None

            # Validate against schema
            return schema(**json_data)

        except ValidationError as e:
            logger.warning(f"Attempt {attempt + 1}: Validation error: {e}")
            if attempt < max_retries - 1:
                messages.append(response)
                messages.append(
                    HumanMessage(content=f"The JSON was invalid: {e}. Please fix it and provide valid JSON.")
                )
                continue
            logger.error("Failed to get valid schema after all retries")
            return None

        except Exception as e:
            logger.error(f"Unexpected error in get_structured_output: {e}")
            return None

    return None


# ============================================
# Web Search Utilities
# ============================================


def deduplicate_and_format_sources(search_results: List[dict], max_tokens_per_source: int = 1000) -> str:
    """
    Process and format Tavily search results, removing duplicates.
    Args:
        search_results: List of search result dictionaries from Tavily
        max_tokens_per_source: Maximum characters per source (approximates tokens)

    Returns:
        Formatted string of unique sources

    Example:
        >>> results = [{"url": "...", "title": "...", "content": "..."}]
        >>> formatted = deduplicate_and_format_sources(results)
    """
    seen_urls = set()
    unique_sources = []

    for result in search_results:
        url = result.get("url", "")
        if url and url not in seen_urls:
            seen_urls.add(url)
            unique_sources.append(
                {
                    "title": result.get("title", "Untitled"),
                    "url": url,
                    "content": result.get("content", "")[:max_tokens_per_source],
                }
            )

    # Format for LLM context
    formatted_parts = []
    for idx, source in enumerate(unique_sources, 1):
        formatted_parts.append(
            f"## Source {idx}: {source['title']}\n" f"URL: {source['url']}\n\n" f"{source['content']}\n"
        )

    return "\n".join(formatted_parts)


async def conduct_research(
    queries: List[str],
    search_provider: Any,
    topic: str = "general",
    days: Optional[int] = None,
    max_results: int = 5,
) -> str:
    """
    Run searches for all queries in parallel through the configured provider.
    Args:
        queries: List of search query strings
        search_provider: SearchProvider instance (live Tavily or offline corpus)
        topic: Search topic type ("general" or "news")
        days: Days back for news search (only for news topic)
        max_results: Maximum results per query

    Returns:
        Formatted string of deduplicated search results, or NO_SOURCES_CONTEXT
        when nothing was found

    Example:
        >>> from rge_search import OfflineSearchProvider
        >>> provider = OfflineSearchProvider()
        >>> results = await conduct_research(["AMD EPYC inference"], provider)
    """
    logger.info(f"Conducting research with {len(queries)} queries")

    try:
        tasks = [
            search_provider.search(query=query, topic=topic, days=days, max_results=max_results) for query in queries
        ]
        results = await asyncio.gather(*tasks, return_exceptions=True)

        all_results = []
        for i, result in enumerate(results):
            if isinstance(result, Exception):
                logger.error(f"Search query {i+1} failed: {result}")
                continue

            if isinstance(result, dict) and "results" in result:
                all_results.extend(result["results"])
            elif isinstance(result, list):
                all_results.extend(result)

        if not all_results:
            logger.warning("No search results returned - section will be written without research sources")
            return NO_SOURCES_CONTEXT

        logger.info(f"Research complete: {len(all_results)} total results")

        return deduplicate_and_format_sources(all_results)

    except Exception as e:
        logger.error(f"Research error: {e}")
        return NO_SOURCES_CONTEXT


# ============================================
# Text Processing Utilities
# ============================================


def format_prompt(template: str, **kwargs) -> str:
    """
    Format a prompt template with the given keyword arguments.

    Args:
        template: Prompt template string with {placeholders}
        **kwargs: Values to substitute into the template

    Returns:
        Formatted prompt string

    Raises:
        ValueError: If required template variables are missing

    Example:
        >>> prompt = format_prompt(
        ...     "Query: {section_topic}",
        ...     section_topic="Machine Learning"
        ... )
        'Query: Machine Learning'
    """
    try:
        return template.format(**kwargs)
    except KeyError as e:
        raise ValueError(f"Missing required template variable: {e}")


def strip_repeated_paragraphs(text: str) -> str:
    """
    Drop paragraphs the model has already emitted verbatim.

    Keeps the first occurrence only.
    """
    seen = set()
    kept = []
    dropped = 0

    for para in text.split("\n\n"):
        key = " ".join(para.split()).lower()
        # Short fragments (headings, table rows, list items) legitimately recur.
        if len(key) > 120 and key in seen:
            dropped += 1
            continue
        if len(key) > 120:
            seen.add(key)
        kept.append(para)

    if dropped:
        logger.warning("Removed %d repeated paragraph(s) from a section", dropped)

    return "\n\n".join(kept)


# A number with its unit when it has one: "192 GB", "5.3 TB/s", "384-bit",
# "4.45x", "50%", or a bare "192". The lookbehind skips numbers that follow a
# letter, which are part numbers or format names (MI300X, FP16, DDR5, HBM3).
_FIGURE_RE = re.compile(r"(?<![A-Za-z\d.])(\d[\d,]*(?:\.\d+)?)[\s\-]*(x|%|[A-Za-z]+(?:/[A-Za-z]+)?)?")

# Cells that already say "no data".
_BLANK_CELLS = {"", "-", "—", "–", "n/a", "na", "none", "not disclosed", "not stated", "not specified"}

# Words too generic to tie a figure to a metric.
_LABEL_STOPWORDS = {
    "the",
    "and",
    "for",
    "with",
    "per",
    "vs",
    "versus",
    "from",
    "into",
    "over",
    "under",
    "its",
    "their",
    "this",
    "that",
    "than",
    "more",
    "most",
    "less",
    "least",
    "each",
    "all",
    "any",
    "are",
    "was",
    "were",
    "has",
    "have",
    "had",
    "not",
    "but",
    "out",
    "key",
    "main",
    "total",
    "overall",
    "feature",
    "metric",
    "value",
    "item",
    "type",
    "comparison",
    "summary",
    "note",
    "notes",
    "observation",
    "recommendation",
    "other",
}

# Minimum digits for a bare number to be checked.
_MIN_BARE_DIGITS = 2

TABLE_CELL_UNSUPPORTED = "—"


def _normalise_figures(text: str) -> str:
    """Fold the spelling variants a model uses for the same figure."""
    t = text.lower().replace(",", "")
    for dash in ("‑", "–", "—"):
        t = t.replace(dash, "-")
    t = t.replace("×", "x")
    return re.sub(r"\s+", " ", t)


def _label_tokens(text: str) -> set:
    """Content words of a label or sentence, with plurals folded to singular."""
    tokens = set()
    for word in re.findall(r"[a-z0-9]+", text.lower()):
        if len(word) < 3 or word in _LABEL_STOPWORDS:
            continue
        tokens.add(word)
        if len(word) > 3 and word.endswith("s"):
            tokens.add(word[:-1])  # "cores" also matches a label saying "core"
    return tokens


def _evidence_sentences(context: str) -> List[tuple]:
    """
    Sentences of the supplied sources, paired with their content words.

    Source title and URL lines are excluded.
    """
    body = [ln for ln in context.split("\n") if not ln.lstrip().startswith(("## Source", "URL:"))]
    text = _normalise_figures(" ".join(body))
    return [(s, _label_tokens(s)) for s in re.split(r"(?<=[.;:])\s+", text) if s.strip()]


def _figure_supported(number: str, unit: Optional[str], labels: set, sentences: List[tuple]) -> bool:
    """
    True when a source sentence states this figure and shares a content word
    with the cell's row or column label.

    A bare number must also have at least _MIN_BARE_DIGITS digits.
    """
    number = _normalise_figures(number)
    if unit:
        pattern = r"(?<![\d.])" + re.escape(number) + r"[\s\-]*" + re.escape(unit.lower())
    else:
        if len(number.replace(".", "")) < _MIN_BARE_DIGITS:
            return True
        pattern = r"(?<![\d.])" + re.escape(number) + r"(?![\d])"

    stating = [tokens for sentence, tokens in sentences if re.search(pattern, sentence)]
    if not stating:
        return False
    if not labels:
        return True  # no label to check against, so the figure's presence is all we have
    return any(tokens & labels for tokens in stating)


def validate_table_figures(content: str, context: str) -> str:
    """
    Replace table cells whose figures the research context does not support.

    A cell is kept when some source sentence states its figures and shares a
    content word with the cell's row or column label. Any other cell carrying a
    figure is replaced in full with an em dash.
    """
    if not content or "|" not in content:
        return content

    sentences = _evidence_sentences(context)
    out = []
    dropped = 0
    header: List[str] = []
    in_table = False
    in_code_fence = False

    for line in content.split("\n"):
        stripped = line.strip()

        # Fenced blocks are literal; their contents are never treated as a table.
        if stripped.startswith("```") or stripped.startswith("~~~"):
            in_code_fence = not in_code_fence
            out.append(line)
            in_table = False
            header = []
            continue

        if in_code_fence or not stripped.startswith("|"):
            out.append(line)
            in_table = False
            header = []
            continue

        cells = [c.strip() for c in stripped.strip("|").split("|")]

        # Separator rows carry no claims, and the row above one is the header.
        if set(stripped) <= set("|-: "):
            out.append(line)
            continue

        if not in_table:
            in_table = True
            header = cells
            out.append(line)
            continue

        rebuilt = []
        for index, text in enumerate(cells):
            # The first cell is the row label.
            if index == 0 or text.lower() in _BLANK_CELLS:
                rebuilt.append(text)
                continue

            labels = _label_tokens(cells[0])
            if index < len(header):
                labels |= _label_tokens(header[index])

            # Match on the normalised form so a non-breaking hyphen in "384‑bit"
            # is seen the same way as the plain one in the sources.
            figures = _FIGURE_RE.findall(_normalise_figures(text))
            if figures and not all(_figure_supported(n, u, labels, sentences) for n, u in figures):
                rebuilt.append(TABLE_CELL_UNSUPPORTED)
                dropped += 1
                logger.debug("Unsupported table cell removed: %r (labels: %s)", text, sorted(labels))
            else:
                rebuilt.append(text)

        # Rebuilt rows keep the original indentation.
        indent = line[: len(line) - len(line.lstrip())]
        out.append(indent + "| " + " | ".join(rebuilt) + " |")

    if dropped:
        logger.warning("Removed %d table cell(s) the research sources do not support", dropped)

    return "\n".join(out)


def count_words(text: str) -> int:
    """
    Count words in text.
    Args:
        text: Input text

    Returns:
        Word count
    """
    return len(text.split())


def format_section_for_context(section: Any) -> str:
    """
    Format a section object for use as context in prompts.
    Args:
        section: Section object with name and content

    Returns:
        Formatted string
    """
    return f"## {section.name}\n\n{section.content}\n"


def compile_sections_to_markdown(sections: List[Any], topic: str, research_note: Optional[str] = None) -> str:
    """
    Compile sections into a complete markdown document.
    Args:
        sections: List of Section objects
        topic: Report topic for title
        research_note: Provenance line about where the research came from, so a
            downloaded report is never mistaken for live web research

    Returns:
        Complete markdown document
    """
    parts = [f"# {topic}\n\n"]

    if research_note:
        parts.append(f"> {research_note}\n\n")

    parts.append("---\n\n")

    for section in sections:
        parts.append(f"## {section.name}\n\n")
        parts.append(f"{section.content}\n\n")

    return "".join(parts)


# ============================================
# Testing
# ============================================

if __name__ == "__main__":
    logging.basicConfig(level=logging.INFO, format="%(levelname)s - %(message)s")
    logger.info("Testing utility functions...")

    # Test JSON extraction
    test_json_text = """
    Sure! here's the JSON you requested:
    ```json
    {
        "name": "Test",
        "value": 123
    }
    ```
    """
    extracted = extract_json_from_response(test_json_text)
    logger.info(f"JSON Extraction: {extracted}")

    # Test source formatting
    test_results = [
        {
            "url": "https://example.com/1",
            "title": "Example 1",
            "content": "This is example content 1",
        },
        {
            "url": "https://example.com/2",
            "title": "Example 2",
            "content": "This is example content 2",
        },
        {
            "url": "https://example.com/1",  # Duplicate
            "title": "Example 1 Again",
            "content": "Duplicate content",
        },
    ]
    formatted = deduplicate_and_format_sources(test_results)
    logger.info(f"Source Formatting: {len(formatted)} characters")
    logger.info(f"  Found {formatted.count('## Source')} unique sources")

    # Test text processing
    test_text = "This is a test sentence with several words in it for testing purposes."
    logger.info(f"Word Count: {count_words(test_text)} words")

    logger.info("All utility functions validated successfully!")
