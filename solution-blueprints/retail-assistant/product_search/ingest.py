# Copyright © Advanced Micro Devices, Inc., or its affiliates.
#
# SPDX-License-Identifier: MIT

"""
Load a product catalog into ChromaDB (text + CLIP image embeddings).

This module is used two ways:

1. Automatically, on every product-search pod startup (see main.py's
   lifespan hook): ingest_all(CATALOG_DIR) discovers every catalog baked
   into the Docker image under catalog/ and upserts it. Upsert is
   idempotent by product id, so re-running on every restart/redeploy is
   safe -- a new image with an updated catalog.csv just re-indexes on
   next rollout, no manual step needed.

2. Manually via CLI, e.g. for local testing or forcing a re-ingest:

    python ingest.py --catalog-dir catalog/
    python ingest.py --catalog catalog/spring_summer.csv --images-dir catalog/spring_summer_images

Discovery convention (--catalog-dir / auto-ingest):
    catalog/
      spring_summer.csv
      spring_summer_images/        # optional, sibling dir named "<name>_images"
      autumn_winter.csv            # multiple catalogs can coexist
      autumn_winter_images/

CSV columns (matches the current catalog export):
    sku, title, description, price, currency, category, brand, image_ref,
    style, attributes

    "attributes" is a JSON object string, e.g. {"color": "sky blue", ...}.
    It is flattened into scalar metadata fields (attr_color, attr_print, ...)
    and folded into the embedded text so semantic search can match on color/
    material/silhouette, not just title/description.

JSON catalog is also supported (array of product dicts with the same
fields, "id" instead of "sku", "image" instead of "image_ref" -- see
catalog.sample.json).

--- Postgres duplication ---
Every ingest also duplicates the catalog into Postgres (`catalog.products`,
see ps_db.py). CSV remains the canonical source -- this is downstream
duplication only, not a read-path change (Chroma/bundle-solver reads are
unaffected). Same idempotent-upsert-on-every-startup semantics as the
Chroma indexing below; a Postgres outage/failure is logged and swallowed
per batch so it never blocks Chroma indexing or crashes the pod.

This module does not open or close its own Postgres pool. The pool is
created once by main.py's lifespan (ps_db.connect()) and held for the
whole pod lifetime -- FTS/trigram search needs it live at request time
too, not just during ingest, so ingest.py opening a second pool here would
stomp the module-global one in ps_db.py and orphan it. ingest_all() itself
runs inside asyncio.to_thread() (see main.py's lifespan), i.e. in a worker
thread with no event loop of its own, so this module calls
ps_db.upsert_products_sync() (a sync wrapper that bridges onto the loop
owning the pool) rather than awaiting ps_db.upsert_products() directly.

--- Image resolution ---
image_ref is resolved to a local path (via --images-dir / the sibling
"<name>_images" dir) and base64-inlined for the CLIP request, since the
images live in the Docker image, not on an external host. Passing
--images-base-url instead treats image_ref as relative to an http(s) base
URL and skips local reads entirely (kept for cases where images are hosted
externally instead of baked into the image).
"""

import argparse
import base64
import csv
import json
import logging
import mimetypes
import os
import sys

import ps_attribute_families
import ps_config as config
import ps_db
from ps_clients import get_image_collection, get_text_collection
from ps_embeddings import embed_images, embed_text

logging.basicConfig(level=os.environ.get("LOG_LEVEL", "INFO"))
log = logging.getLogger("ingest")

_IMAGE_MIME_FALLBACK = "image/jpeg"


def _chunks(seq, size):
    for i in range(0, len(seq), size):
        yield seq[i : i + size]


def _parse_attributes(raw):
    if not raw:
        return {}
    if isinstance(raw, dict):
        return raw
    try:
        parsed = json.loads(raw)
        return parsed if isinstance(parsed, dict) else {}
    except (json.JSONDecodeError, TypeError):
        log.warning("Could not parse attributes JSON: %r", raw)
        return {}


def _row_to_product(row):
    """Normalize a CSV row (sku/image_ref schema) to the internal product dict."""
    return {
        "id": row.get("sku") or row.get("id"),
        "title": row.get("title"),
        "description": row.get("description"),
        "category": row.get("category"),
        "brand": row.get("brand"),
        "style": row.get("style"),
        "price": row.get("price"),
        "currency": row.get("currency"),
        "image": row.get("image_ref") or row.get("image"),
        "attributes": _parse_attributes(row.get("attributes")),
    }


def load_catalog(path):
    ext = os.path.splitext(path)[1].lower()
    if ext == ".csv":
        with open(path, "r", encoding="utf-8", newline="") as f:
            catalog = [_row_to_product(row) for row in csv.DictReader(f)]
    elif ext == ".json":
        with open(path, "r", encoding="utf-8") as f:
            raw = json.load(f)
        if not isinstance(raw, list):
            raise ValueError("JSON catalog must be an array of products")
        catalog = [dict(p, attributes=_parse_attributes(p.get("attributes"))) for p in raw]
    else:
        raise ValueError(f"Unsupported catalog file extension: {ext} (expected .csv or .json)")

    for product in catalog:
        if not product.get("id") or not product.get("title"):
            raise ValueError(f"Product missing required 'id'/'title': {product}")
    return catalog


def _to_metadata(product, images_rel_dir=None):
    meta = {
        "title": product.get("title") or "",
        "description": product.get("description") or "",
        "category": product.get("category") or "",
        "brand": product.get("brand") or "",
        "style": product.get("style") or "",
        "price": float(product.get("price") or 0),
        "currency": product.get("currency") or "",
        "image": product.get("image") or "",
    }
    if images_rel_dir and product.get("image"):
        meta["image_path"] = f"{images_rel_dir}/{product['image']}"
    for key, value in (product.get("attributes") or {}).items():
        if isinstance(value, (str, int, float, bool)):
            meta[f"attr_{key}"] = value
        # non-scalar attribute values are dropped silently -- Chroma metadata
        # can't store them, and none of the known fields are nested today.
    return meta


def _text_document(product):
    attrs = product.get("attributes") or {}
    attr_text = ", ".join(f"{k}: {v}" for k, v in attrs.items() if isinstance(v, (str, int, float)))
    parts = [
        product.get("title", ""),
        product.get("category", ""),
        product.get("brand", ""),
        product.get("description", ""),
        product.get("style", ""),
        attr_text,
    ]
    return ". ".join(p for p in parts if p)


def _local_file_to_data_uri(path):
    mime, _ = mimetypes.guess_type(path)
    with open(path, "rb") as f:
        b64 = base64.b64encode(f.read()).decode("utf-8")
    return f"data:{mime or _IMAGE_MIME_FALLBACK};base64,{b64}"


def _resolve_image(image, images_dir, images_base_url):
    if not image:
        return None
    if image.startswith("http://") or image.startswith("https://") or image.startswith("data:"):
        return image
    if images_base_url:
        return f"{images_base_url.rstrip('/')}/{image.lstrip('/')}"
    if images_dir:
        # Trusted, catalog-controlled local file (baked into the image) --
        # read and inline here. embed_images() itself no longer reads local
        # paths, since it's also reachable from the public /search endpoint
        # with user-supplied image_url.
        return _local_file_to_data_uri(os.path.join(images_dir, image))
    return image


def discover_catalogs(catalog_dir):
    """
    Convention: <name>.csv or <name>.json directly inside catalog_dir, with
    an optional sibling <name>_images/ folder (e.g. spring_summer.csv +
    spring_summer_images/). Multiple catalogs can coexist (e.g. add
    autumn_winter.csv + autumn_winter_images/ later) -- all are ingested.

    Returns a list of (catalog_path, images_dir_or_None) tuples.
    """
    if not os.path.isdir(catalog_dir):
        return []
    found = []
    for entry in sorted(os.listdir(catalog_dir)):
        path = os.path.join(catalog_dir, entry)
        if not os.path.isfile(path):
            continue
        ext = os.path.splitext(entry)[1].lower()
        if ext not in (".csv", ".json"):
            continue
        name = os.path.splitext(entry)[0]
        images_dir = os.path.join(catalog_dir, f"{name}_images")
        found.append((path, images_dir if os.path.isdir(images_dir) else None))
    return found


def ingest_all(catalog_dir, batch_size=16):
    """Discover and ingest every catalog found under catalog_dir. Used both
    by the FastAPI startup hook and as a CLI convenience (--catalog-dir).

    Images are served by this same process over HTTP (see the
    /static/catalog mount in main.py) rather than read locally: the CLIP
    server only accepts images as fetchable http(s) URLs, not base64/data
    URIs -- a data URI is tokenized as plain text and blows past CLIP's
    77-token text limit."""
    catalogs = discover_catalogs(catalog_dir)
    if not catalogs:
        log.warning("No catalog files (.csv/.json) found in %s -- skipping ingest", catalog_dir)
        return
    for catalog_path, images_dir in catalogs:
        images_base_url = None
        images_rel_dir = None
        if images_dir:
            images_rel_dir = os.path.relpath(images_dir, catalog_dir).replace(os.sep, "/")
            images_base_url = f"{config.SELF_BASE_URL.rstrip('/')}/static/catalog/{images_rel_dir}"
        log.info("Ingesting %s (images_base_url=%s)", catalog_path, images_base_url or "none")
        ingest(
            catalog_path,
            images_dir=None,
            images_base_url=images_base_url,
            images_rel_dir=images_rel_dir,
            batch_size=batch_size,
        )


def _sync_to_postgres(catalog, batch_size):
    """Duplicate the catalog into Postgres (`catalog.products`) -- same
    idempotent-upsert-on-every-startup semantics as the Chroma indexing
    below. Does NOT open/close its own pool (see module docstring) --
    ps_db.upsert_products_sync() bridges each batch onto the pool/loop
    that main.py's lifespan already created and is holding for the app's
    lifetime. A Postgres outage/failure is logged and swallowed per batch:
    it must never block Chroma indexing, which is what search actually
    depends on.
    """
    synced, failed = 0, 0
    for batch in _chunks(catalog, batch_size):
        if ps_db.upsert_products_sync(batch):
            synced += len(batch)
        else:
            failed += len(batch)
    if failed:
        log.warning("Postgres catalog.products sync: %d rows synced, %d rows failed", synced, failed)
    else:
        log.info("Postgres catalog.products synced: %d rows", synced)


def _enrich_color_family(catalog):
    """Adds a closed-vocabulary `color_family` attribute (e.g. "warm",
    "blue") to every product that has a `color` attribute, using the same
    bundle_rules.md table the bundle solver uses (see
    ps_attribute_families.py) -- so it becomes filterable via Chroma
    `where` / Postgres `attributes->>'color_family'` without a separate
    taxonomy. Mutates `catalog` in place, before it reaches _to_metadata()/
    upsert_products(), so both Chroma metadata and the Postgres JSONB pick
    it up for free.

    Best-effort: bundle_rules.md is normally always present (baked into the
    same image as the catalog), but a deployment that ships a catalog
    without it should still be able to ingest for plain search -- just
    without this attribute -- rather than failing the whole ingest.
    """
    try:
        color_families = ps_attribute_families.load_color_families(config.BUNDLE_RULES_PATH)
    except Exception:
        log.warning(
            "Could not load color families from %s -- skipping color_family enrichment",
            config.BUNDLE_RULES_PATH,
            exc_info=True,
        )
        return
    for product in catalog:
        attrs = product.get("attributes") or {}
        family = ps_attribute_families.color_family_of(attrs.get("color"), color_families)
        if family:
            attrs["color_family"] = family
        product["attributes"] = attrs


def ingest(catalog_path, images_dir=None, images_base_url=None, images_rel_dir=None, batch_size=16):
    catalog = load_catalog(catalog_path)
    log.info("Loaded %d products from %s", len(catalog), catalog_path)

    _enrich_color_family(catalog)

    _sync_to_postgres(catalog, batch_size)

    text_col = get_text_collection()
    image_col = get_image_collection()

    total_text, total_image, failed_images = 0, 0, 0

    for batch in _chunks(catalog, batch_size):
        ids = [p["id"] for p in batch]
        docs = [_text_document(p) for p in batch]
        metas = [_to_metadata(p, images_rel_dir=images_rel_dir) for p in batch]

        text_embeddings = embed_text(docs, is_query=False)
        text_col.upsert(ids=ids, embeddings=text_embeddings, documents=docs, metadatas=metas)
        total_text += len(ids)

        image_items = [
            (p["id"], _resolve_image(p.get("image"), images_dir, images_base_url), meta)
            for p, meta in zip(batch, metas)
            if p.get("image")
        ]
        if image_items:
            image_ids = [i for i, _, _ in image_items]
            image_inputs = [ref for _, ref, _ in image_items]
            image_metas = [meta for _, _, meta in image_items]
            try:
                image_embeddings = embed_images(image_inputs)
                image_col.upsert(ids=image_ids, embeddings=image_embeddings, metadatas=image_metas)
                total_image += len(image_ids)
            except Exception:
                log.exception("Failed to embed/index images for ids=%s (indexed for text search only)", image_ids)
                failed_images += len(image_ids)

        log.info("Indexed batch of %d (text=%d, image=%d)", len(ids), len(ids), len(image_items))

    log.info(
        "Done. text_collection=%d, image_collection=%d, failed_images=%d",
        total_text,
        total_image,
        failed_images,
    )


def main():
    parser = argparse.ArgumentParser(description="Ingest a product catalog into ChromaDB")
    parser.add_argument("--catalog", default=None, help="Path to a single catalog .csv or .json file")
    parser.add_argument(
        "--catalog-dir",
        default=None,
        help="Auto-discover all <name>.csv/.json (+ optional <name>_images/) under this dir "
        "-- the same convention used for auto-ingest on pod startup",
    )
    parser.add_argument(
        "--images-base-url",
        default=None,
        help="HTTP base URL hosting the images; image_ref is resolved to <base>/<image_ref> "
        "and passed to CLIP as a URL (no local read, nothing bloats the repo/chart). "
        "Only applies with --catalog, not --catalog-dir.",
    )
    parser.add_argument(
        "--images-dir",
        default=None,
        help="Local dir to resolve image_ref against (read + base64-inlined). "
        "Only applies with --catalog, not --catalog-dir.",
    )
    parser.add_argument("--batch-size", type=int, default=16)
    args = parser.parse_args()

    if bool(args.catalog) == bool(args.catalog_dir):
        parser.error("Provide exactly one of --catalog or --catalog-dir")

    if args.images_base_url and args.images_dir:
        log.warning("--images-base-url takes precedence over --images-dir")

    try:
        if args.catalog_dir:
            ingest_all(args.catalog_dir, batch_size=args.batch_size)
        else:
            ingest(
                args.catalog,
                images_dir=args.images_dir,
                images_base_url=args.images_base_url,
                batch_size=args.batch_size,
            )
    except Exception:
        log.exception("Ingest failed")
        sys.exit(1)


if __name__ == "__main__":
    main()
