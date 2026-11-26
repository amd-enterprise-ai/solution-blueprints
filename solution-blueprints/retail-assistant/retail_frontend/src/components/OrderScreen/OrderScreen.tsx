// Copyright © Advanced Micro Devices, Inc., or its affiliates.
//
// SPDX-License-Identifier: MIT

import { money } from "@/helpers/format";
import { useSession } from "@/state/SessionContext";
import styles from "./OrderScreen.module.css";

export function OrderScreen() {
  const { state, dispatch, startOver } = useSession();
  const order = state.order;
  if (state.phase !== "order" || !order) return null;

  return (
    <div className={styles.screen}>
      <span className={styles.tick}>✓</span>
      <h2>Thank you.</h2>
      <p className={styles.number}>ORDER {order.number}</p>

      <div className={styles.summary}>
        {order.lines.map((line) => (
          <div key={line.sku} className={styles.row}>
            <span className={styles.quantity}>{line.quantity}×</span>
            <span className={styles.title}>{line.title}</span>
            <span className={styles.price}>{money(line.lineTotal, order.currency)}</span>
          </div>
        ))}
        <div className={styles.total}>
          <span>Total</span>
          <span className={styles.price}>{money(order.total, order.currency)}</span>
        </div>
      </div>

      <div className={styles.actions}>
        <button type='button' className={styles.primary} onClick={() => dispatch({ type: "order/back" })}>
          Back to shopping
        </button>
        <button type='button' className={styles.secondary} onClick={startOver}>
          Start over
        </button>
      </div>
    </div>
  );
}
