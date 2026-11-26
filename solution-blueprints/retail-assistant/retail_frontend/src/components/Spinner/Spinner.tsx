// Copyright © Advanced Micro Devices, Inc., or its affiliates.
//
// SPDX-License-Identifier: MIT

import styles from "./Spinner.module.css";

export function Spinner({ label = "Working" }: { label?: string }) {
  return <span className={styles.spinner} role='status' aria-label={label} />;
}
