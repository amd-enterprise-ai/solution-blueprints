// Copyright © Advanced Micro Devices, Inc., or its affiliates.
//
// SPDX-License-Identifier: MIT

import { FadeImage } from "@/components/FadeImage/FadeImage";
import { money, plural } from "@/helpers/format";
import { useSession } from "@/state/SessionContext";
import styles from "./Cart.module.css";

export function Cart() {
  const { state, dispatch, productFor, changeQuantity, requestRemove, resolveRemove, openPdp, checkout, isPending } =
    useSession();
  const { cart, cartOpen, confirmRemoveSku } = state;

  const items = cart?.items ?? [];
  const count = cart?.item_count ?? 0;

  return (
    <aside className={`${styles.cart} ${cartOpen ? styles.on : ""}`} aria-label='Your cart'>
      <header className={styles.header}>
        <h3>Your cart</h3>
        {count > 0 && <span className={styles.count}>{plural(count, "item", "items")}</span>}
        <button
          type='button'
          className={styles.hide}
          onClick={() => dispatch({ type: "cart/close" })}
          aria-label='Hide cart'
          title='Hide cart'
        >
          <svg
            width='16'
            height='16'
            viewBox='0 0 24 24'
            fill='none'
            stroke='currentColor'
            strokeWidth='1.7'
            strokeLinecap='round'
            strokeLinejoin='round'
          >
            <path d='M9 6l6 6-6 6' />
          </svg>
        </button>
      </header>

      <div className={styles.body}>
        {items.length === 0 ? (
          <div className={styles.empty}>
            <p>Nothing here yet.</p>
            <p className={styles.emptyHint}>Try: “add the linen shirt”</p>
          </div>
        ) : (
          items.map((item) => {
            const product = productFor(item.sku);
            const attrs = product?.attributes;
            const busy = isPending(item.sku);
            return (
              <div key={item.sku} className={styles.line}>
                <button
                  type='button'
                  className={styles.thumb}
                  onClick={() => product && openPdp(product)}
                  aria-label={`Open ${item.title ?? item.sku}`}
                >
                  <FadeImage src={product?.imageUrl ?? item.image_url ?? ""} alt='' loading='lazy' />
                </button>

                <div className={styles.detail}>
                  <button type='button' className={styles.title} onClick={() => product && openPdp(product)}>
                    {item.title ?? item.sku}
                  </button>

                  {attrs?.color && attrs?.material && (
                    <p className={styles.attrs}>
                      {attrs.color} · {attrs.material}
                    </p>
                  )}

                  {confirmRemoveSku === item.sku ? (
                    <div className={styles.confirm}>
                      <span>Remove this item?</span>
                      <div className={styles.confirmActions}>
                        <button
                          type='button'
                          className={styles.confirmYes}
                          onClick={() => void resolveRemove(item.sku, true)}
                          disabled={busy}
                        >
                          Yes
                        </button>
                        <button
                          type='button'
                          className={styles.confirmNo}
                          onClick={() => void resolveRemove(item.sku, false)}
                          disabled={busy}
                        >
                          No
                        </button>
                      </div>
                    </div>
                  ) : (
                    <div className={styles.quantity}>
                      <button
                        type='button'
                        onClick={() => void changeQuantity(item.sku, item.quantity - 1)}
                        disabled={busy}
                        aria-label='Decrease quantity'
                      >
                        −
                      </button>
                      <span>{item.quantity}</span>
                      <button
                        type='button'
                        onClick={() => void changeQuantity(item.sku, item.quantity + 1)}
                        disabled={busy}
                        aria-label='Increase quantity'
                      >
                        +
                      </button>
                      <button
                        type='button'
                        className={styles.remove}
                        onClick={() => requestRemove(item.sku)}
                        disabled={busy}
                      >
                        Remove
                      </button>
                    </div>
                  )}
                </div>

                <p className={styles.linePrice}>{money(item.line_total, item.currency ?? cart?.currency)}</p>
              </div>
            );
          })
        )}
      </div>

      <footer className={styles.footer}>
        <div className={styles.total}>
          <span className={styles.totalLabel}>Total</span>
          <span className={styles.totalValue}>{money(cart?.subtotal ?? 0, cart?.currency) || "$0"}</span>
        </div>
        <button type='button' className={styles.checkout} onClick={checkout} disabled={!count}>
          Check out
        </button>
        <p className={styles.say}>or ask the assistant to check out</p>
      </footer>
    </aside>
  );
}
