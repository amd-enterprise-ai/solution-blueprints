# Copyright © Advanced Micro Devices, Inc., or its affiliates.
#
# SPDX-License-Identifier: MIT

"""
Client factory module.

Initializes the LLM client and the research search provider.
"""

import logging
from typing import Any

from langchain_openai import ChatOpenAI
from pydantic import SecretStr
from rge_config import Config, resolve_model
from rge_search import OfflineSearchProvider, SearchProvider, TavilySearchProvider

logger = logging.getLogger(__name__)


def create_llm_client(config: Config) -> Any:
    """
    Create and configure LLM client.

    Resolves the model name on first call if it wasn't pinned via LLM_MODEL —
    this is the point where a 30-minute wait for the LLM to come up can
    actually happen, deliberately kept out of application startup.

    Args:
        config: Configuration instance with credentials and settings

    Returns:
        Configured ChatOpenAI instance
    """
    return ChatOpenAI(
        model=resolve_model(config),
        base_url=config.llm_base_url,
        api_key=SecretStr(config.llm_api_key or "dummy"),
        temperature=config.llm_temperature,
    )


def create_search_provider(config: Config) -> SearchProvider:
    """
    Create the research backend.

    Returns a live Tavily provider when an API key is configured, otherwise the
    bundled offline corpus so the blueprint can be demoed without an account.
    The Tavily provider keeps the offline one as a fallback for a key that is
    present but fails at runtime.

    Args:
        config: Configuration instance with API key

    Returns:
        A SearchProvider; never None
    """
    offline = OfflineSearchProvider()

    if not config.tavily_api_key:
        logger.info("No Tavily API key configured - researching from the bundled offline corpus")
        return offline

    return TavilySearchProvider(config.tavily_api_key, fallback=offline)


if __name__ == "__main__":
    """Test client initialization."""
    from rge_config import get_config

    logging.basicConfig(level=logging.INFO, format="%(levelname)s - %(message)s")

    try:
        logger.info("Loading configuration...")
        config = get_config()

        logger.info("Initializing clients...")
        llm = create_llm_client(config)
        search = create_search_provider(config)

        logger.info("LLM client initialized successfully")
        logger.info(f"  Model: {config.llm_model}")
        logger.info(f"  Temperature: {config.llm_temperature}")
        logger.info(f"  Client type: {type(llm).__name__}")

        logger.info("Search provider initialized successfully")
        logger.info(f"  Provider type: {type(search).__name__}")
        logger.info(f"  Mode: {search.mode}")

    except Exception as e:
        logger.error(f"Error: {e}")
