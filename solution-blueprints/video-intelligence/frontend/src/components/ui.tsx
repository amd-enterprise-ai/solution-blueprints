// Copyright © Advanced Micro Devices, Inc., or its affiliates.
//
// SPDX-License-Identifier: MIT

import type { ReactNode } from "react";

const RING_CIRC = 2 * Math.PI * 7;

export function ProgressRing({ pct }: { pct: number }) {
  const p = Math.max(0, Math.min(100, pct));
  return (
    <>
      <svg className="pring" width="16" height="16" viewBox="0 0 18 18">
        <circle className="pr-bg" cx="9" cy="9" r="7" />
        <circle className="pr-fg" cx="9" cy="9" r="7" style={{ strokeDashoffset: RING_CIRC * (1 - p / 100) }} />
      </svg>
      <span className="pr-pct">{Math.round(p)}%</span>
    </>
  );
}

export const Spinner = () => <span className="spinner" />;

export function Modal({ open, onClose, children }: { open: boolean; onClose: () => void; children: ReactNode }) {
  if (!open) return null;
  return (
    <div className="modal" onClick={(e) => e.target === e.currentTarget && onClose()}>
      <div className="modal-box">{children}</div>
    </div>
  );
}

const icon = (paths: ReactNode) => (
  <svg viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="2" strokeLinecap="round" strokeLinejoin="round">
    {paths}
  </svg>
);

export const DownloadIcon = () => icon(<><path d="M12 3v12" /><path d="M7 10l5 5 5-5" /><path d="M5 21h14" /></>);
export const EditIcon = () => icon(<><path d="M12 20h9" /><path d="M16.5 3.5a2.12 2.12 0 0 1 3 3L7 19l-4 1 1-4Z" /></>);
export const DeleteIcon = () =>
  icon(
    <>
      <polyline points="3 6 5 6 21 6" />
      <path d="M19 6l-1 14a2 2 0 0 1-2 2H8a2 2 0 0 1-2-2L5 6" />
      <path d="M10 11v6" />
      <path d="M14 11v6" />
      <path d="M8 6V4a2 2 0 0 1 2-2h4a2 2 0 0 1 2 2v2" />
    </>,
  );
