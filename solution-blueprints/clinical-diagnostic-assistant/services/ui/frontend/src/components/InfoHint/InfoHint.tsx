// Copyright © Advanced Micro Devices, Inc., or its affiliates.
//
// SPDX-License-Identifier: MIT

import { useState, type ReactNode } from "react";
import styles from "./InfoHint.module.css";

interface InfoHintProps {
  /** Short native-tooltip text shown on hover, before the user has clicked. */
  title: string;
  /** The full explanation, shown in a popover once clicked. */
  children: ReactNode;
}

/**
 * A small "idea" icon that reveals a short explanatory popover on click (with a
 * native hover tooltip as an immediate, zero-click hint). Used to attach a
 * feature explanation to a UI element without permanently spending space on it --
 * click again, click the close button, or click elsewhere to dismiss.
 */
export function InfoHint({ title, children }: InfoHintProps) {
  const [isOpen, setIsOpen] = useState(false);

  return (
    <span className={styles.wrapper}>
      <button
        type="button"
        className={styles.iconBtn}
        title={title}
        aria-label={title}
        aria-expanded={isOpen}
        onClick={(e) => {
          // This icon typically sits inside a larger clickable header (e.g. a
          // column's collapse toggle) -- without this, clicking it would also
          // fire that ancestor's own onClick.
          e.stopPropagation();
          setIsOpen((v) => !v);
        }}
      >
        <svg width="14" height="14" viewBox="0 0 14 14" fill="none" xmlns="http://www.w3.org/2000/svg">
          <path
            d="M7 1.5C4.51 1.5 2.5 3.51 2.5 6c0 1.6.83 3 2.08 3.8.3.2.42.55.42.9v.55c0 .41.34.75.75.75h2.5c.41 0 .75-.34.75-.75v-.55c0-.35.12-.7.42-.9C10.67 9 11.5 7.6 11.5 6c0-2.49-2.01-4.5-4.5-4.5Z"
            stroke="currentColor"
            strokeWidth="1.2"
            strokeLinejoin="round"
          />
          <path d="M5.5 12.5h3" stroke="currentColor" strokeWidth="1.2" strokeLinecap="round" />
        </svg>
      </button>
      {isOpen && (
        <div className={styles.popover} onClick={(e) => e.stopPropagation()}>
          <div className={styles.popoverBody}>{children}</div>
          <button
            type="button"
            className={styles.closeBtn}
            aria-label="Close"
            onClick={(e) => {
              e.stopPropagation();
              setIsOpen(false);
            }}
          >
            ✕
          </button>
        </div>
      )}
    </span>
  );
}
