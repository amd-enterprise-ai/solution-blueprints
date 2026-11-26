// Copyright © Advanced Micro Devices, Inc., or its affiliates.
//
// SPDX-License-Identifier: MIT

import styles from "./ScanProgress.module.css";

interface ScanProgressProps {
  /** The backend's current step, e.g. "Segmenting tissue...". */
  step: string;
}

/** Shown while an analysis runs. No percentage: the backend reports named stages. */
export function ScanProgress({ step }: ScanProgressProps) {
  return (
    <section className={styles.wrap} role="status" aria-live="polite" aria-busy="true">
      <div className={styles.frame} aria-hidden="true">
        <div className={styles.grid} />
        <div className={styles.beam} />
        <span className={`${styles.corner} ${styles.tl}`} />
        <span className={`${styles.corner} ${styles.tr}`} />
        <span className={`${styles.corner} ${styles.bl}`} />
        <span className={`${styles.corner} ${styles.br}`} />
      </div>
      <div className={styles.status}>
        <span className={styles.pulse} aria-hidden="true" />
        <span className={styles.step}>{step}</span>
      </div>
    </section>
  );
}
