// Copyright © Advanced Micro Devices, Inc., or its affiliates.
//
// SPDX-License-Identifier: MIT

import Papa from "papaparse";
import type { CatalogAttributes, CatalogProduct, ProductHit } from "@/types";

// product-search mounts its whole catalog dir at /static/catalog (CSV and
// images alike), and main.py forwards /api/catalog/<tail> to it. So the same
// file the backend ingested is readable here -- no second source of truth.
const CATALOG_BASE = "/api/catalog/static/catalog";
const CATALOG_CSV = `${CATALOG_BASE}/spring_summer.csv`;
const IMAGE_DIR = `${CATALOG_BASE}/spring_summer_images`;
// Browser-facing images are pre-compressed WebP in a sibling "_web" dir
// (same basename, swapped extension) -- product-search's own image_url
// (rewriteImageUrl below) follows the same convention server-side, so
// embeddings (which read the original PNGs straight off disk) never see
// this and stay full quality.
const IMAGE_DIR_WEB = `${IMAGE_DIR}_web`;

function toDisplayImageUrl(imageRef: string): string {
  const stem = imageRef.replace(/\.[^./]+$/, "");
  return `${IMAGE_DIR_WEB}/${stem}.webp`;
}

interface CatalogRow {
  sku: string;
  title: string;
  description: string;
  price: string;
  currency: string;
  category: string;
  brand: string;
  image_ref: string;
  style: string;
  attributes: string;
}

/**
 * The catalog `style` column packs archetype and styling advice into one
 * string: "Coastal — wear it open over a ribbed tank…". The PDP shows them
 * separately (archetype as the block label, the rest as the Style note).
 */
export function splitStyle(style: string): { archetype: string; note: string } {
  const parts = (style ?? "").split("—");
  if (parts.length < 2) return { archetype: "", note: (style ?? "").trim() };
  return { archetype: parts[0].trim(), note: parts.slice(1).join("—").trim() };
}

function parseAttributes(raw: string): CatalogAttributes {
  if (!raw) return {};
  try {
    const parsed = JSON.parse(raw);
    return typeof parsed === "object" && parsed !== null ? (parsed as CatalogAttributes) : {};
  } catch {
    return {};
  }
}

function toProduct(row: CatalogRow): CatalogProduct {
  const { archetype, note } = splitStyle(row.style);
  return {
    sku: row.sku,
    title: row.title,
    description: row.description ?? "",
    price: Number.parseFloat(row.price) || 0,
    currency: row.currency || "USD",
    category: row.category ?? "",
    brand: row.brand ?? "",
    imageRef: row.image_ref ?? "",
    imageUrl: row.image_ref ? toDisplayImageUrl(row.image_ref) : "",
    styleArchetype: archetype,
    styleNote: note,
    attributes: parseAttributes(row.attributes),
  };
}

let catalogPromise: Promise<CatalogProduct[]> | null = null;

/** Loaded once per page and memoised; the catalog is static for a session. */
export function loadCatalog(): Promise<CatalogProduct[]> {
  if (!catalogPromise) {
    catalogPromise = fetch(CATALOG_CSV)
      .then((resp) => {
        if (!resp.ok) throw new Error(`catalog ${resp.status}`);
        return resp.text();
      })
      .then((text) => {
        const parsed = Papa.parse<CatalogRow>(text, {
          header: true,
          skipEmptyLines: true,
        });
        return parsed.data.filter((row) => row.sku && row.title).map(toProduct);
      })
      .catch((err) => {
        catalogPromise = null; // let a later call retry
        throw err;
      });
  }
  return catalogPromise;
}

export function indexBySku(products: CatalogProduct[]): Map<string, CatalogProduct> {
  return new Map(products.map((p) => [p.sku, p]));
}

/**
 * Fall back to the search hit itself when a SKU isn't in the catalog (a stale
 * index, or a catalog swapped underneath us) -- a card must still render.
 */
export function fromHit(hit: ProductHit): CatalogProduct {
  const { archetype, note } = splitStyle(hit.style ?? "");
  return {
    sku: hit.id,
    title: hit.title,
    description: hit.description ?? "",
    price: hit.price ?? 0,
    currency: hit.currency ?? "USD",
    category: hit.category ?? "",
    brand: hit.brand ?? "",
    imageRef: hit.image ?? "",
    imageUrl: rewriteImageUrl(hit.image_url),
    styleArchetype: archetype,
    styleNote: note,
    attributes: {},
  };
}

/**
 * product-search returns image_url on its own in-cluster DNS name, which the
 * browser can't resolve -- point it back through our passthrough. Only needed
 * for products we couldn't resolve against the catalog.
 */
export function rewriteImageUrl(url?: string | null): string {
  if (!url) return "";
  try {
    return `/api/catalog${new URL(url, window.location.origin).pathname}`;
  } catch {
    return url;
  }
}

export function resolveHits(hits: ProductHit[], bySku: Map<string, CatalogProduct>): CatalogProduct[] {
  return hits.map((hit) => bySku.get(hit.id) ?? fromHit(hit));
}
