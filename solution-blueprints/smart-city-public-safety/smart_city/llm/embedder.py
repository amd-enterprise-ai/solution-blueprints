# Copyright © Advanced Micro Devices, Inc., or its affiliates.
#
# SPDX-License-Identifier: MIT

"""Text embeddings for policy retrieval.

Two backends:

1. HTTP, used when ``base_url`` is set: ``POST /embed`` (TEI), falling back to
   ``POST /v1/embeddings`` (OpenAI-compatible, for example vLLM). No model runs in the
   API container.
2. Local, used when ``base_url`` is empty: sentence-transformers in-process.
"""

import logging
from typing import Callable, List, Optional

import httpx

# sentence-transformers pulls in torch and serves only the local fallback backend.
try:
    from sentence_transformers import SentenceTransformer
except ImportError:  # pragma: no cover
    SentenceTransformer = None  # type: ignore[assignment,misc]

logger = logging.getLogger(__name__)

_DEFAULT_MODEL = "BAAI/bge-small-en-v1.5"

# Texts per HTTP request, kept below TEI's default --max-client-batch-size.
_HTTP_BATCH_SIZE = 16

_HTTP_TIMEOUT_S = 30.0


class Embedder:
    """Dense text embedder backed by an HTTP embedding service or a local sentence-transformers model."""

    def __init__(
        self,
        model_name: str = _DEFAULT_MODEL,
        base_url: Optional[str] = None,
    ) -> None:
        """Choose the backend.

        Args:
            model_name: HuggingFace model identifier. For the HTTP backend it must match the
                model name the embedding service serves.
            base_url: Base URL of the embedding service (for example ``http://vllm-embed:8000``),
                with or without ``/v1``. Empty selects the local backend.
        """
        self._model_name = model_name
        self._model = None  # local sentence-transformers model
        self._http_backend: Optional[Callable[[List[str]], List[List[float]]]] = None

        url = (base_url or "").strip().rstrip("/")
        self._base_url: Optional[str] = (url[:-3] if url.endswith("/v1") else url) or None

        if self._base_url:
            logger.info("Embedder: HTTP backend at %s (model=%s).", self._base_url, self._model_name)
        else:
            self._load_local()

    def _load_local(self) -> None:
        """Load the sentence-transformers model in-process."""
        if SentenceTransformer is None:
            logger.warning("sentence-transformers is not installed; local embeddings are unavailable.")
            return
        try:
            self._model = SentenceTransformer(self._model_name)
            logger.info("Embedder: local model '%s' loaded.", self._model_name)
        except (OSError, RuntimeError, ValueError) as exc:
            logger.error("Embedder could not load local model '%s': %s", self._model_name, exc, exc_info=True)

    def embed(self, texts: List[str]) -> List[List[float]]:
        """Return one embedding per input text.

        Raises:
            RuntimeError: No backend could produce the embeddings.
        """
        if not texts:
            return []
        if self._base_url:
            return self._embed_http(texts)
        return self._embed_local(texts)

    def embed_one(self, text: str) -> List[float]:
        """Return the embedding of a single text."""
        return self.embed([text])[0]

    def _embed_http(self, texts: List[str]) -> List[List[float]]:
        """Embed through the HTTP service, one batch per request."""
        vectors: List[List[float]] = []
        for start in range(0, len(texts), _HTTP_BATCH_SIZE):
            vectors.extend(self._embed_http_batch(texts[start : start + _HTTP_BATCH_SIZE]))
        return vectors

    def _embed_http_batch(self, texts: List[str]) -> List[List[float]]:
        """Embed one batch, trying first the API format that last worked."""
        backends: List[Callable[[List[str]], List[List[float]]]] = [self._post_tei, self._post_openai]
        if self._http_backend in backends:
            backends.remove(self._http_backend)
            backends.insert(0, self._http_backend)
        for backend in backends:
            try:
                vectors = backend(texts)
            except (httpx.HTTPError, ValueError, KeyError, TypeError) as exc:
                logger.debug("Embedding request via %s failed: %s", backend.__name__, exc, exc_info=True)
                continue
            self._http_backend = backend
            return vectors
        raise RuntimeError(
            f"The embedding service at {self._base_url} returned no embeddings. "
            "Check that the service is reachable and serves the configured model."
        )

    def _post_tei(self, texts: List[str]) -> List[List[float]]:
        """Call TEI's ``POST /embed``, which returns a list of vectors."""
        resp = httpx.post(f"{self._base_url}/embed", json={"inputs": texts}, timeout=_HTTP_TIMEOUT_S)
        resp.raise_for_status()
        result = resp.json()
        if not isinstance(result, list) or len(result) != len(texts) or not isinstance(result[0], list):
            raise ValueError("Unexpected TEI response shape")
        return result

    def _post_openai(self, texts: List[str]) -> List[List[float]]:
        """Call the OpenAI-compatible ``POST /v1/embeddings``."""
        resp = httpx.post(
            f"{self._base_url}/v1/embeddings",
            json={"model": self._model_name, "input": texts},
            timeout=_HTTP_TIMEOUT_S,
        )
        resp.raise_for_status()
        data = sorted(resp.json()["data"], key=lambda item: item["index"])
        if len(data) != len(texts):
            raise ValueError("Embedding count does not match the input count")
        return [item["embedding"] for item in data]

    def _embed_local(self, texts: List[str]) -> List[List[float]]:
        """Run the local sentence-transformers model.

        Raises:
            RuntimeError: No local model is loaded or encoding failed.
        """
        if self._model is None:
            raise RuntimeError(f"No embedding model is loaded ('{self._model_name}').")
        try:
            vectors = self._model.encode(texts, convert_to_numpy=True)
        except (RuntimeError, ValueError, OSError) as exc:
            raise RuntimeError(f"Local embedding failed: {exc}") from exc
        return [vector.tolist() for vector in vectors]
