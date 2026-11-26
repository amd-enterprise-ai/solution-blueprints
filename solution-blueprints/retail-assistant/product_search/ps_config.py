# Copyright © Advanced Micro Devices, Inc., or its affiliates.
#
# SPDX-License-Identifier: MIT

import os


def _env(name, default=None, required=False):
    val = os.environ.get(name, default)
    if required and not val:
        raise RuntimeError(f"Missing required env var: {name}")
    return val


# Injected by templates/main-deployment.yaml (retail.serviceUrls)
CHROMA_URL = _env("CHROMA_URL", required=True)
EMBEDDINGS_URL = _env("EMBEDDINGS_URL", required=True)
CLIP_URL = _env("CLIP_URL", required=True)

EMBEDDINGS_API_KEY = _env("EMBEDDINGS_API_KEY", "no-key-required")
EMBEDDINGS_MODEL = _env("EMBEDDINGS_MODEL", required=True)
CLIP_API_KEY = _env("CLIP_API_KEY", "no-key-required")
CLIP_MODEL = _env("CLIP_MODEL", required=True)

COLLECTION_NAME = _env("COLLECTION_NAME", "product_catalog")
# Two collections: e5 text embeddings and CLIP image embeddings, joined by
# product id at query time via reciprocal rank fusion.
TEXT_COLLECTION_NAME = f"{COLLECTION_NAME}_text"
IMAGE_COLLECTION_NAME = f"{COLLECTION_NAME}_image"

REQUEST_TIMEOUT_S = float(_env("EMBEDDINGS_TIMEOUT_S", "60"))

# Catalog baked into the Docker image (see product_search/catalog/ and the
# Dockerfile). Auto-discovered and (re-)ingested into Chroma on every pod
# startup -- upsert is idempotent, so this is safe to repeat on restarts.
CATALOG_DIR = _env("CATALOG_DIR", "/app/catalog")
AUTO_INGEST_ON_STARTUP = _env("AUTO_INGEST_ON_STARTUP", "true").strip().lower() in ("1", "true", "yes")

# The CLIP embedding server only accepts images as fetchable http(s) URLs,
# not base64/data URIs. Catalog
# images are baked into this image, not hosted externally, so product-search
# serves them to itself over HTTP (see the /static/catalog mount in main.py)
# and this is that self-URL. Injected by templates/main-deployment.yaml as
# this service's own ClusterIP URL; the localhost default is for local/dev
# runs of this container standalone.
SELF_BASE_URL = _env("SELF_BASE_URL", "http://localhost:8001")

# Scratch space for device-uploaded images (POST /search/image). Same
# self-serving trick as the catalog: the CLIP backend only accepts fetchable
# http(s) URLs, so an uploaded file is written here, served over HTTP at
# /static/tmp, embedded, then deleted.
TMP_UPLOAD_DIR = _env("TMP_UPLOAD_DIR", "/app/tmp_uploads")
MAX_UPLOAD_BYTES = int(_env("MAX_UPLOAD_BYTES", str(10 * 1024 * 1024)))  # 10 MiB

# Decoded-pixel ceiling for uploaded images, independent of the compressed
# MAX_UPLOAD_BYTES above -- a small, well-compressed file (e.g. a PNG) can
# still decode to a huge in-memory bitmap. Enforced via Image.MAX_IMAGE_PIXELS.
MAX_IMAGE_PIXELS = int(_env("MAX_IMAGE_PIXELS", str(40_000_000)))  # ~ 8000x5000

# ─────────────────────── Bundle optimizer ───────────────────────
# Budget-aware bundle optimizer (RT-1). Pure rule-based/arithmetic -- no LLM,
# no network calls -- so it's an in-process precompute + solve, not another
# microservice. BUNDLE_ENABLED is an escape hatch to skip the (cheap, but
# non-zero) precompute and 503 the /bundle/* endpoints without a redeploy.
BUNDLE_ENABLED = _env("BUNDLE_ENABLED", "true").strip().lower() in ("1", "true", "yes")
# bundle_rules.md lives alongside the catalog CSV by convention (baked into
# the same Docker image); override if it's ever placed elsewhere.
BUNDLE_RULES_PATH = _env("BUNDLE_RULES_PATH") or os.path.join(CATALOG_DIR, "bundle_rules.md")

# ─────────────────────── Postgres (catalog duplication) ───────────────────────
# product-search owns its own `catalog` schema in the same physical Postgres
# instance/database used by session-store (see infraServices.postgres in
# values.yaml) -- schema-level isolation via a dedicated role, NOT shared
# credentials. This is duplication only: CSV remains the canonical source,
# Chroma/bundle-solver reads are untouched. Injected by
# templates/main-deployment.yaml / values.yaml.
POSTGRES_HOST = _env("POSTGRES_HOST", "localhost")
POSTGRES_PORT = int(_env("POSTGRES_PORT", "5432"))
POSTGRES_DB = _env("POSTGRES_DB", "retail_assistant")

# This service's own least-privileged role -- owns `catalog` and nothing
# else in the database. Used for every query except the one-time bootstrap
# below.
POSTGRES_USER = _env("POSTGRES_USER", "product_search")
POSTGRES_PASSWORD = _env("POSTGRES_PASSWORD", "")

# Existing bootstrap superuser of the shared Postgres instance (currently
# session-store's role -- see infraServices.postgres.env in values.yaml).
# Used ONLY once, transiently, at startup, to idempotently ensure
# POSTGRES_USER + the `catalog` schema exist (see ps_db.py). Never used for
# an actual catalog query -- the app always queries as POSTGRES_USER.
POSTGRES_ADMIN_USER = _env("POSTGRES_ADMIN_USER", "")
POSTGRES_ADMIN_PASSWORD = _env("POSTGRES_ADMIN_PASSWORD", "")
