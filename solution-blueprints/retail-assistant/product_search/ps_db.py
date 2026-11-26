# Copyright © Advanced Micro Devices, Inc., or its affiliates.
#
# SPDX-License-Identifier: MIT

"""
Postgres duplication of the product catalog (`catalog.products`), mirroring
the isolation pattern from session_store/ss_db.py: one physical Postgres
instance, one schema per service, one dedicated least-privileged role per
schema -- not a shared user.

Bootstrap vs. runtime credentials
----------------------------------
POSTGRES_ADMIN_USER/PASSWORD (currently session-store's existing bootstrap
superuser -- see infraServices.postgres in values.yaml) idempotently
ensures:
  1. the POSTGRES_USER role exists (created if missing, password kept in
     sync with config on every startup -- cheap, harmless to repeat)
  2. the `catalog` schema exists, owned by POSTGRES_USER
  3. the `pg_trgm` extension exists -- extensions are database-scoped, not
     schema-scoped, so POSTGRES_USER (which only owns the `catalog` schema)
     can't CREATE EXTENSION itself even though pg_trgm is a "trusted"
     extension; this has to ride along on the admin connection too

This runs via bootstrap_role_and_schema() below, invoked ONLY by
ps_bootstrap.py -- a standalone script run as its own initContainer (see
templates/main-deployment.yaml's product-search initContainers), NOT by
connect()/the main app process. That container gets POSTGRES_ADMIN_USER/
PASSWORD in its env; the main product-search container never does -- so a
compromise of the running app (e.g. via its image-upload/Pillow decode
path) can't leak superuser credentials for the whole shared Postgres
instance, only its own least-privileged POSTGRES_USER. Every actual query
in this module (including the table/index DDL in connect() below) runs
through the POSTGRES_USER pool -- since POSTGRES_USER owns the `catalog`
schema, it automatically owns any table it creates inside it, no separate
GRANT needed, and it has no access to `sessions` (session_store's schema)
at all.

Full-text and trigram search
-----------------------------
`catalog.products` has two generated columns: `search_doc` (plain
concatenated text, including catalog.jsonb_values_to_text(attributes) so
attribute values like color/print are searchable too) and `search_tsv`
(english-config tsvector of the same text). search_fts() queries
search_tsv via websearch_to_tsquery(), which already understands a quoted
substring ("Nike Air Max") as an explicit phrase-match request (adjacent
words, in order) -- so callers pass `query` to search_fts() completely
untouched, quotes included.

search_trigram() queries search_doc via strict_word_similarity()/`<<%`,
not plain similarity()/`%` or word_similarity()/`<%`. Plain similarity()
compares the FULL trigram sets of both strings, so it tanks when one side
is much longer than the other (e.g. a short catalog title vs. a long
combined_query = user text + VLM image description from assistant-server's
as_vlm.py) even when the short string is clearly contained in the long
one. word_similarity() instead matches against the best CONTINUOUS EXTENT
of the second argument, so string length on that side barely matters --
but it lets that extent's boundaries fall mid-word, so a short query like
"red" can trigram-match the tail of an unrelated word (e.g.
"...embroidered") purely by character overlap. strict_word_similarity()
adds the requirement that the matched extent's boundaries fall on real
word boundaries, so a short query can still typo-match a whole word
("blak" -> "black") but can no longer "match" as a substring buried inside
an unrelated longer word.

This makes the match non-commutative -- the two arguments are NOT
interchangeable. `text1 <op> text2` means "is there a stretch inside text2
that resembles text1" -- text1 is the needle, text2 is the haystack. The
needle/haystack assignment is fixed for every caller: query is ALWAYS the
needle (first argument), search_doc is ALWAYS the haystack (second
argument), regardless of whether $1 came from plain user text or a long
combined_query.

Quotes: search_fts() gets `query` as-is (see above). search_trigram()
expects the caller to have already stripped a surrounding quote pair --
see main.py's _strip_quotes() -- since quote characters have no meaning
for trigram matching and would just become two extra (mostly noise)
trigrams, quietly under-scoring a real match.

threshold=0.3 is a starting point: strict scores are generally <= the
equivalent word_similarity score for the same pair (boundary-aligned
extents are a subset of all possible extents), so this remains reasonable
without being a precisely re-tuned value.

Pool lifetime
--------------
The pool is held for the app's entire lifetime (main.py's lifespan calls
connect()/close()). ingest.py must NOT call connect()/close() itself, or
it would stomp the module-global `_pool`/`_loop` mid-request and orphan
the original pool. Since ingest_all() runs inside asyncio.to_thread() (see
main.py's lifespan) it executes in a worker thread with no event loop of
its own, and asyncpg pools are bound to the loop they were created on --
so ingest.py can't simply `await upsert_products()` either. It calls
upsert_products_sync() instead, which schedules the coroutine onto the
loop captured in connect() (via run_coroutine_threadsafe) and blocks the
calling thread until it finishes.

Degradation: if Postgres is unreachable at startup, main.py's lifespan
catches the connect() failure and logs it -- search_fts()/search_trigram()
check is_connected() and return [] rather than raising, so product search
degrades to Chroma-only, same "outage doesn't crash the pod" philosophy as
the rest of this module. upsert_products_sync() degrades the same way for
ingest.

Known limitation: the role/schema/extension bootstrap below isn't
race-safe across concurrent replicas (two pods starting simultaneously
could both try CREATE ROLE/CREATE EXTENSION at once). Not an issue today
(product-search.replicas == 1); revisit with a retry-on-duplicate_object
if that ever changes.
"""

import asyncio
import json
import logging
from decimal import Decimal, InvalidOperation
from typing import Any, Optional

import asyncpg
import ps_config as config

log = logging.getLogger("product-search.db")

_pool: Optional[asyncpg.Pool] = None
_loop: Optional[asyncio.AbstractEventLoop] = None

# Table DDL + search columns/indexes. Written as ALTER ... rather than
# baked into the CREATE TABLE body, since this needs to run as a migration
# against a table that may already exist, not just a fresh CREATE.
SCHEMA = """
         CREATE TABLE IF NOT EXISTS catalog.products (
                                                         sku         TEXT PRIMARY KEY,
                                                         title       TEXT NOT NULL,
                                                         description TEXT,
                                                         category    TEXT,
                                                         brand       TEXT,
                                                         style       TEXT,
                                                         price       NUMERIC(12, 2),
             currency    TEXT,
             image       TEXT,
             attributes  JSONB NOT NULL DEFAULT '{}'::jsonb,
             created_at  TIMESTAMPTZ NOT NULL DEFAULT now(),
             updated_at  TIMESTAMPTZ NOT NULL DEFAULT now()
             );

         -- Flattens attributes (e.g. {"color": "cherry red", "print": "solid"})
         -- into plain space-joined text ("cherry red solid") so search_doc/
         -- search_tsv below can also see attribute values, not just
         -- title/description/category/brand/style.
         -- Declared IMMUTABLE (a pure function of its jsonb input, same as
         -- the built-in jsonb_each_text it wraps) so it's usable inside a
         -- GENERATED ALWAYS AS expression. CREATE OR REPLACE keeps the
         -- function's OID stable across restarts, which is what lets the
         -- generated columns below depend on it safely on every re-run.
         CREATE OR REPLACE FUNCTION catalog.jsonb_values_to_text(j JSONB)
             RETURNS TEXT
             LANGUAGE sql
             IMMUTABLE
         AS $func$
         SELECT coalesce(string_agg(value, ' '), '')
         FROM jsonb_each_text(j)
                  $func$;

         -- search_doc/search_tsv are dropped and recreated on every startup
         -- (not just ADD COLUMN IF NOT EXISTS) so a definition change to
         -- these columns lands on a cluster where the table already
         -- exists, not only on a brand new one. Safe to repeat: both are
         -- pure STORED-generated columns recomputed from
         -- title/description/.../attributes, never
         -- a source of truth themselves, so dropping+recreating never loses
         -- data. CASCADE takes their GIN indexes down with them; both are
         -- recreated with IF NOT EXISTS immediately after.
         ALTER TABLE catalog.products DROP COLUMN IF EXISTS search_doc CASCADE;
         ALTER TABLE catalog.products DROP COLUMN IF EXISTS search_tsv CASCADE;

         ALTER TABLE catalog.products
             ADD COLUMN search_doc TEXT GENERATED ALWAYS AS (
                 coalesce(title, '') || ' ' ||
                 coalesce(description, '') || ' ' ||
                 coalesce(category, '') || ' ' ||
                 coalesce(brand, '') || ' ' ||
                 coalesce(style, '') || ' ' ||
                 catalog.jsonb_values_to_text(attributes)
                 ) STORED;

         ALTER TABLE catalog.products
             ADD COLUMN search_tsv TSVECTOR GENERATED ALWAYS AS (
                 to_tsvector(
                         'english',
                         coalesce(title, '') || ' ' ||
                         coalesce(description, '') || ' ' ||
                         coalesce(category, '') || ' ' ||
                         coalesce(brand, '') || ' ' ||
                         coalesce(style, '') || ' ' ||
                         catalog.jsonb_values_to_text(attributes)
                 )
                 ) STORED;

         CREATE INDEX IF NOT EXISTS products_search_tsv_gin
             ON catalog.products USING GIN (search_tsv);

         CREATE INDEX IF NOT EXISTS products_search_doc_trgm_gin
             ON catalog.products USING GIN (search_doc public.gin_trgm_ops); \
         """


async def bootstrap_role_and_schema() -> None:
    """Run by ps_bootstrap.py's initContainer, via a short-lived admin
    connection -- NOT called from connect()/the main app process, see
    module docstring. Idempotent: safe to repeat on every pod restart
    (same as the rest of this codebase's startup DDL/upsert patterns)."""
    user = config.POSTGRES_USER
    # Password is our own config value, not user input, but escaped anyway
    # for consistency with the SQL-injection guard already used elsewhere
    # in this monorepo's seed SQL (single-quote doubling).
    safe_password = config.POSTGRES_PASSWORD.replace("'", "''")

    admin_conn = await asyncpg.connect(
        host=config.POSTGRES_HOST,
        port=config.POSTGRES_PORT,
        database=config.POSTGRES_DB,
        user=config.POSTGRES_ADMIN_USER,
        password=config.POSTGRES_ADMIN_PASSWORD,
    )
    try:
        await admin_conn.execute(
            f"""
            DO $do$
            BEGIN
                IF NOT EXISTS (SELECT FROM pg_catalog.pg_roles WHERE rolname = '{user}') THEN
                    CREATE ROLE "{user}" WITH LOGIN;
                END IF;
            END
            $do$;
            """
        )
        # Keep the password in sync with config every startup (covers
        # rotation without a manual step; harmless no-op otherwise).
        await admin_conn.execute(f"ALTER ROLE \"{user}\" WITH PASSWORD '{safe_password}';")
        await admin_conn.execute(f'CREATE SCHEMA IF NOT EXISTS catalog AUTHORIZATION "{user}";')
        # pg_trgm is trusted (PG13+) but still needs CREATE on the database
        # itself, which POSTGRES_USER deliberately doesn't have -- runs
        # once here, same as the role/schema bootstrap above.
        await admin_conn.execute("CREATE EXTENSION IF NOT EXISTS pg_trgm;")
        log.info("Postgres bootstrap ok: role=%s schema=catalog extension=pg_trgm", user)
    finally:
        await admin_conn.close()


async def connect() -> None:
    global _pool, _loop
    _loop = asyncio.get_running_loop()
    _pool = await asyncpg.create_pool(
        host=config.POSTGRES_HOST,
        port=config.POSTGRES_PORT,
        database=config.POSTGRES_DB,
        user=config.POSTGRES_USER,
        password=config.POSTGRES_PASSWORD,
        min_size=1,
        max_size=10,
        max_inactive_connection_lifetime=60.0,
        command_timeout=30.0,
    )
    async with _pool.acquire() as conn:
        await conn.execute(SCHEMA)


async def close() -> None:
    global _pool, _loop
    if _pool is not None:
        await _pool.close()
        _pool = None
    _loop = None


def is_connected() -> bool:
    """Used by search_fts()/search_trigram()/upsert_products_sync() to
    degrade gracefully instead of raising when Postgres is unreachable --
    see module docstring."""
    return _pool is not None


def _get_pool() -> asyncpg.Pool:
    assert _pool is not None, "ps_db.connect() must run before any query"
    return _pool


def _to_price(value: Any) -> Optional[Decimal]:
    if value in (None, ""):
        return None
    try:
        return Decimal(str(value))
    except InvalidOperation:
        log.warning("Could not parse price %r as Decimal -- storing NULL", value)
        return None


async def upsert_products(products: list[dict]) -> None:
    """products: the normalized dicts from ingest.py's load_catalog() --
    keys `id`, `title`, `description`, `category`, `brand`, `style`,
    `price`, `currency`, `image`, `attributes` (dict).

    Must be awaited from the same event loop the pool was created on
    (i.e. the one connect() ran on). Called directly from within that
    loop; called from a worker thread with no loop of its own, use
    upsert_products_sync() instead.
    """
    if not products:
        return
    rows = [
        (
            p["id"],
            p.get("title"),
            p.get("description"),
            p.get("category"),
            p.get("brand"),
            p.get("style"),
            _to_price(p.get("price")),
            p.get("currency"),
            p.get("image"),
            json.dumps(p.get("attributes") or {}),
        )
        for p in products
    ]
    async with _get_pool().acquire() as conn:
        await conn.executemany(
            """
      INSERT INTO catalog.products
      (sku, title, description, category, brand, style, price, currency, image, attributes)
      VALUES ($1, $2, $3, $4, $5, $6, $7, $8, $9, $10::jsonb)
          ON CONFLICT (sku) DO UPDATE SET
          title       = EXCLUDED.title,
                                   description = EXCLUDED.description,
                                   category    = EXCLUDED.category,
                                   brand       = EXCLUDED.brand,
                                   style       = EXCLUDED.style,
                                   price       = EXCLUDED.price,
                                   currency    = EXCLUDED.currency,
                                   image       = EXCLUDED.image,
                                   attributes  = EXCLUDED.attributes,
                                   updated_at  = now()
      """,
            rows,
        )


def upsert_products_sync(products: list[dict]) -> bool:
    """Bridge for ingest.py: ingest_all() runs inside asyncio.to_thread()
    (see main.py's lifespan), so it executes in a worker thread with no
    event loop of its own -- it cannot `await upsert_products()` directly,
    even though the pool already exists (created once by main.py's
    lifespan calling connect() at startup). asyncpg pools are bound to the
    loop they were created on, so a fresh `asyncio.run()` in the worker
    thread would not be able to use this pool either -- this schedules the
    coroutine onto the ORIGINAL loop (captured in connect()) via
    run_coroutine_threadsafe() and blocks the calling thread until it's
    done.

    Returns True on success, False if Postgres isn't connected or the
    write failed -- ingest.py uses this to log how much of the sync
    actually landed, without this module needing to know about ingest's
    batching/logging.
    """
    if _pool is None or _loop is None:
        log.warning("Postgres not connected -- skipping catalog sync for this batch")
        return False
    future = asyncio.run_coroutine_threadsafe(upsert_products(products), _loop)
    try:
        future.result()
        return True
    except Exception:
        log.exception("Postgres catalog sync failed for this batch (Chroma indexing continues)")
        return False


# Only "color_family" exists today (see ps_schemas.AttributeFilterKey / the
# fit/style follow-up iteration). Kept as a single named extraction rather
# than a generic key-driven loop building the column expression from
# `attribute_filters` at runtime -- CodeQL (rightly) flags any SQL query
# text assembled with an f-string that traces back to request-controlled
# data as "SQL query built from user-controlled sources", regardless of an
# allow-list check elsewhere. search_fts()/search_trigram() below use the
# extracted VALUE only as a bound query parameter, and the query text
# itself is now a plain string literal with no per-key interpolation at
# all -- there's no longer any code path where request-controlled text can
# reach the query string.
def _color_family_filter(attribute_filters: Optional[dict[str, str]]) -> Optional[str]:
    if not attribute_filters:
        return None
    for key in attribute_filters:
        if key != "color_family":
            raise ValueError(f"unsupported attribute filter key: {key!r}")
    return attribute_filters.get("color_family")


# Shared by search_fts()/search_trigram() below: builds the `AND ...`
# clause(s) for whichever of color_family/category/price_max were passed,
# as bound-parameter placeholders starting at $<start_index>, plus the
# matching values in the same order. Every clause string here is one of a
# small fixed set of literals chosen by this function itself -- never text
# derived from `query`/request-controlled input -- only the bound VALUES
# vary, so this stays clear of the "SQL built from user-controlled sources"
# pattern CodeQL flags for f-string-assembled query text (same reasoning as
# _color_family_filter's module comment above).
def _build_catalog_filters(
    attribute_filters: Optional[dict[str, str]],
    category: Optional[str],
    price_max: Optional[float],
    start_index: int,
) -> tuple[str, list]:
    clauses = []
    params: list = []
    idx = start_index
    color_family = _color_family_filter(attribute_filters)
    if color_family is not None:
        clauses.append(f"attributes->>'color_family' = ${idx}")
        params.append(color_family)
        idx += 1
    if category is not None:
        clauses.append(f"category = ${idx}")
        params.append(category)
        idx += 1
    if price_max is not None:
        clauses.append(f"price < ${idx}")
        params.append(price_max)
        idx += 1
    return "".join(f" AND {clause}" for clause in clauses), params


async def search_fts(
    query: str,
    limit: int,
    attribute_filters: Optional[dict[str, str]] = None,
    category: Optional[str] = None,
    price_max: Optional[float] = None,
) -> list[str]:
    """Stemmed (english-config) full-text search over search_tsv.
    `query` is passed to websearch_to_tsquery() untouched -- it already
    understands a quoted substring as a phrase-match request, so callers
    should NOT strip quotes before calling this (contrast search_trigram).

    `attribute_filters` (e.g. {"color_family": "warm"}), `category`, and
    `price_max` each AND an exact/bound condition onto the query when given
    -- see _build_catalog_filters.
    """
    if not is_connected():
        return []
    q = query.strip()
    if not q:
        return []
    try:
        extra_sql, extra_params = _build_catalog_filters(attribute_filters, category, price_max, start_index=2)
        limit_index = 2 + len(extra_params)
        async with _get_pool().acquire() as conn:
            rows = await conn.fetch(
                f"""
            SELECT sku
            FROM catalog.products
            WHERE search_tsv @@ websearch_to_tsquery('english', $1){extra_sql}
            ORDER BY ts_rank(search_tsv, websearch_to_tsquery('english', $1)) DESC
                LIMIT ${limit_index}
            """,
                q,
                *extra_params,
                limit,
            )
        return [r["sku"] for r in rows]
    except Exception:
        log.exception("search_fts failed -- degrading to other search sources")
        return []


async def list_categories() -> list[str]:
    """Distinct, non-null `category` values currently in the catalog --
    the closed vocabulary assistant-server maps a customer's free-text item
    type onto (mirrors color_family's role for color), exposed via GET
    /catalog/preference-options. Empty list (not an error) when Postgres
    isn't reachable, same degrade-gracefully convention as search_fts/
    search_trigram."""
    if not is_connected():
        return []
    async with _get_pool().acquire() as conn:
        rows = await conn.fetch(
            "SELECT DISTINCT category FROM catalog.products WHERE category IS NOT NULL ORDER BY category"
        )
    return [r["category"] for r in rows]


async def search_trigram(
    query: str,
    limit: int,
    threshold: float = 0.3,
    attribute_filters: Optional[dict[str, str]] = None,
    category: Optional[str] = None,
    price_max: Optional[float] = None,
) -> list[str]:
    """Trigram STRICT word-similarity search over search_doc.

    Uses strict_word_similarity()/`<<%`, not plain word_similarity()/`<%`.
    Both find the best-matching continuous extent of `search_doc` for the
    `query` needle, but plain word_similarity lets that extent start/end
    MID-WORD -- e.g. a query for "red" can trigram-match the tail of an
    unrelated word like "embroidered" purely by character overlap, even
    though the color red has nothing to do with it. strict_word_similarity
    forces the matched extent's boundaries onto real word boundaries, so a
    short query can no longer "match" as a substring buried inside an
    unrelated longer word -- it can still typo-match a whole word (e.g.
    "blak" still finds "black": the extent "black" IS a real word), which
    is the actual typo-tolerance this search exists for.

    `query` is the needle (first argument), search_doc is the haystack
    (second argument) -- see module docstring for why this direction is
    fixed for every caller. Callers should strip a surrounding quote pair
    before calling this (contrast search_fts, which wants quotes intact).

    threshold=0.3 is a starting point: strict scores are generally <= the
    equivalent word_similarity score for the same pair, so this remains
    reasonable without being a precisely re-tuned value.
    """
    if not is_connected():
        return []
    q = query.strip()
    if not q:
        return []
    try:
        extra_sql, extra_params = _build_catalog_filters(attribute_filters, category, price_max, start_index=2)
        limit_index = 2 + len(extra_params)
        async with _get_pool().acquire() as conn:
            async with conn.transaction():
                # Transaction-local override (is_local=true) -- doesn't
                # leak the threshold to other queries on a pooled
                # connection.
                await conn.execute(
                    "SELECT set_config('pg_trgm.strict_word_similarity_threshold', $1, true)",
                    str(threshold),
                )
                rows = await conn.fetch(
                    f"""
              SELECT sku
              FROM catalog.products
              WHERE $1 <<% search_doc{extra_sql}
              ORDER BY strict_word_similarity($1, search_doc) DESC
                  LIMIT ${limit_index}
              """,
                    q,
                    *extra_params,
                    limit,
                )
        return [r["sku"] for r in rows]
    except Exception:
        log.exception("search_trigram failed -- degrading to other search sources")
        return []
