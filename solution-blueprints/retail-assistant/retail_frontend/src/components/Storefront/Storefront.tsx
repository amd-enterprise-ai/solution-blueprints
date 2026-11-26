// Copyright © Advanced Micro Devices, Inc., or its affiliates.
//
// SPDX-License-Identifier: MIT

import { FadeImage } from "@/components/FadeImage/FadeImage";
import { money } from "@/helpers/format";
import { useSession } from "@/state/SessionContext";
import styles from "./Storefront.module.css";

export function Storefront() {
  const { state, dispatch, openPdp } = useSession();
  const count = state.cart?.item_count ?? 0;

  return (
    <div className={styles.shop}>
      <header className={styles.header}>
        <span className={styles.logo}>
          Shop<b>Assist</b>
        </span>
        <nav className={styles.nav}>
          <a href='#'>Women</a>
          <a href='#'>New in</a>
          <a href='#'>Spring / Summer</a>
          <a href='#'>Editorial</a>
        </nav>
        <button
          type='button'
          className={styles.cartButton}
          onClick={() => dispatch({ type: state.cartOpen ? "cart/close" : "cart/open" })}
        >
          <svg width='17' height='17' viewBox='0 0 24 24' fill='none' stroke='currentColor' strokeWidth='1.5'>
            <path d='M6 2 3 6v14a2 2 0 0 0 2 2h14a2 2 0 0 0 2-2V6l-3-4H6zM3 6h18M16 10a4 4 0 0 1-8 0' />
          </svg>
          Cart
          <span className={`${styles.count} ${count > 0 ? styles.countOn : ""}`}>{count}</span>
        </button>
      </header>

      <section className={styles.hero}>
        <div>
          <p className={styles.eyebrow}>Collection 001 — 100 pieces</p>
          <h1>
            Spring / Summer 2026
            <br />
            <em>Linen, light and long lunches.</em>
          </h1>
        </div>
        <p className={styles.heroNote}>
          Twenty categories. Eight houses. Ask for what you want — or describe it, or show a photo.
        </p>
      </section>

      <section className={styles.grid}>
        {state.catalog.map((product, index) => (
          <button key={product.sku} type='button' className={styles.tile} onClick={() => openPdp(product)}>
            <span className={styles.photo}>
              {/* First row (typical desktop grid) gets priority over the
                  rest of the 12-item grid competing for the same
                  connection budget. */}
              <FadeImage
                src={product.imageUrl}
                alt={product.title}
                loading='lazy'
                fetchPriority={index < 4 ? "high" : "low"}
              />
            </span>
            <span className={styles.meta}>
              <span className={styles.brand}>{product.brand}</span>
              <span className={styles.title}>{product.title}</span>
              <span className={styles.price}>{money(product.price, product.currency)}</span>
            </span>
          </button>
        ))}

        {state.catalogStatus === "error" && <p className={styles.empty}>Catalog unavailable right now.</p>}
      </section>
    </div>
  );
}
