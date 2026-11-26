// Copyright © Advanced Micro Devices, Inc., or its affiliates.
//
// SPDX-License-Identifier: MIT

import { traceFor } from "@/helpers/trace";
import type { Route } from "@/types";
import styles from "./TraceLine.module.css";

interface TraceLineProps {
  active: boolean;
  route: Route | null;
}

export function TraceLine({ active, route }: TraceLineProps) {
  if (!active) return null;

  return (
    <div className={styles.trace}>
      <span className={styles.spinner} />
      <span className={styles.text}>{traceFor(route)}</span>
    </div>
  );
}
