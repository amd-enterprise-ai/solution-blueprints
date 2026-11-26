// Copyright © Advanced Micro Devices, Inc., or its affiliates.
//
// SPDX-License-Identifier: MIT

import type { ReactNode } from "react";
import styles from "./CollapsibleColumn.module.css";

interface CollapsibleColumnProps {
  label: string;
  collapsed: boolean;
  onToggle: () => void;
  children: ReactNode;
}

export function CollapsibleColumn({ label, collapsed, onToggle, children }: CollapsibleColumnProps) {
  return (
    <div className={`${styles.column} ${collapsed ? styles.collapsed : ""}`}>
      <div
        className={styles.toggleStrip}
        role="button"
        tabIndex={0}
        aria-label={collapsed ? `Expand ${label}` : `Collapse ${label}`}
        aria-expanded={!collapsed}
        title={collapsed ? `Expand ${label}` : `Collapse ${label}`}
        onClick={onToggle}
        onKeyDown={(e) => {
          if (e.key === "Enter" || e.key === " ") {
            e.preventDefault();
            onToggle();
          }
        }}
      >
        <svg
          className={`${styles.chevron} ${collapsed ? styles.chevronCollapsed : ""}`}
          width="14"
          height="14"
          viewBox="0 0 14 14"
          fill="none"
          xmlns="http://www.w3.org/2000/svg"
        >
          <path
            d="M9 3.5L5 7L9 10.5"
            stroke="currentColor"
            strokeWidth="1.66667"
            strokeLinecap="round"
            strokeLinejoin="round"
          />
        </svg>
        {!collapsed && <span className={styles.label}>{label}</span>}
      </div>
      {!collapsed && <div className={styles.content}>{children}</div>}
    </div>
  );
}
