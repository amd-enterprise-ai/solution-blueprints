// Copyright © Advanced Micro Devices, Inc., or its affiliates.
//
// SPDX-License-Identifier: MIT

import { FadeImage } from "@/components/FadeImage/FadeImage";
import { Spinner } from "@/components/Spinner/Spinner";
import { money } from "@/helpers/format";
import type { CatalogProduct } from "@/types";
import styles from "./ProductCard.module.css";

interface ProductCardProps {
  product: CatalogProduct;
  position: number;
  pending: boolean;
  added: boolean;
  onAdd: () => void;
  onOpen: () => void;
}

export function ProductCard({ product, position, pending, added, onAdd, onOpen }: ProductCardProps) {
  return (
    <article className={styles.card}>
      <span className={styles.badge}>{position}</span>

      <button type='button' className={styles.photo} onClick={onOpen} aria-label={`Open ${product.title}`}>
        {/* Only PER_PAGE cards render at a time (see ProductCarousel), so
            every visible card competes for the same connection budget --
            all of them get priority over anything off-screen. */}
        <FadeImage src={product.imageUrl} alt={product.title} loading='lazy' fetchPriority='high' />
      </button>

      <div className={styles.meta}>
        <p className={styles.brand}>{product.brand}</p>
        <p className={styles.title}>{product.title}</p>
        <p className={styles.price}>{money(product.price, product.currency)}</p>
      </div>

      <div className={styles.actions}>
        <button
          type='button'
          className={`${styles.add} ${added ? styles.added : ""}`}
          onClick={onAdd}
          disabled={pending || added}
        >
          {pending ? <Spinner label='Adding' /> : added ? "Added" : "Add"}
        </button>
        <button type='button' className={styles.open} onClick={onOpen}>
          Open
        </button>
      </div>
    </article>
  );
}
