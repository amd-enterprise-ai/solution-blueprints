// Copyright © Advanced Micro Devices, Inc., or its affiliates.
//
// SPDX-License-Identifier: MIT

interface Props {
  onClick: () => void;
  /** A reload is under way: the arrow turns and clicks are ignored. */
  busy: boolean;
  /** When the last reload finished well (ms since the epoch), or null before the first. */
  updatedAt: number | null;
  /** The last reload failed: the label says so instead of a time. */
  failed?: boolean;
  label: string;
  title?: string;
}

const clock = (at: number) => new Date(at).toLocaleTimeString([], { hourCycle: "h23" });

/**
 * The small circular arrow that reads a panel's data again, with the time of
 * the last good reload beside it. It stays focusable while busy.
 */
export function RefreshButton({ onClick, busy, updatedAt, failed = false, label, title = label }: Props) {
  const time = updatedAt === null ? null : clock(updatedAt);
  return (
    <span className="inline-flex items-center gap-1">
      <button
        type="button"
        onClick={busy ? undefined : onClick}
        aria-disabled={busy}
        aria-busy={busy}
        title={busy ? `${label}…` : title}
        aria-label={label}
        className={`text-faint p-0.5 ${busy ? "cursor-default" : "hover:text-body cursor-pointer"}`}
      >
        <svg width={12} height={12} viewBox="0 0 16 16" fill="none" stroke="currentColor" strokeWidth={1.6} aria-hidden="true" className={busy ? "animate-spin" : undefined}>
          <path d="M13.5 8a5.5 5.5 0 1 1-1.6-3.9M13.5 2.5v3h-3" strokeLinecap="round" strokeLinejoin="round" />
        </svg>
      </button>
      {!busy && failed ? (
        <span className="text-xs font-normal" style={{ color: "var(--color-accent)" }} aria-hidden="true">
          Reload failed
        </span>
      ) : (
        time && (
          <span className="text-faint text-xs font-normal tabular-nums" aria-hidden="true">
            Updated {time}
          </span>
        )
      )}
      <span role="status" className="sr-only">
        {busy ? "Reloading" : failed ? "Reload failed" : time ? `Updated ${time}` : ""}
      </span>
    </span>
  );
}
