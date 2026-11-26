# Copyright © Advanced Micro Devices, Inc., or its affiliates.
#
# SPDX-License-Identifier: MIT

import asyncio
import io
import logging
import os
import uuid
from contextlib import asynccontextmanager
from typing import Optional

import ps_attribute_families
import ps_bundle_data as bundle_data
import ps_bundle_solver as bundle_solver
import ps_config as config
import ps_db as db
import uvicorn
from fastapi import FastAPI, File, Form, HTTPException, Request, UploadFile
from fastapi.encoders import jsonable_encoder
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse
from fastapi.staticfiles import StaticFiles
from ingest import ingest_all
from PIL import Image, UnidentifiedImageError
from ps_clients import get_chroma_client, get_image_collection, get_text_collection
from ps_embeddings import embed_images, embed_text, embed_text_via_clip
from ps_rank_fusion import reciprocal_rank_fusion
from ps_schemas import (
    Bundle,
    BundleAccessorySlot,
    BundleAccessorySlotsResponse,
    BundleItem,
    BundleProfile,
    BundleProfilesResponse,
    BundleSolveRequest,
    BundleSolveResponse,
    PreferenceOptions,
    ProductResult,
    SearchRequest,
    SearchResponse,
)
from pydantic import BaseModel

logging.basicConfig(level=os.environ.get("LOG_LEVEL", "INFO"))
log = logging.getLogger("product-search")

# Applies globally to every Image.open() in this process: caps the decoded
# pixel count so a small, well-compressed upload can't expand into a huge
# in-memory bitmap (decompression bomb). Raises Image.DecompressionBombError
# instead of silently allocating.
Image.MAX_IMAGE_PIXELS = config.MAX_IMAGE_PIXELS
bundle_log = logging.getLogger("product-search-bundle-optimizer")


def _sanitize_for_log(value: object) -> str:
    """Prevent log-forging by removing line-break characters from untrusted input."""
    return str(value).replace("\r", "").replace("\n", "")


SERVICE_NAME = "product-search"

# Browser-facing images are pre-compressed WebP living in a sibling
# "<dir>_web" directory alongside the full-resolution originals (same
# basename, swapped extension) -- ingest.py/embed_images() never go through
# this, they resolve image_ref straight against the original directory on
# disk, so embedding quality is untouched. This only ever rewrites the
# display URL handed back to the browser.
_DISPLAY_IMAGE_DIR_SUFFIX = "_web"
_DISPLAY_IMAGE_EXT = ".webp"


def _to_display_image_path(rel_path: str) -> str:
    directory, filename = rel_path.rsplit("/", 1)
    stem = filename.rsplit(".", 1)[0]
    return f"{directory}{_DISPLAY_IMAGE_DIR_SUFFIX}/{stem}{_DISPLAY_IMAGE_EXT}"


async def _run_ingest_in_background():
    # ingest_all() makes blocking HTTP calls (httpx.Client, sync) including,
    # for images, a self-request to this same process's /static/catalog --
    # so it must run in a worker thread, AFTER the app has started accepting
    # connections. Called fire-and-forget from lifespan (scheduled before
    # yield, actually runs concurrently once the server is live).
    try:
        await asyncio.to_thread(ingest_all, config.CATALOG_DIR)
    except Exception:
        # Don't crash the pod over a bad/missing catalog -- search just
        # returns empty/partial results until it's fixed and the pod restarts.
        log.exception("Catalog auto-ingest failed")


async def _run_bundle_precompute_in_background():
    # Bundle optimizer precompute: attribute enrichment + style-graph +
    # pairwise scores. Pure CPU work over the catalog CSV (no network, no
    # LLM) -- to_thread just keeps
    # it off the event loop while it runs, mirroring the ingest task above.
    # A failure here doesn't crash the pod: /bundle/solve and /bundle/profiles
    # 503 (via bundle_data.is_ready()) until it's fixed and the pod restarts,
    # but plain product search keeps working.
    try:
        await asyncio.to_thread(bundle_data.build, config.CATALOG_DIR, config.BUNDLE_RULES_PATH)
    except Exception:
        bundle_log.exception(
            "product-search-bundle-optimizer: precompute FAILED -- "
            "/bundle/solve and /bundle/profiles will 503 until fixed and the pod restarts"
        )


@asynccontextmanager
async def lifespan(app: FastAPI):
    # A Postgres outage here must NOT crash the pod (see ps_db.py docstring)
    # -- FTS/trigram just degrade to [] via db.is_connected(), search stays
    # up on Chroma alone.
    try:
        await db.connect()
    except Exception:
        log.exception(
            "ps_db.connect() failed at startup -- FTS/trigram search will be "
            "skipped, Chroma-based search still works"
        )

    if config.AUTO_INGEST_ON_STARTUP:
        asyncio.create_task(_run_ingest_in_background())
    else:
        log.info("AUTO_INGEST_ON_STARTUP=false, skipping catalog ingest")

    if config.BUNDLE_ENABLED:
        bundle_log.info("product-search-bundle-optimizer: BUNDLE_ENABLED=true, scheduling precompute")
        asyncio.create_task(_run_bundle_precompute_in_background())
    else:
        bundle_log.info("product-search-bundle-optimizer: BUNDLE_ENABLED=false, skipping precompute")

    try:
        yield
    finally:
        await db.close()


app = FastAPI(title=SERVICE_NAME, lifespan=lifespan)

# Serves catalog images (baked into this image, see product_search/catalog/)
# over plain HTTP so they can be handed to the CLIP embedding server as
# fetchable URLs -- it only accepts http(s) URLs, not base64/data URIs.
if os.path.isdir(config.CATALOG_DIR):
    app.mount("/static/catalog", StaticFiles(directory=config.CATALOG_DIR), name="catalog-static")
else:
    log.warning(
        "CATALOG_DIR %s does not exist -- /static/catalog not mounted, image ingest will be skipped", config.CATALOG_DIR
    )

# Scratch space for device-uploaded images (POST /search/image): same
# self-serving trick as the catalog, since the CLIP backend only accepts
# fetchable http(s) URLs, not raw bytes/base64.
os.makedirs(config.TMP_UPLOAD_DIR, exist_ok=True)
app.mount("/static/tmp", StaticFiles(directory=config.TMP_UPLOAD_DIR), name="tmp-static")


@app.exception_handler(RequestValidationError)
async def validation_exception_handler(request: Request, exc: RequestValidationError):
    # Explicit (rather than relying on FastAPI's default) so behavior is
    # consistent regardless of environment/version -- e.g. sending
    # multipart/form-data to POST /search (which expects JSON matching
    # SearchRequest) always gets a clean 422 pointing at the mistake, not a
    # raw traceback. Common case: use POST /search/image for file uploads.
    log.info("Request validation failed for %s %s: %s", request.method, request.url.path, exc.errors())
    return JSONResponse(status_code=422, content=jsonable_encoder({"detail": exc.errors()}))


@app.exception_handler(Exception)
async def unhandled_exception_handler(request: Request, exc: Exception):
    log.exception("Unhandled error for %s %s", request.method, request.url.path)
    return JSONResponse(status_code=500, content={"detail": "Internal server error"})


@app.get("/")
@app.get("/health")
def health():
    return {"service": SERVICE_NAME, "status": "ok"}


@app.get("/ready")
def ready():
    """Deeper check: Chroma reachable and both collections resolvable.
    Deliberately does NOT require the bundle precompute to be ready --
    a bundle-optimizer failure degrades only /bundle/*, not search, so it
    shouldn't take the whole pod out of rotation. Check bundle readiness via
    GET /bundle/profiles instead (503 until precompute finishes). Postgres
    is likewise not required here -- FTS/trigram degrade gracefully to
    Chroma-only, see ps_db.is_connected()."""
    try:
        get_chroma_client().heartbeat()
        get_text_collection()
        get_image_collection()
        return {
            "service": SERVICE_NAME,
            "status": "ready",
            "bundle_ready": bundle_data.is_ready(),
            "postgres_connected": db.is_connected(),
        }
    except Exception as exc:  # noqa: BLE001 - surface any dependency failure
        log.exception("readiness check failed")
        raise HTTPException(status_code=503, detail=str(exc)) from exc


def _query_collection(collection, embedding, top_k, where):
    res = collection.query(
        query_embeddings=[embedding],
        n_results=top_k,
        where=where or None,
    )
    ids = res["ids"][0] if res["ids"] else []
    metadatas = res["metadatas"][0] if res["metadatas"] else []
    meta_by_id = {doc_id: (meta or {}) for doc_id, meta in zip(ids, metadatas)}
    return ids, meta_by_id


def _strip_quotes(query: str) -> str:
    """websearch_to_tsquery() (used by search_fts) already understands a
    surrounding pair of double quotes as an explicit phrase-match request,
    so FTS gets `query` completely untouched. word_similarity() (used by
    search_trigram) has no such syntax -- the quote characters would just
    become two extra, mostly-noise trigrams and quietly under-score a real
    match -- so trigram gets the quotes stripped first. Both searches
    always run together; this is the only difference in how `query`
    reaches each of them.
    """
    q = query.strip()
    if len(q) >= 2 and q.startswith('"') and q.endswith('"'):
        return q[1:-1].strip()
    return q


_ATTR_PREFIX = "attr_"


def _extract_attributes(meta: dict) -> Optional[dict]:
    """Un-flatten ingest.py's `attr_{key}` Chroma metadata fields (e.g.
    `attr_color`, `attr_print`) back into a plain {key: value} dict for
    ProductResult.attributes. Chroma metadata values must be flat scalars,
    which is why ingest.py's _to_metadata() stores attributes this way
    instead of as a nested dict -- this is just the inverse of that.

    Every hit's `m` dict here (whether it came straight from a Chroma
    ranking or from the text_collection backfill for an FTS/trigram-only
    hit below) carries these attr_* fields, giving assistant-server's
    responder real catalog data to check a color/material request against.
    Returns None (not {}) when there's nothing to report, matching the
    schema's Optional[dict] default.
    """
    attrs = {k[len(_ATTR_PREFIX) :]: v for k, v in meta.items() if k.startswith(_ATTR_PREFIX)}
    return attrs or None


def _merge_where(
    where: Optional[dict],
    attribute_filters: Optional[dict],
    category: Optional[str] = None,
    price_max: Optional[float] = None,
) -> Optional[dict]:
    """Combines the existing Chroma `where` (e.g. category) with a
    structured attribute filter (e.g. {"color_family": "warm"} ->
    {"attr_color_family": "warm"}, matching ingest.py's attr_{key}
    metadata convention), a catalog `category` (the plain "category"
    metadata key -- a top-level product field, not an `attributes` entry,
    so it's never attr_-prefixed), and a `price_max` upper bound (Chroma's
    `$lt` numeric range operator) into a single Chroma metadata filter."""
    clauses = [where] if where else []
    if attribute_filters:
        clauses += [{f"attr_{k}": v} for k, v in attribute_filters.items()]
    if category:
        clauses.append({"category": category})
    if price_max is not None:
        clauses.append({"price": {"$lt": price_max}})
    if not clauses:
        return None
    return clauses[0] if len(clauses) == 1 else {"$and": clauses}


async def _run_search(
    query,
    image_input,
    top_k,
    where,
    attribute_filters=None,
    category: Optional[str] = None,
    price_max: Optional[float] = None,
):
    if not query and not image_input:
        raise HTTPException(status_code=400, detail="Provide 'query' and/or 'image_url'")

    text_col = get_text_collection()
    image_col = get_image_collection()
    merged_where = _merge_where(where, attribute_filters, category, price_max)

    # Each entry: (source_name, (ranked_ids, meta_by_id)). Over-fetch per
    # source so fusion has enough candidates before truncating to top_k.
    fetch_k = max(top_k * 3, 10)
    rankings = []

    if query:
        text_emb = (await asyncio.to_thread(embed_text, [query], is_query=True))[0]
        rankings.append(("text", await asyncio.to_thread(_query_collection, text_col, text_emb, fetch_k, merged_where)))

        # Route the same text query through the CLIP tower so it can also
        # retrieve visually (CLIP text/image share one embedding space).
        clip_text_emb = (await asyncio.to_thread(embed_text_via_clip, [query]))[0]
        rankings.append(
            ("image", await asyncio.to_thread(_query_collection, image_col, clip_text_emb, fetch_k, merged_where))
        )

        # FTS + trigram over catalog.products. Both always run together,
        # no branching by quotes/length/image-presence. Whatever `query`
        # the caller sends (plain user text, or an already-combined_query
        # with a VLM image description) flows into both: word_similarity() is
        # length-agnostic (query is always the needle, search_doc always
        # the haystack -- see ps_db.py) and search_fts's AND semantics
        # just return [] rather than noise on a long paragraph, so both
        # degrade safely instead of hurting the fusion. attribute_filters,
        # `category`, and `price_max` (not `where` -- that's Chroma-only
        # syntax) AND the same structured conditions onto these two sources,
        # so a color/category/price constraint narrows every source
        # identically instead of only the Chroma ones.
        fts_ids = await db.search_fts(
            query, fetch_k, attribute_filters=attribute_filters, category=category, price_max=price_max
        )
        rankings.append(("fts", (fts_ids, {})))

        trigram_query = _strip_quotes(query)
        trigram_ids = (
            await db.search_trigram(
                trigram_query, fetch_k, attribute_filters=attribute_filters, category=category, price_max=price_max
            )
            if trigram_query
            else []
        )
        rankings.append(("trigram", (trigram_ids, {})))

    if image_input:
        try:
            image_emb = (await asyncio.to_thread(embed_images, [image_input]))[0]
        except ValueError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc
        rankings.append(
            ("image", await asyncio.to_thread(_query_collection, image_col, image_emb, fetch_k, merged_where))
        )

    fused = reciprocal_rank_fusion([ids for _, (ids, _) in rankings])
    if not fused:
        return []

    meta_by_id: dict[str, dict] = {}
    matched_via: dict[str, set[str]] = {}
    for source_name, (ids, meta) in rankings:
        for doc_id in ids:
            meta_by_id.setdefault(doc_id, meta.get(doc_id, {}))
            matched_via.setdefault(doc_id, set()).add(source_name)

    ranked_ids = sorted(fused, key=fused.get, reverse=True)[:top_k]

    # FTS/trigram hits carry no Chroma metadata (empty dict, see rankings
    # above). Backfill from the text collection -- authoritative, ingest.py
    # puts every SKU there regardless of category -- for any id in the
    # final page that Chroma's own rankings didn't already cover.
    missing = [doc_id for doc_id in ranked_ids if not meta_by_id.get(doc_id)]
    if missing:
        got = await asyncio.to_thread(text_col.get, ids=missing)
        for doc_id, meta in zip(got.get("ids", []), got.get("metadatas", [])):
            meta_by_id[doc_id] = meta or {}

    results = []
    for doc_id in ranked_ids:
        m = meta_by_id.get(doc_id, {})
        results.append(
            ProductResult(
                id=doc_id,
                title=m.get("title", ""),
                description=m.get("description") or None,
                category=m.get("category") or None,
                brand=m.get("brand") or None,
                style=m.get("style") or None,
                price=m.get("price"),
                currency=m.get("currency") or None,
                image=m.get("image") or None,
                image_url=(
                    f"{config.SELF_BASE_URL.rstrip('/')}/static/catalog/{_to_display_image_path(m['image_path'])}"
                    if m.get("image_path")
                    else None
                ),
                attributes=_extract_attributes(m),
                score=round(fused[doc_id], 6),
                matched_via=sorted(matched_via.get(doc_id, [])),
            )
        )
    return results


@app.get("/search", response_model=SearchResponse)
async def search_get(q: str, top_k: int = 10, category: Optional[str] = None):
    """Curl-friendly variant, e.g.:
    curl "http://localhost:8001/search?q=red+running+shoes&top_k=5"
    """
    results = await _run_search(query=q, image_input=None, top_k=top_k, where=None, category=category)
    return SearchResponse(query=q, results=results)


@app.post("/search", response_model=SearchResponse)
async def search_post(req: SearchRequest):
    """Full variant: text, image, or both (hybrid), plus metadata filters."""
    results = await _run_search(
        query=req.query,
        image_input=req.image_url,
        top_k=req.top_k,
        where=req.where,
        attribute_filters=req.attribute_filters,
        category=req.category,
        price_max=req.price_max,
    )
    return SearchResponse(query=req.query, results=results)


@app.get("/catalog/preference-options", response_model=PreferenceOptions)
async def preference_options():
    """Known values for each structured attribute filter (see
    SearchRequest.attribute_filters) plus the catalog's closed set of
    `category` values, so assistant-server can map a customer's free-text
    preference/item-type onto a closed vocabulary instead of hardcoding/
    duplicating it on its own side. Categories come from Postgres (the
    catalog's own data), independent of bundle_rules.md/BUNDLE_ENABLED --
    this endpoint works even with the solver's precompute not ready.
    """
    color_families = ps_attribute_families.load_color_families(config.BUNDLE_RULES_PATH)
    categories = await db.list_categories()
    return PreferenceOptions(
        color_families=ps_attribute_families.known_color_families(color_families),
        categories=categories,
    )


def _flatten_to_rgb(image):
    """Convert to RGB, compositing any transparency onto a white background.

    A plain `.convert("RGB")` on an RGBA/LA/paletted-with-transparency image
    silently turns transparent pixels black (PIL just drops the alpha
    channel, keeping whatever RGB values happen to sit underneath it -- often
    all zeros). Product cutout photos are frequently transparent-background
    PNGs, so without this step the visual content sent to CLIP would be
    corrupted (a shirt on a "black background" embeds nothing like a shirt
    on white), making /search/image results look unrelated to the upload.
    """
    if image.mode in ("RGBA", "LA") or (image.mode == "P" and "transparency" in image.info):
        image = image.convert("RGBA")
        background = Image.new("RGB", image.size, (255, 255, 255))
        background.paste(image, mask=image.split()[-1])  # alpha channel as mask
        return background
    return image.convert("RGB")


@app.post("/search/image", response_model=SearchResponse)
async def search_by_uploaded_image(
    file: UploadFile = File(...),
    query: Optional[str] = Form(None),
    top_k: int = Form(10),
):
    """For device uploads (e.g. an HTML <input type="file">/FormData from the
    frontend), as opposed to POST /search's image_url which expects an
    already-hosted link. The file is decoded and re-encoded with Pillow (not
    just trusted by extension/content-type, both client-supplied and
    spoofable -- this is a public endpoint that then serves the result back
    out over HTTP, so it must actually be image data), written to a
    self-served scratch dir, embedded via its own http(s) URL (the only
    format the CLIP backend accepts), then deleted -- it's never persisted.

    curl -F "file=@shirt.jpg" -F "top_k=5" http://localhost:8001/search/image
    """
    # Read in bounded chunks and abort as soon as the limit is crossed, rather
    # than buffering the whole body first and checking its size afterwards.
    chunks = []
    total = 0
    chunk_size = 1024 * 1024
    while True:
        chunk = await file.read(chunk_size)
        if not chunk:
            break
        total += len(chunk)
        if total > config.MAX_UPLOAD_BYTES:
            raise HTTPException(
                status_code=400,
                detail=f"Image too large (max {config.MAX_UPLOAD_BYTES} bytes)",
            )
        chunks.append(chunk)
    content = b"".join(chunks)

    try:
        image = Image.open(io.BytesIO(content))
        image.verify()  # cheap structural check; invalidates the handle, so re-open below
        image = Image.open(io.BytesIO(content))
        image = _flatten_to_rgb(image)
    except (UnidentifiedImageError, OSError, Image.DecompressionBombError) as exc:
        raise HTTPException(status_code=400, detail="Uploaded file is not a valid image") from exc

    tmp_name = f"{uuid.uuid4().hex}.jpg"
    tmp_path = os.path.join(config.TMP_UPLOAD_DIR, tmp_name)
    image.save(tmp_path, format="JPEG", quality=90)

    try:
        image_url = f"{config.SELF_BASE_URL.rstrip('/')}/static/tmp/{tmp_name}"
        results = await _run_search(query, image_url, top_k, None)
        return SearchResponse(query=query, results=results)
    finally:
        try:
            os.remove(tmp_path)
        except OSError:
            log.warning("Failed to clean up temp upload %s", tmp_path)


# ─────────────────────── Bundle optimizer ───────────────────────


def _require_bundle_ready() -> None:
    if not bundle_data.is_ready():
        raise HTTPException(
            status_code=503,
            detail="bundle optimizer not ready (precompute still running, disabled, or failed at startup)",
        )


def _bundle_item(sku: str) -> BundleItem:
    row = bundle_data.by_sku()[sku]
    images_rel_dir = bundle_data.images_rel_dir()
    image_url = None
    if images_rel_dir and row.get("image_ref"):
        display_path = _to_display_image_path(f"{images_rel_dir}/{row['image_ref']}")
        image_url = f"{config.SELF_BASE_URL.rstrip('/')}/static/catalog/{display_path}"
    return BundleItem(
        id=row["sku"],
        title=row["title"],
        description=row.get("description") or None,
        category=row.get("category") or None,
        brand=row.get("brand") or None,
        style=row.get("style") or None,
        price=row.get("price"),
        currency=row.get("currency") or None,
        image=row.get("image_ref") or None,
        image_url=image_url,
    )


# ─────────────────────── SKU existence check ───────────────────────
# Used by assistant-server's chat-route citation guard (as_graph.py): the
# chat route has no search results to ground it, only a text summary of
# what's on screen, so a hallucinated "[SS-###] Title" can slip through the
# prompt's own citation instructions. This is a plain collection.get(ids=...)
# -- no embedding call, no similarity search, just "which of these ids do
# you actually have" -- so it's cheap enough to run on every chat-route reply.


class ProductLookupResponse(BaseModel):
    existing_ids: list[str]


@app.get("/products/lookup", response_model=ProductLookupResponse)
def products_lookup(ids: str):
    """`ids` is a comma-separated list of SKUs, e.g. ?ids=SS-001,SS-018.
    Returns whichever of them actually exist in the catalog, in no
    particular order; an id that isn't in the text collection isn't a real
    product, full stop -- ingest.py puts every catalog row there regardless
    of category, so this collection is authoritative for "does this SKU
    exist" even for a query that's really about a bundle item.
    """
    requested = [i.strip() for i in ids.split(",") if i.strip()]
    if not requested:
        return ProductLookupResponse(existing_ids=[])
    result = get_text_collection().get(ids=requested)
    return ProductLookupResponse(existing_ids=result.get("ids") or [])


def _accessory_slots_for_profile(profile: dict) -> list[str]:
    """The accessory slots (ps_bundle_solver.ACCESSORY_SLOTS) `profile`
    allows at all -- its require + optional lists, filtered to accessory
    slots (a profile's require list is mostly core slots like footwear)."""
    return [
        s
        for s in list(profile.get("require", [])) + list(profile.get("optional", []))
        if s in bundle_solver.ACCESSORY_SLOTS
    ]


@app.get("/bundle/profiles", response_model=BundleProfilesResponse)
def bundle_profiles():
    """Lets assistant-server learn the current occasion-profile enum (keys +
    human labels + allowed accessory slots) from bundle_rules.md at runtime,
    so the router LLM's prompt never hardcodes a profile list, and bundle.
    edit.run_bundle_augment_turn never hardcodes which accessory slots each
    occasion allows, both of which could drift from the rules file."""
    _require_bundle_ready()
    profiles = bundle_data.rules()["profiles"]
    return BundleProfilesResponse(
        profiles=[
            BundleProfile(key=k, label=v["label"], accessory_slots=_accessory_slots_for_profile(v))
            for k, v in profiles.items()
        ]
    )


@app.get("/bundle/accessory-slots", response_model=BundleAccessorySlotsResponse)
def bundle_accessory_slots():
    """Lets assistant-server learn the current accessory-slot vocabulary
    (key + catalog categories) from bundle_rules.md at runtime -- see
    BundleAccessorySlotsResponse's docstring. Iterates ACCESSORY_SLOTS
    (rather than bundle_data.rules()["slots"]'s own dict order) so the
    response order matches the solver's own authoritative slot list and
    silently drops a slot the rules file doesn't define, rather than
    erroring on a not-yet-configured catalog."""
    _require_bundle_ready()
    slots = bundle_data.rules()["slots"]
    return BundleAccessorySlotsResponse(
        slots=[
            BundleAccessorySlot(key=key, categories=slots[key]["categories"])
            for key in bundle_solver.ACCESSORY_SLOTS
            if key in slots
        ]
    )


@app.post("/bundle/solve", response_model=BundleSolveResponse)
def bundle_solve(req: BundleSolveRequest):
    """Pure algorithmic bundle solve -- no LLM, no network call beyond this
    one request/response. See ps_bundle_solver.solve() for the algorithm."""
    _require_bundle_ready()
    try:
        results = bundle_solver.solve(
            profile_key=req.profile_key,
            budget=req.budget,
            objective_key=req.objective_key,
            locked=req.locked,
            excluded=req.excluded,
            top_k=req.top_k,
            max_additions=req.max_additions,
            exact_core=req.exact_core,
            core_delta=req.core_delta,
            bypass_quality_floor=req.bypass_quality_floor,
            open_slots_from=req.open_slots_from,
            required_slot=req.required_slot,
        )
    except bundle_solver.BundleSolveError as exc:
        bundle_log.warning("product-search-bundle-optimizer: /bundle/solve bad request: %s", exc)
        raise HTTPException(status_code=400, detail=str(exc)) from exc

    bundles = [
        Bundle(
            items=[_bundle_item(sku) for sku in b["skus"]],
            score=b["score"],
            total=b["total"],
            why=b["why"],
        )
        for b in results
    ]
    try:
        safe_budget = float(req.budget)
    except (TypeError, ValueError):
        safe_budget = 0.0
    bundle_log.info(
        "product-search-bundle-optimizer: /bundle/solve profile=%s budget=%.2f objective=%s "
        "locked=%d excluded=%d -> %d bundle(s)",
        _sanitize_for_log(req.profile_key),
        safe_budget,
        _sanitize_for_log(req.objective_key),
        len(req.locked),
        len(req.excluded),
        len(bundles),
    )
    return BundleSolveResponse(bundles=bundles)


if __name__ == "__main__":
    port = int(os.environ.get("PORT", "8001"))
    uvicorn.run(app, host="0.0.0.0", port=port)
