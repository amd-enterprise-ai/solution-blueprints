# Copyright © Advanced Micro Devices, Inc., or its affiliates.
#
# SPDX-License-Identifier: MIT

from urllib.parse import urlparse

import chromadb
import ps_config as config

_chroma_client = None


def _parse_url(url):
    parsed = urlparse(url)
    ssl = parsed.scheme == "https"
    port = parsed.port or (443 if ssl else 80)
    return parsed.hostname, port, ssl


def get_chroma_client():
    global _chroma_client
    if _chroma_client is None:
        host, port, ssl = _parse_url(config.CHROMA_URL)
        _chroma_client = chromadb.HttpClient(host=host, port=port, ssl=ssl)
    return _chroma_client


def get_text_collection():
    return get_chroma_client().get_or_create_collection(
        name=config.TEXT_COLLECTION_NAME,
        metadata={"hnsw:space": "cosine"},
    )


def get_image_collection():
    return get_chroma_client().get_or_create_collection(
        name=config.IMAGE_COLLECTION_NAME,
        metadata={"hnsw:space": "cosine"},
    )
