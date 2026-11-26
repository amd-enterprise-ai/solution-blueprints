// Copyright © Advanced Micro Devices, Inc., or its affiliates.
//
// SPDX-License-Identifier: MIT

import { useEffect } from "react";
import { FadeImage } from "@/components/FadeImage/FadeImage";
import { Spinner } from "@/components/Spinner/Spinner";
import { money } from "@/helpers/format";
import { useSession } from "@/state/SessionContext";
import styles from "./ProductModal.module.css";

export function ProductModal() {
  const { state, closePdp, addToCart, isPending, inCart } = useSession();
  const product = state.pdp;

  useEffect(() => {
    if (!product) return;
    const escape = (event: KeyboardEvent) => {
      if (event.key === "Escape") closePdp();
    };
    document.addEventListener("keydown", escape);
    return () => document.removeEventListener("keydown", escape);
  }, [product, closePdp]);

  if (!product) return null;

  const specs = [
    ["Colour", product.attributes.color],
    ["Material", product.attributes.material],
    ["Cut", product.attributes.silhouette],
    ["Print", product.attributes.print],
  ].filter(([, value]) => Boolean(value)) as [string, string][];

  const added = inCart(product.sku);

  return (
    <div
      className={`${styles.modal} ${state.cartOpen ? styles.withCart : ""}`}
      role='dialog'
      aria-label={product.title}
    >
      <div className={styles.photo}>
        <FadeImage src={product.imageUrl} alt={product.title} />
      </div>

      <div className={styles.info}>
        <p className={styles.brand}>{product.brand}</p>
        <h2 className={styles.title}>{product.title}</h2>
        <p className={styles.price}>{money(product.price, product.currency)}</p>
        <p className={styles.description}>{product.description}</p>

        {specs.length > 0 && (
          <dl className={styles.specs}>
            {specs.map(([label, value]) => (
              <div key={label} className={styles.specRow}>
                <dt>{label}</dt>
                <dd>{value}</dd>
              </div>
            ))}
          </dl>
        )}

        {product.styleNote && (
          <div className={styles.styleNote}>
            <p className={styles.archetype}>{product.styleArchetype}</p>
            <p>{product.styleNote}</p>
          </div>
        )}

        <button
          type='button'
          className={`${styles.add} ${added ? styles.added : ""}`}
          onClick={() => void addToCart(product)}
          disabled={isPending(product.sku) || added}
        >
          {isPending(product.sku) ? <Spinner label='Adding' /> : added ? "Added to cart" : "Add to cart"}
        </button>
      </div>

      <button type='button' className={styles.close} onClick={closePdp} aria-label='Close'>
        ✕
      </button>
    </div>
  );
}
