// Copyright © Advanced Micro Devices, Inc., or its affiliates.
//
// SPDX-License-Identifier: MIT

import styles from "./CuiBadge.module.css";

interface CuiBadgeProps {
  cui: string;
  cuiUrl?: string | null;
  /** Chip/container styling (background, border, padding, font) supplied by the
   * caller's own CSS module -- this component owns only the interactive-link
   * treatment (color, icon, hover), not the badge's box appearance, so each
   * usage site keeps its own chip look. */
  className?: string;
}

/**
 * A CUI code, clickable through to the SNOMED CT ontology browser whenever a
 * cui_url is available. Deliberately signals "clickable" at rest (not just on
 * hover) via an external-link icon and link color -- a bare hover underline on
 * a small monospace code chip isn't discoverable enough on its own.
 */
export function CuiBadge({ cui, cuiUrl, className }: CuiBadgeProps) {
  const classes = className ? `${styles.badge} ${className}` : styles.badge;

  if (!cuiUrl) {
    return <span className={classes}>{cui}</span>;
  }

  return (
    <a
      href={cuiUrl}
      target="_blank"
      rel="noopener noreferrer"
      className={`${classes} ${styles.link}`}
      title={`Open ${cui} in the SNOMED CT ontology browser`}
    >
      {cui}
      <svg
        className={styles.icon}
        width="9"
        height="9"
        viewBox="0 0 10 10"
        fill="none"
        xmlns="http://www.w3.org/2000/svg"
      >
        <path
          d="M3 7L7 3M7 3H4M7 3V6"
          stroke="currentColor"
          strokeWidth="1.3"
          strokeLinecap="round"
          strokeLinejoin="round"
        />
      </svg>
    </a>
  );
}
