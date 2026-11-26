# Copyright © Advanced Micro Devices, Inc., or its affiliates.
#
# SPDX-License-Identifier: MIT

"""
Thin wrappers around the two OpenAI-compatible embedding servers:

- EMBEDDINGS_URL (multilingual-e5-large-instruct): text embeddings, used for
  the text_collection. e5 models expect a "query: " / "passage: " prefix.
- CLIP_URL (clip-vit-large-patch14): shared text/image embedding space, used
  for the image_collection. Both product images AND text search queries are
  embedded through this tower so a text query can retrieve visually.

ASSUMPTION: both servers are the same Infinity-style OpenAI-compatible
embedding server (POST {base_url}/embeddings, {"model", "input"} ->
{"data": [{"embedding": [...]}, ...]} in input order), matching the
"aim-embedding" subchart used for both `embedding` and `clip` in values.yaml.
If the actual server differs, only this file needs to change.

Image embedding does NOT use the plain "input" schema above. The CLIP
deployment is vLLM serving `openai/clip-vit-large-patch14` as a pooling
model; vLLM's /v1/embeddings, called with the classic OpenAI shape
{"model", "input": [<url or data-uri string>]}, has no signal in that
request shape that a string in `input` might be an image reference -- for
ANY OpenAI-compatible embeddings server, it just tokenizes the string as
plain text and runs it through CLIP's TEXT tower.

vLLM's embeddings API is a documented superset of OpenAI's for exactly this
case: a list of chat messages can be passed instead of batched `input`,
which is how multimodal (image) input actually reaches the vision tower
(see https://docs.vllm.ai/en/latest/models/pooling_models/embed/, "Examples
-> Multi-modal inputs"; vLLM's own
examples/pooling/embed/openai_chat_embedding_client_for_multimodal.py shows
the exact shape used below).
"""

import logging

import httpx
import ps_config as config

log = logging.getLogger("product-search.embeddings")


def _post_embeddings(base_url, api_key, model, inputs):
    if not inputs:
        return []
    with httpx.Client(base_url=base_url, timeout=config.REQUEST_TIMEOUT_S) as client:
        resp = client.post(
            "/embeddings",
            headers={"Authorization": f"Bearer {api_key}"},
            json={"model": model, "input": inputs},
        )
        resp.raise_for_status()
        data = resp.json()["data"]
        return [item["embedding"] for item in data]


def _post_multimodal_embedding(base_url, api_key, model, image):
    """One image -> one embedding, via vLLM's chat-messages embeddings
    input (see module docstring for why this, and not `input`, is required
    to actually reach CLIP's vision tower).

    One HTTP call per image, not batched: vLLM's `messages` shape describes
    a single conversation, unlike `input`'s list-of-independent-strings --
    there's no way to submit N independent images in one call through this
    path. For a ~100-SKU catalog this is an acceptable
    ingest-time cost (runs once, in the background, at pod startup); worth
    revisiting only if the catalog grows enough for that serial hop to
    matter.
    """
    with httpx.Client(base_url=base_url, timeout=config.REQUEST_TIMEOUT_S) as client:
        resp = client.post(
            "/embeddings",
            headers={"Authorization": f"Bearer {api_key}"},
            json={
                "model": model,
                "messages": [
                    {
                        "role": "user",
                        "content": [{"type": "image_url", "image_url": {"url": image}}],
                    }
                ],
                "encoding_format": "float",
            },
        )
        resp.raise_for_status()
        return resp.json()["data"][0]["embedding"]


def embed_text(texts, is_query):
    """Embed text through the e5 tower for text_collection."""
    prefix = "query: " if is_query else "passage: "
    prefixed = [f"{prefix}{t}" for t in texts]
    return _post_embeddings(config.EMBEDDINGS_URL, config.EMBEDDINGS_API_KEY, config.EMBEDDINGS_MODEL, prefixed)


def embed_text_via_clip(texts):
    """Embed plain text through the CLIP tower, to search image_collection by text.

    Not affected by the image-input issue described above: a plain search
    query is exactly the kind of string the classic `input` schema is for,
    so this call correctly hits CLIP's text tower.
    """
    return _post_embeddings(config.CLIP_URL, config.CLIP_API_KEY, config.CLIP_MODEL, texts)


def embed_images(images):
    """Embed images from http(s) URLs or data URIs through the CLIP tower's
    vision encoder.

    Deliberately does NOT accept local file paths: this is called with
    `SearchRequest.image_url` from the public /search endpoint, i.e. with
    untrusted user input. Reading arbitrary local paths here would be a
    path-traversal / arbitrary-file-read vector. Local catalog images (a
    trusted, ingest-only path) are converted to data URIs by ingest.py
    before reaching this function.

    NOTE: image_url must be reachable from the CLIP pod itself, not just
    from whichever pod calls embed_images() -- vLLM's vision connector does
    a real HTTP GET against this URL server-side. A url built from
    config.SELF_BASE_URL pointing at "localhost"
    only resolves inside the pod that set it; it does NOT resolve for the
    CLIP pod fetching it cross-network. SELF_BASE_URL must be the
    product-search Service's cluster-DNS name (see ps_config.py /
    values.yaml), not localhost, for this to work from any caller.
    """
    prepared = [_prepare_image_input(i) for i in images]
    return [
        _post_multimodal_embedding(config.CLIP_URL, config.CLIP_API_KEY, config.CLIP_MODEL, image) for image in prepared
    ]


def _prepare_image_input(image):
    if image.startswith("http://") or image.startswith("https://") or image.startswith("data:"):
        return image
    raise ValueError("Only http(s) URLs or data URIs are allowed for image input.")
