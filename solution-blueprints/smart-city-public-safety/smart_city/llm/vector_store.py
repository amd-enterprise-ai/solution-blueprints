# Copyright © Advanced Micro Devices, Inc., or its affiliates.
#
# SPDX-License-Identifier: MIT

"""Milvus collection of the policy and SOP chunks the SOP advisor retrieves."""

import logging
from typing import Any, Dict, List, Optional

from pymilvus import Collection, CollectionSchema, DataType, FieldSchema, connections, utility
from pymilvus.exceptions import MilvusException

logger = logging.getLogger(__name__)

COLLECTION_NAME = "policy_documents"
EMBEDDING_DIM = 384

_INDEX_PARAMS = {
    "index_type": "HNSW",
    "metric_type": "COSINE",
    "params": {"M": 16, "efConstruction": 256},
}

# HNSW search breadth; Milvus requires it to be at least the requested limit.
_SEARCH_EF = 64


class VectorStoreClient:
    """Synchronous wrapper around the Milvus collection used for policy retrieval.

    Every call blocks, so async callers run them in a worker thread.
    """

    def __init__(
        self,
        host: str = "milvus",
        port: int = 19530,
        collection_name: str = COLLECTION_NAME,
        embedding_dim: int = EMBEDDING_DIM,
    ) -> None:
        """Store the connection settings; ``connect`` opens the connection.

        Args:
            host: Milvus server hostname.
            port: Milvus gRPC port.
            collection_name: Target Milvus collection.
            embedding_dim: Dimension of the embedding vectors.
        """
        self._host = host
        self._port = port
        self._collection_name = collection_name
        self._embedding_dim = embedding_dim
        self._collection: Optional[Any] = None

    def connect(self) -> None:
        """Connect to Milvus and create the collection if it is missing.

        Raises:
            MilvusException: Milvus is unreachable or rejected the collection setup.
        """
        connections.connect(host=self._host, port=self._port)
        self._ensure_collection()
        logger.info(
            "Connected to Milvus collection '%s'.",
            self._collection_name,
        )

    def drop_and_recreate(self) -> None:
        """Drop and recreate the collection, so each start indexes the documents exactly once."""
        try:
            if utility.has_collection(self._collection_name):
                utility.drop_collection(self._collection_name)
                logger.info(
                    "Dropped Milvus collection '%s' for clean re-ingestion.",
                    self._collection_name,
                )
            self._collection = None
            self._ensure_collection()
        except (MilvusException, RuntimeError, OSError) as exc:
            logger.error("Could not recreate Milvus collection '%s': %s", self._collection_name, exc, exc_info=True)

    def _ensure_collection(self) -> None:
        """Create the collection and its index when missing, then load it for search."""
        if not utility.has_collection(self._collection_name):
            fields = [
                FieldSchema(
                    name="id",
                    dtype=DataType.INT64,
                    is_primary=True,
                    auto_id=True,
                ),
                FieldSchema(
                    name="text",
                    dtype=DataType.VARCHAR,
                    max_length=4096,
                ),
                FieldSchema(
                    name="metadata",
                    dtype=DataType.VARCHAR,
                    max_length=2048,
                ),
                FieldSchema(
                    name="embedding",
                    dtype=DataType.FLOAT_VECTOR,
                    dim=self._embedding_dim,
                ),
            ]
            schema = CollectionSchema(fields, description="Policy and SOP document chunks")
            Collection(name=self._collection_name, schema=schema).create_index(
                field_name="embedding",
                index_params=_INDEX_PARAMS,
            )
            logger.info(
                "Created Milvus collection '%s'.",
                self._collection_name,
            )

        collection = Collection(self._collection_name)
        if not collection.indexes:
            collection.create_index(field_name="embedding", index_params=_INDEX_PARAMS)
        collection.load()
        self._collection = collection

    def disconnect(self) -> None:
        """Release the Milvus connection."""
        try:
            connections.disconnect("default")
        except (MilvusException, RuntimeError, OSError) as exc:
            logger.debug("Milvus disconnect failed: %s", exc, exc_info=True)

    def insert_chunks(
        self,
        texts: List[str],
        embeddings: List[List[float]],
        metadata: Optional[List[str]] = None,
    ) -> None:
        """Insert document chunks with their embeddings and JSON metadata.

        Args:
            texts: Chunk texts.
            embeddings: One vector per chunk.
            metadata: Optional JSON-serialised metadata per chunk.

        Raises:
            RuntimeError: The collection is not connected.
        """
        if self._collection is None:
            raise RuntimeError("The Milvus collection is not connected.")
        meta = metadata or ["{}"] * len(texts)
        self._collection.insert([texts, meta, embeddings])
        self._collection.flush()

    def search(
        self,
        query_embedding: List[float],
        top_k: int = 5,
    ) -> List[Dict[str, Any]]:
        """Return the ``top_k`` chunks most similar to the query embedding.

        Args:
            query_embedding: Query vector.
            top_k: Number of results to return.

        Returns:
            List of dicts with keys 'text', 'metadata', 'score'.

        Raises:
            RuntimeError: The collection is not connected.
        """
        if self._collection is None:
            raise RuntimeError("The Milvus collection is not connected.")

        search_params = {"metric_type": "COSINE", "params": {"ef": max(_SEARCH_EF, top_k)}}
        results = self._collection.search(
            data=[query_embedding],
            anns_field="embedding",
            param=search_params,
            limit=top_k,
            output_fields=["text", "metadata"],
        )

        hits = []
        for hit in results[0]:
            # pymilvus 2.4 Entity.get() accepts only the key; use or-default
            hits.append(
                {
                    "text": hit.entity.get("text") or "",
                    "metadata": hit.entity.get("metadata") or "{}",
                    "score": hit.score,
                }
            )
        return hits
