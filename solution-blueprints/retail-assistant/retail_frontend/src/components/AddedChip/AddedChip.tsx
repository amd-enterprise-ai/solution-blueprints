// Copyright © Advanced Micro Devices, Inc., or its affiliates.
//
// SPDX-License-Identifier: MIT

import { money, plural } from "@/helpers/format";
import { useSession } from "@/state/SessionContext";
import styles from "./AddedChip.module.css";

interface AddedChipProps {
  id: number;
  sku: string;
  undone: boolean;
}

export function AddedChip({ id, sku, undone }: AddedChipProps) {
  const { state, productFor, undoAdd } = useSession();
  const product = productFor(sku);
  if (!product) return null;

  const count = state.cart?.item_count ?? 0;

  return (
    <div className={`${styles.chip} ${undone ? styles.undone : ""}`}>
      {undone ? (
        <p className={styles.reverted}>
          Removed <b>{product.title}</b> again.
        </p>
      ) : (
        <>
          <p>
            Added <b>{product.title}</b> — {money(product.price, product.currency)}
          </p>
          <button type='button' className={styles.undo} onClick={() => void undoAdd(id, sku)}>
            Undo
          </button>
          <p className={styles.total}>
            That’s {plural(count, "piece", "pieces")} in your cart, {money(state.cart?.subtotal, state.cart?.currency)}{" "}
            in total.
          </p>
        </>
      )}
    </div>
  );
}
