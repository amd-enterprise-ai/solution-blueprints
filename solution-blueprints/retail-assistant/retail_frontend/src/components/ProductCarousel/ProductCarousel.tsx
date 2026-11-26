// Copyright © Advanced Micro Devices, Inc., or its affiliates.
//
// SPDX-License-Identifier: MIT

import { useEffect } from "react";
import { ProductCard } from "@/components/ProductCard/ProductCard";
import { useSession } from "@/state/SessionContext";
import styles from "./ProductCarousel.module.css";

const PER_PAGE = 3;

const prefetched = new Map<string, HTMLImageElement>();

interface ProductCarouselProps {
  id: number;
  skus: string[];
  page: number;
}

function pageNumbers(pages: number, current: number): number[] {
  if (pages <= 5) return Array.from({ length: pages }, (_, i) => i);
  const keep = new Set([0, pages - 1, current, current - 1, current + 1]);
  return [...keep].filter((n) => n >= 0 && n < pages).sort((a, b) => a - b);
}

export function ProductCarousel({ id, skus, page }: ProductCarouselProps) {
  const { dispatch, productFor, addToCart, openPdp, isPending, inCart } = useSession();

  const pages = Math.max(1, Math.ceil(skus.length / PER_PAGE));
  const current = Math.min(page, pages - 1);
  const slice = skus.slice(current * PER_PAGE, current * PER_PAGE + PER_PAGE);
  const goto = (next: number) => dispatch({ type: "cards/page", id, page: next });

  useEffect(() => {
    // Only the current page plus its immediate neighbours -- prefetching
    // every result up front (this used to loop over all of `skus`) fires
    // one HTTP request per product the moment a carousel mounts, all
    // competing for the browser's ~6-connections-per-origin budget even
    // though only PER_PAGE are ever visible without a page click.
    const nearbyPages = new Set([current - 1, current, current + 1]);
    for (const pageIndex of nearbyPages) {
      if (pageIndex < 0 || pageIndex >= pages) continue;
      const pageSkus = skus.slice(pageIndex * PER_PAGE, pageIndex * PER_PAGE + PER_PAGE);
      for (const sku of pageSkus) {
        const url = productFor(sku)?.imageUrl;
        if (!url || prefetched.has(url)) continue;
        const image = new Image();
        image.src = url;
        prefetched.set(url, image);
      }
    }
  }, [skus, current, pages, productFor]);

  return (
    <div className={styles.carousel}>
      <div className={styles.cards}>
        {slice.map((sku, index) => {
          const product = productFor(sku);
          if (!product) return null;
          return (
            <ProductCard
              key={sku}
              product={product}
              position={current * PER_PAGE + index + 1}
              pending={isPending(sku)}
              added={inCart(sku)}
              onAdd={() => void addToCart(product)}
              onOpen={() => openPdp(product)}
            />
          );
        })}
      </div>

      <div className={`${styles.pager} ${pages <= 1 ? styles.single : ""}`}>
        <button
          type='button'
          className={styles.arrow}
          onClick={() => goto(current - 1)}
          disabled={current === 0}
          aria-label='Previous page'
        >
          <svg width='7' height='12' viewBox='0 0 7 12' fill='none'>
            <path
              d='M5.83325 10.8333L0.833252 5.83334L5.83325 0.833336'
              stroke='currentColor'
              strokeWidth='1.66667'
              strokeLinecap='round'
              strokeLinejoin='round'
            />
          </svg>
        </button>

        <div className={styles.pages}>
          {pageNumbers(pages, current).map((n, i, all) => (
            <span key={n} className={styles.pageSlot}>
              {i > 0 && n - all[i - 1] > 1 && <span className={styles.gap}>…</span>}
              <button
                type='button'
                className={`${styles.page} ${n === current ? styles.pageOn : ""}`}
                onClick={() => goto(n)}
              >
                {n + 1}
              </button>
            </span>
          ))}
        </div>

        <button
          type='button'
          className={styles.arrow}
          onClick={() => goto(current + 1)}
          disabled={current >= pages - 1}
          aria-label='Next page'
        >
          <svg width='7' height='12' viewBox='0 0 7 12' fill='none'>
            <path
              d='M0.833252 10.8333L5.83325 5.83334L0.833252 0.833336'
              stroke='currentColor'
              strokeWidth='1.66667'
              strokeLinecap='round'
              strokeLinejoin='round'
            />
          </svg>
        </button>

        <span className={styles.count}>{skus.length} found</span>
      </div>
    </div>
  );
}
