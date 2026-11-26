# Copyright © Advanced Micro Devices, Inc., or its affiliates.
#
# SPDX-License-Identifier: MIT

import json
import urllib.parse
from abc import ABC, abstractmethod
from typing import Any, AsyncGenerator, Dict, List, Mapping, Optional, Sequence

import chromadb
import rag_config
from langchain_chroma import Chroma
from langchain_core.documents import Document
from langchain_text_splitters import RecursiveCharacterTextSplitter

from utils import (  # type: ignore[attr-defined]
    AgentEvent,
    RemoteEmbeddingFunction,
    citation_id,
    content_hash,
    extract_key_terms,
    load_docs,
    logger,
    make_agent_event,
)

# This is the only file that contains ChromaDB-specific code.
# To swap to a different vector DB (Pgvector, Pinecone, etc.),
# rewrite this class and update rag_config.py - no other files need changes.


def _make_splitter(
    chunk_size: Optional[int] = None, chunk_overlap: Optional[int] = None
) -> RecursiveCharacterTextSplitter:
    """Build a splitter that respects the embedding model's max token length.

    When the tokenizer is available, chunk_size/overlap are treated as tokens.
    Otherwise we fall back to characters with a 2x multiplier - conservative
    enough for dense scripts (CJK, Arabic) where 1 token ~ 1 char.
    """
    tok = rag_config.get_embed_tokenizer()
    if tok is not None:
        return RecursiveCharacterTextSplitter.from_huggingface_tokenizer(
            tokenizer=tok,
            chunk_size=chunk_size or rag_config.CHUNK_SIZE,
            chunk_overlap=chunk_overlap if chunk_overlap is not None else rag_config.CHUNK_OVERLAP,
        )
    return RecursiveCharacterTextSplitter(
        chunk_size=(chunk_size or rag_config.CHUNK_SIZE) * 2,
        chunk_overlap=(chunk_overlap if chunk_overlap is not None else rag_config.CHUNK_OVERLAP) * 2,
    )


class VectorStoreBackend(ABC):
    """Backend-neutral boundary for vector storage operations."""

    @abstractmethod
    def collection_names(self) -> List[str]:
        raise NotImplementedError

    @abstractmethod
    def ensure_collection(self, name: str, metadata: Optional[Dict[str, Any]] = None) -> None:
        raise NotImplementedError

    @abstractmethod
    def delete_collection(self, name: str) -> None:
        raise NotImplementedError

    @abstractmethod
    def add_documents(self, name: str, documents: List[Document], ids: List[str]) -> tuple[int, int]:
        raise NotImplementedError

    @abstractmethod
    def search(self, name: str, query: str, k: int) -> List[tuple[Document, Any]]:
        raise NotImplementedError

    @abstractmethod
    def count(self, name: str) -> int:
        raise NotImplementedError

    @abstractmethod
    def metadata(self, name: str) -> Dict[str, Any]:
        raise NotImplementedError


class ChromaVectorStoreBackend(VectorStoreBackend):
    """Chroma adapter; no Chroma-specific API escapes this class."""

    def __init__(self, client: Any, embedding_function: Any) -> None:
        self.client = client
        self.embedding_function = embedding_function
        self._stores: Dict[str, Chroma] = {}

    def collection_names(self) -> List[str]:
        return sorted(item if isinstance(item, str) else item.name for item in self.client.list_collections())

    def ensure_collection(self, name: str, metadata: Optional[Dict[str, Any]] = None) -> None:
        self.client.get_or_create_collection(name=name, metadata=metadata)

    def delete_collection(self, name: str) -> None:
        self.client.delete_collection(name)
        self._stores.pop(name, None)

    def add_documents(self, name: str, documents: List[Document], ids: List[str]) -> tuple[int, int]:
        store = self.store(name)
        before = store._collection.count()
        store.add_documents(documents=documents, ids=ids)
        try:
            store.similarity_search("warmup", k=1)
        except Exception as exc:
            logger.warning("Index warmup query failed (non-fatal): %s", exc)
        return before, store._collection.count()

    def search(self, name: str, query: str, k: int) -> List[tuple[Document, Any]]:
        store = self.store(name)
        try:
            # MMR returns documents without distances. A second lookup can fail
            # to match an MMR document by metadata/text, which used to produce
            # citations with score=None. Use the scored search as the source of
            # truth so every returned citation has the backend distance.
            return store.similarity_search_with_score(query, k=k)
        except Exception as exc:
            logger.error("Scored similarity search failed for %s, retrying: %s", name, exc)
            return store.similarity_search_with_score(query, k=k)

    def count(self, name: str) -> int:
        return self.store(name)._collection.count()

    def metadata(self, name: str) -> Dict[str, Any]:
        return dict(self.client.get_collection(name).metadata or {})

    def store(self, name: str) -> Chroma:
        if name not in self._stores:
            self.ensure_collection(name)
            self._stores[name] = Chroma(
                client=self.client, collection_name=name, embedding_function=self.embedding_function
            )
        return self._stores[name]


class KnowledgeBase:
    """
    Vector database wrapper. All ChromaDB-specific code lives here.
    To swap DB backends, only this file and rag_config.py need changes.
    """

    def __init__(self) -> None:
        self._client = None  # Lazy-initialized ChromaDB HTTP client
        self._backend: Optional[ChromaVectorStoreBackend] = None
        self.collection_name = "default"
        self.embedding_function = RemoteEmbeddingFunction(
            url=rag_config.EMBEDDING_URL,  # vLLM embedding server endpoint
            model=rag_config.get_embed_model(),  # auto-detected from /v1/models
        )

    @property
    def client(self):
        """Lazy-loaded Chroma client with robust URL parsing.
        Supports both CHROMADB_URL (full URL) and CHROMADB_HOST/PORT (split) config."""
        if not self._client:
            if rag_config.CHROMADB_URL:
                parsed = urllib.parse.urlparse(rag_config.CHROMADB_URL)
                self._client = chromadb.HttpClient(
                    host=parsed.hostname,
                    port=parsed.port or (443 if parsed.scheme == "https" else 80),
                    ssl=(parsed.scheme == "https"),
                )
            else:
                self._client = chromadb.HttpClient(
                    host=rag_config.CHROMADB_HOST,
                    port=rag_config.CHROMADB_PORT,
                )
        return self._client

    @property
    def backend(self) -> ChromaVectorStoreBackend:
        if self._backend is None:
            self._backend = ChromaVectorStoreBackend(self.client, self.embedding_function)
        return self._backend

    @staticmethod
    def _validate_collection_name(name: str) -> str:
        name = str(name).strip()
        if not name or len(name) > 63 or not all(c.isalnum() or c in "-_" for c in name):
            raise ValueError("collection name must be 1-63 characters using letters, numbers, '-' or '_'")
        return name

    def create_collection(
        self,
        name: str,
        chunk_size: Optional[int] = None,
        chunk_overlap: Optional[int] = None,
        *,
        exist_ok: bool = True,
    ) -> str:
        name = self._validate_collection_name(name)
        if chunk_size is not None and not 1 <= chunk_size <= 8192:
            raise ValueError("chunk_size must be between 1 and 8192")
        if chunk_overlap is not None and not 0 <= chunk_overlap < (chunk_size or rag_config.CHUNK_SIZE):
            raise ValueError("chunk_overlap must be non-negative and smaller than chunk_size")
        if name in self.list_collections():
            if not exist_ok:
                raise ValueError(f"collection '{name}' already exists")
            return name
        self.backend.ensure_collection(
            name,
            {
                "chunk_size": chunk_size or rag_config.CHUNK_SIZE,
                "chunk_overlap": chunk_overlap if chunk_overlap is not None else rag_config.CHUNK_OVERLAP,
            },
        )
        return name

    def list_collections(self) -> List[str]:
        return self.backend.collection_names()

    def list_documents(self, collection_name: str) -> List[Dict[str, Any]]:
        """Return unique source documents stored in a collection."""
        name = self._validate_collection_name(collection_name)
        if name not in self.list_collections():
            raise ValueError(f"unknown collection: {name}")
        collection = self.client.get_collection(name)
        payload = collection.get(include=["metadatas"])
        sources: Dict[str, Dict[str, Any]] = {}
        for metadata in payload.get("metadatas") or []:
            if not isinstance(metadata, Mapping):
                continue
            source = str(metadata.get("source") or "unknown")
            entry = sources.setdefault(source, {"name": source, "chunks": 0})
            entry["chunks"] += 1
        return sorted(sources.values(), key=lambda item: item["name"].lower())

    def _target_collections(self, names: Optional[Sequence[str]] = None) -> List[str]:
        # Explicit empty list means "search nothing" — do not fall back to a default
        # collection, or unchecked UI selections would still retrieve documents.
        if names is not None and len(list(names)) == 0:
            return []
        requested = list(names) if names is not None else None
        if requested is None:
            requested = self.list_collections()
        if not requested:
            self.create_collection(self.collection_name)
            requested = [self.collection_name]
        selected = [self._validate_collection_name(name) for name in requested]
        missing = sorted(set(selected) - set(self.list_collections()))
        if missing:
            raise ValueError(f"unknown collections: {', '.join(missing)}")
        return selected

    def build_from_texts(
        self,
        texts: List[Any],
        source_name: str = "default",
        collection_name: str = "default",
        chunk_size: Optional[int] = None,
        chunk_overlap: Optional[int] = None,
    ) -> str:
        """Chunk, deduplicate, and upsert text records with provenance."""
        logger.info(f"--- DB Sync Start | Source: {source_name} ---")
        collection_name = self.create_collection(collection_name, chunk_size, chunk_overlap)
        settings = self.backend.metadata(collection_name)
        chunk_size = chunk_size or settings.get("chunk_size", rag_config.CHUNK_SIZE)
        chunk_overlap = (
            chunk_overlap if chunk_overlap is not None else settings.get("chunk_overlap", rag_config.CHUNK_OVERLAP)
        )

        all_docs = []
        for item in texts:
            if isinstance(item, Mapping):
                text = str(item.get("text", item.get("page_content", "")))
                metadata = dict(item.get("metadata") or {})
                metadata.setdefault("source", source_name)
            else:
                text = str(item)
                metadata = {"source": source_name}
            if text.strip():
                all_docs.append(Document(page_content=text, metadata=metadata))
        splitter = _make_splitter(chunk_size, chunk_overlap)
        # PDF pages are loaded as separate records so their provenance can be
        # retained, but they must be joined back into one document before
        # splitting. This allows a chunk to span a page boundary.
        grouped_docs: List[Document] = []
        non_pdf_docs: List[Document] = []
        pdf_groups: Dict[str, List[Document]] = {}
        for document in all_docs:
            metadata = document.metadata
            if metadata.get("page") is None:
                non_pdf_docs.append(document)
            else:
                pdf_groups.setdefault(str(metadata.get("source", source_name)), []).append(document)

        for source, pages in pdf_groups.items():
            pages.sort(key=lambda item: int(item.metadata["page"]))
            combined = "\n\n".join(page.page_content for page in pages)
            page_spans: List[tuple[int, int, int]] = []
            offset = 0
            for page in pages:
                end = offset + len(page.page_content)
                page_spans.append((offset, end, int(page.metadata["page"])))
                offset = end + 2
            split_texts = splitter.split_text(combined)
            search_from = 0
            for split_text in split_texts:
                start = combined.find(split_text, search_from)
                if start < 0:
                    start = combined.find(split_text)
                if start < 0:
                    start = search_from
                end = start + len(split_text)
                covered_pages = [
                    page for page_start, page_end, page in page_spans if start < page_end and end > page_start
                ]
                metadata = {"source": source}
                if covered_pages:
                    metadata["page_start"] = min(covered_pages)
                    metadata["page_end"] = max(covered_pages)
                    if metadata["page_start"] == metadata["page_end"]:
                        metadata["page"] = metadata["page_start"]
                grouped_docs.append(Document(page_content=split_text, metadata=metadata))
                # The next split starts after the previous split start, even
                # when the splitter applies overlap in token space.
                search_from = start + 1

        chunks = (
            grouped_docs + splitter.split_documents(non_pdf_docs) if pdf_groups else splitter.split_documents(all_docs)
        )

        # Chroma IDs include provenance, so identical text on different pages/files
        # remains independently citeable while re-indexing stays idempotent.
        chunk_counts: Dict[str, int] = {}
        ids = []
        for chunk in chunks:
            source = str(chunk.metadata.get("source", source_name))
            page = chunk.metadata.get("page")
            page_start = chunk.metadata.get("page_start", page)
            page_end = chunk.metadata.get("page_end", page)
            chunk_key = (
                f"{source}\0{page_start if page_start is not None else ''}\0{page_end if page_end is not None else ''}"
            )
            index = chunk_counts.get(chunk_key, 0)
            chunk_counts[chunk_key] = index + 1
            cid = citation_id(source, page, index, chunk.page_content, page_start, page_end)
            chunk.metadata["citation_id"] = cid
            ids.append(cid)

        pre_count, post_count = self.backend.add_documents(collection_name, chunks, ids)
        newly_added = post_count - pre_count

        logger.info(f"Sync Finish | Collection: {collection_name} | Added: {newly_added} | Total: {post_count}")
        return f"DB Update: Collection '{collection_name}': added {newly_added} new unique chunks. Total: {post_count}."

    def retrieve(self, query: str, k: int = 0, collection_names: Optional[Sequence[str]] = None) -> str:
        """MMR (Maximal Marginal Relevance) retrieval with diversity logging.

        MMR balances relevance and diversity to avoid returning near-duplicate chunks.
        - k: number of final results (defaults to rag_config.TOP_K_DOCS, set via TOP_K_DOCS env var)
        - fetch_k=30: initially fetch 30 candidates, then re-rank for diversity
        - lambda_mult=0.7: 70% relevance, 30% diversity (1.0 = pure relevance)
        """
        if k == 0:
            k = rag_config.TOP_K_DOCS
        k, _, _ = rag_config.validate_runtime_config(top_k=k)
        target_collections = self._target_collections(collection_names)
        if not target_collections:
            return "No relevant documents found."

        key_terms = extract_key_terms(query)
        safe_query = query.replace("\n", " ").replace("\r", " ")
        logger.info("Retrieval Query: '%s' | Keywords: %s", safe_query, key_terms)

        results = []
        for name in target_collections:
            collection_count = self.backend.count(name)
            if collection_count <= 0:
                continue
            results.extend(self.backend.search(name, query, min(k, collection_count)))

        results.sort(key=lambda item: float("inf") if item[1] is None else item[1])
        results = results[:k]

        if not results:
            return "No relevant documents found."

        records = []
        for doc, score in results:
            records.append(
                {
                    "citation_id": doc.metadata.get("citation_id", content_hash(doc.page_content)),
                    "text": doc.page_content,
                    "metadata": {key: value for key, value in doc.metadata.items() if key != "citation_id"},
                    "score": score,
                }
            )
        return json.dumps(records, ensure_ascii=False)

    def count(self) -> int:
        """Returns the number of chunks currently in the collection."""
        try:
            return sum(self.backend.count(name) for name in self._target_collections())
        except Exception:
            return 0

    def clear(self, collection_name: Optional[str] = None):
        """Delete one collection, or all collections when no name is supplied."""
        names = [self._validate_collection_name(collection_name)] if collection_name else self.list_collections()
        for name in names:
            try:
                logger.warning("Deleting collection: %s", name)
                self.backend.delete_collection(name)
            except Exception as exc:
                logger.error("Clear DB failed for %s: %s", name, exc)


# Seconds to wait after ChromaDB ingestion before querying, to allow indexing to complete.
CHROMADB_INDEX_DELAY = 3.0


async def ingest_files(
    session,
    file_paths: List[str],
    collection_name: str = "default",
    chunk_size: Optional[int] = None,
    chunk_overlap: Optional[int] = None,
) -> AsyncGenerator[AgentEvent, None]:
    """Index the given files into one collection via MCP.

    Yields status trace events for the UI as each step completes.
    This is the data-sync step that runs before the agent graph starts.
    """
    import asyncio

    yield make_agent_event(
        "trace",
        {
            "event": "status",
            "data": {"stage": "uploading", "message": f"Uploading {len(file_paths)} file(s)..."},
        },
    )
    yield make_agent_event(
        "trace",
        {
            "event": "status",
            "data": {"stage": "loading", "message": "Loading and parsing documents..."},
        },
    )
    texts = await asyncio.to_thread(load_docs, file_paths)

    if texts:
        yield make_agent_event(
            "trace",
            {
                "event": "status",
                "data": {"stage": "chunking", "message": "Chunking documents for indexing..."},
            },
        )
        yield make_agent_event(
            "trace",
            {
                "event": "status",
                "data": {"stage": "indexing", "message": "Embedding and storing chunks in the knowledge base..."},
            },
        )
        arguments: Dict[str, Any] = {"texts": texts, "collection_name": collection_name}
        if chunk_size is not None:
            arguments["chunk_size"] = chunk_size
        if chunk_overlap is not None:
            arguments["chunk_overlap"] = chunk_overlap
        res = await session.call_tool("build_knowledge_base", arguments)
        db_info = res.content[0].text
        yield make_agent_event(
            "trace",
            {"event": "status", "data": {"stage": "complete", "message": db_info}},
        )
        # Brief pause to let ChromaDB finish indexing before we query it
        await asyncio.sleep(CHROMADB_INDEX_DELAY)
    else:
        yield make_agent_event(
            "trace",
            {
                "event": "status",
                "data": {"stage": "failed", "message": "No readable text found in the uploaded files."},
            },
        )
