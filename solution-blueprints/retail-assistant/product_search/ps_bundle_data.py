# Copyright © Advanced Micro Devices, Inc., or its affiliates.
#
# SPDX-License-Identifier: MIT

"""Bundle optimizer precompute: attribute enrichment, the style-notes
compatibility graph, and pairwise scores -- built once at startup and cached
in module-level state for ps_bundle_solver.py to read.

Reads rules from bundle_rules.md (via ps_bundle_rules) and the catalog CSV
directly (see ps_bundle_rules docstring for why this doesn't go through
Chroma).

No LLM, no network calls -- pure rule-based attribute extraction and
arithmetic over the catalog CSV, so it's fast (fractions of a second on 100
SKUs) and deterministic. Runs once at product-search startup (see main.py's
lifespan hook) and again only if explicitly rebuilt.
"""

import csv
import json
import logging
import os
import time
from pathlib import Path
from typing import Optional  # noqa: F401 (kept for readability of the getters' signatures)

from ps_attribute_families import color_family_of
from ps_bundle_rules import parse_rules_md

log = logging.getLogger("product-search-bundle-optimizer")

# Populated by build(); read by ps_bundle_solver.py via the getters below.
# A plain module-level cache (not a class) mirrors how ps_clients.py caches
# the Chroma client -- one process, one cache, no per-request rebuild.
_RULES: Optional[dict] = None
_CATALOG: Optional[list[dict]] = None
_BY_SKU: Optional[dict[str, dict]] = None
_PAIR_SCORES: Optional[dict[str, dict]] = None
_EDGES: Optional[list[dict]] = None
# Sibling "<name>_images" dir name, relative to CATALOG_DIR -- same discovery
# convention as ingest.py's discover_catalogs(), so bundle results can be
# served through the same /static/catalog mount as normal search hits.
_IMAGES_REL_DIR: Optional[str] = None

# Gazetteer of "other category" keywords a style note might mention, and the
# attribute words that narrow a mention down to specific items of that
# category. Unlike the rest of the ruleset this isn't in bundle_rules.md: it's
# a text-matching heuristic tied to English phrasing patterns, not a domain
# weight/threshold a merchandiser would tune.
CATEGORY_KEYWORDS = {
    "Shirts & Blouses": ["shirt", "blouse"],
    "T-Shirts & Tanks": ["tee", "tank", "t-shirt"],
    "Knitwear": ["cardigan", "sweater", "knit polo", "sleeveless vest"],
    "Dresses": ["dress", "sundress", "maxi"],
    "Jumpsuits": ["jumpsuit", "playsuit", "boilersuit"],
    "Shorts": ["shorts"],
    "Jeans": ["jeans"],
    "Trousers": ["trousers"],
    "Skirts": ["skirt", "sarong"],
    "Outerwear": ["blazer", "jacket", "trench", "overshirt"],
    "Sneakers": ["sneakers", "trainers", "slip-on"],
    "Sandals": ["sandals", "slides", "flip-flop"],
    "Espadrilles & Flats": ["espadrilles", "ballet flats", "ballerinas", "flats"],
    "Loafers & Mules": ["loafers", "mules", "slingback"],
    "Bags": ["tote", "bag", "basket", "clutch", "baguette"],
    "Hats": ["hat", "cap", "visor", "panama"],
    "Sunglasses": ["sunglasses"],
    "Jewellery": ["earring", "necklace", "pendant", "bracelet", "hoops"],
    "Belts & Scarves": ["belt", "scarf", "bandana"],
    "Swimwear": ["swimsuit", "bikini", "one-piece"],
}

ATTR_HINTS = [
    "white",
    "black",
    "navy",
    "striped",
    "linen",
    "denim",
    "raffia",
    "woven",
    "leather",
    "straw",
    "canvas",
    "heeled",
    "flat",
    "wedge",
    "platform",
    "flared",
    "wide-leg",
    "straight-leg",
    "cropped",
]


def _load_catalog_csv(catalog_path: str) -> list[dict]:
    with open(catalog_path, newline="", encoding="utf-8") as f:
        rows = list(csv.DictReader(f))
    for r in rows:
        r["price"] = float(r["price"])
        r["attrs"] = json.loads(r["attributes"])
        r["mood"] = r["style"].split("—")[0].strip() if "—" in r["style"] else r["style"].strip()
        r["style_note"] = r["style"].split("—", 1)[1].strip() if "—" in r["style"] else ""
    return rows


def _slot_of(row: dict, rules: dict) -> str:
    text = (row["title"] + " " + row["description"]).lower()
    for ov in rules["slot_overrides"]:
        if ov["keyword"] in text and row["category"] == "Knitwear":
            # Overrides only disambiguate inside Knitwear today (cardigan vs.
            # knit polo/tee).
            return ov["slot"]
    for slot, spec in rules["slots"].items():
        if row["category"] in spec["categories"]:
            return slot
    raise ValueError(f"bundle-optimizer: category with no slot mapping: {row['category']!r}")


def _formality_of(row: dict, rules: dict) -> int:
    # title+description only: a style note describes OTHER items ("wear it
    # with a blazer") and would otherwise drag a plain tee's formality up.
    f = rules["enrich"]["formality_base"][row["category"]]
    text = (row["title"] + " " + row["description"]).lower()
    for adj in rules["enrich"]["formality_adjust"]:
        if adj["keyword"] in text:
            f += adj["delta"]
    return max(1, min(5, f))


def _pattern_load_of(print_name: str, rules: dict) -> int:
    pl = rules["enrich"]["pattern_load"]
    if print_name == "solid":
        return 0
    return 2 if print_name in pl["loud"] else pl["default_printed"]


def _enrich(rows: list[dict], rules: dict) -> list[dict]:
    for r in rows:
        r["slot"] = _slot_of(r, rules)
        r["formality"] = _formality_of(r, rules)
        r["color_family"] = color_family_of(r["attrs"]["color"], rules["enrich"]["color_families"])
        r["pattern_load"] = _pattern_load_of(r["attrs"]["print"], rules)
    return rows


def _build_edges(rows: list[dict]) -> list[dict]:
    by_cat: dict[str, list[dict]] = {}
    for r in rows:
        by_cat.setdefault(r["category"], []).append(r)

    edges = []  # {a, b, mention, precise}
    for r in rows:
        note = r["style_note"].lower()
        if not note:
            continue
        for cat, keywords in CATEGORY_KEYWORDS.items():
            if cat == r["category"]:
                continue
            for kw in keywords:
                p = note.find(kw)
                if p < 0:
                    continue
                start = max(0, p - 45)
                mention = note[start : p + len(kw)]
                if start > 0 and " " in mention:
                    mention = mention.split(" ", 1)[1]
                mention = mention.strip()
                hints = [h for h in ATTR_HINTS if h in mention]
                targets = []
                for t in by_cat.get(cat, []):
                    t_text = (t["title"] + " " + t["description"] + " " + json.dumps(t["attrs"])).lower()
                    if all(h in t_text for h in hints):
                        targets.append(t)
                precise = bool(hints) and len(targets) < len(by_cat.get(cat, []))
                for t in targets or by_cat.get(cat, []):
                    edges.append({"a": r["sku"], "b": t["sku"], "mention": mention, "precise": precise})
                break
    best: dict[tuple, dict] = {}
    for e in edges:
        key = tuple(sorted([e["a"], e["b"]]))
        if key not in best or (e["precise"] and not best[key]["precise"]):
            best[key] = e
    return list(best.values())


def _pair_score(a: dict, b: dict, edge_set: set, rules: dict, weights: dict) -> tuple[float, list[str]]:
    s, hits = 0.0, []
    if tuple(sorted([a["sku"], b["sku"]])) in edge_set:
        s += weights["S-EDGE"]
        hits.append("S-EDGE")
    if a["mood"] == b["mood"]:
        s += weights["S-MOOD-MATCH"]
        hits.append("S-MOOD-MATCH")
    elif frozenset([a["mood"], b["mood"]]) in rules["mood_clash_pairs"]:
        s += weights["S-MOOD-CLASH"]
        hits.append("S-MOOD-CLASH")
    gap = abs(a["formality"] - b["formality"])
    if gap >= 2:
        s += weights["S-FORMALITY"] * (gap - 1)
        hits.append("S-FORMALITY")
    fa, fb = a["color_family"], b["color_family"]
    if fa != "neutral" and fb != "neutral":
        if fa == fb and fa != "multi":
            s += weights["S-COLOR-ECHO"]
            hits.append("S-COLOR-ECHO")
        elif frozenset([fa, fb]) in rules["color_clash_pairs"]:
            s += weights["S-COLOR"]
            hits.append("S-COLOR")
    return s, hits


def _build_pair_scores(rows: list[dict], edges: list[dict], rules: dict) -> dict:
    weights = {r["id"]: r["weight"] for r in rules["soft"]}
    edge_set = {tuple(sorted([e["a"], e["b"]])) for e in edges}
    out = {}
    for i, a in enumerate(rows):
        for b in rows[i + 1 :]:
            s, hits = _pair_score(a, b, edge_set, rules, weights)
            if s != 0.0:
                out[f'{a["sku"]}|{b["sku"]}'] = {"s": round(s, 2), "hits": hits}
    return out


def build(catalog_dir: str, rules_path: str) -> None:
    """Load bundle_rules.md + the catalog CSV, enrich, build the style graph
    and pairwise scores, and populate the module-level cache. Call once at
    startup (see main.py's lifespan hook); raises on any structural problem
    (missing category->slot mapping, malformed rules file, ...) so a bad
    rules edit fails the pod's readiness rather than silently degrading the
    bundle feature.
    """
    global _RULES, _CATALOG, _BY_SKU, _PAIR_SCORES, _EDGES, _IMAGES_REL_DIR

    t0 = time.perf_counter()
    rules = parse_rules_md(rules_path)
    catalog_path = os.path.join(catalog_dir, rules["catalog"])
    if not os.path.isfile(catalog_path):
        raise FileNotFoundError(
            f"bundle-optimizer: catalog file {catalog_path!r} (from bundle_rules.md's "
            f"'catalog:' line) not found under CATALOG_DIR={catalog_dir!r}"
        )

    # Mirrors ingest.discover_catalogs()'s "<name>_images" sibling-dir
    # convention, so a bundle item's image resolves through the SAME
    # /static/catalog mount a normal search hit uses.
    images_dir_name = f"{Path(rules['catalog']).stem}_images"
    _IMAGES_REL_DIR = images_dir_name if os.path.isdir(os.path.join(catalog_dir, images_dir_name)) else None

    rows = _load_catalog_csv(catalog_path)
    rows = _enrich(rows, rules)
    edges = _build_edges(rows)
    pair_scores = _build_pair_scores(rows, edges, rules)

    _RULES = rules
    _CATALOG = rows
    _BY_SKU = {r["sku"]: r for r in rows}
    _PAIR_SCORES = pair_scores
    _EDGES = edges

    elapsed_ms = (time.perf_counter() - t0) * 1000
    isolated = [r["sku"] for r in rows if not any(e["a"] == r["sku"] or e["b"] == r["sku"] for e in edges)]
    log.info(
        "product-search-bundle-optimizer: precompute done in %.0f ms -- "
        "%d SKU(s), %d style-edge(s) (%d precise), %d non-zero pair(s) of %d possible, "
        "%d SKU(s) with zero style edges",
        elapsed_ms,
        len(rows),
        len(edges),
        sum(1 for e in edges if e["precise"]),
        len(pair_scores),
        len(rows) * (len(rows) - 1) // 2,
        len(isolated),
    )
    if isolated:
        log.warning(
            "product-search-bundle-optimizer: SKU(s) with no style-graph edge (still eligible, "
            "just scored on formality/mood/color alone): %s",
            isolated[:10],
        )


def is_ready() -> bool:
    return _CATALOG is not None


_NOT_READY_MSG = (
    "product-search-bundle-optimizer: precompute not built yet -- "
    "call ps_bundle_data.build() at startup before using the solver"
)


def rules() -> dict:
    if _RULES is None:
        raise RuntimeError(_NOT_READY_MSG)
    return _RULES


def catalog() -> list[dict]:
    if _CATALOG is None:
        raise RuntimeError(_NOT_READY_MSG)
    return _CATALOG


def by_sku() -> dict[str, dict]:
    if _BY_SKU is None:
        raise RuntimeError(_NOT_READY_MSG)
    return _BY_SKU


def pair_scores() -> dict:
    if _PAIR_SCORES is None:
        raise RuntimeError(_NOT_READY_MSG)
    return _PAIR_SCORES


def edges() -> list[dict]:
    if _EDGES is None:
        raise RuntimeError(_NOT_READY_MSG)
    return _EDGES


def images_rel_dir() -> Optional[str]:
    _assert_ready()
    return _IMAGES_REL_DIR


def _assert_ready() -> None:
    if _CATALOG is None:
        raise RuntimeError(_NOT_READY_MSG)
