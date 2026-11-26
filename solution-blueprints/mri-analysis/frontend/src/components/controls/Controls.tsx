// Copyright © Advanced Micro Devices, Inc., or its affiliates.
//
// SPDX-License-Identifier: MIT

import type { ReactNode, SelectHTMLAttributes, TextareaHTMLAttributes } from "react";

import styles from "./Controls.module.css";

interface FieldProps {
  label: string;
  /** Shown under the control; use it for the "optional, only affects X" notes. */
  hint?: string;
  children: ReactNode;
}

export function Field({ label, hint, children }: FieldProps) {
  return (
    <label className={styles.field}>
      <span className={styles.label}>{label}</span>
      {children}
      {hint ? <span className={styles.hint}>{hint}</span> : null}
    </label>
  );
}

export function TextArea(props: TextareaHTMLAttributes<HTMLTextAreaElement>) {
  return <textarea className={styles.input} rows={3} {...props} />;
}

interface SelectProps extends SelectHTMLAttributes<HTMLSelectElement> {
  options: string[];
}

export function Select({ options, ...rest }: SelectProps) {
  return (
    <select className={styles.input} {...rest}>
      {options.map((option) => (
        <option key={option} value={option}>
          {option}
        </option>
      ))}
    </select>
  );
}

interface InfoTipProps {
  label: string;
  children: ReactNode;
}

/** Inline hover tooltip, carried over from the Gradio UI's "Large files" hint. */
export function InfoTip({ label, children }: InfoTipProps) {
  return (
    <span className={styles.tooltip} tabIndex={0}>
      <span className={styles.tooltipIcon} aria-hidden="true">
        i
      </span>
      <span className={styles.tooltipLabel}>{label}</span>
      <span className={styles.tooltipText} role="tooltip">
        {children}
      </span>
    </span>
  );
}
