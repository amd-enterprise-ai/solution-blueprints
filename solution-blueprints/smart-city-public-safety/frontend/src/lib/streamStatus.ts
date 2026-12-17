// Copyright © Advanced Micro Devices, Inc., or its affiliates.
//
// SPDX-License-Identifier: MIT

// The API reports each stream as LIVE, STARTING, STALE or OFFLINE. Only a LIVE stream has
// video, a current count and a severity; for the others the dashboard says why not.

export const LIVE = "LIVE";
export const STARTING = "STARTING";

interface StatusNote {
  label: string;
  detail: string;
}

const NOTES: Record<string, StatusNote> = {
  [STARTING]: {
    label: "Starting",
    detail: "The video pipeline is loading its models. The first start compiles them, which takes several minutes.",
  },
  STALE: {
    label: "No recent data",
    detail: "The video pipeline has stopped reporting on this camera.",
  },
  OFFLINE: {
    label: "Offline",
    detail: "The video pipeline is not processing this camera.",
  },
};

export function statusNote(status: string): StatusNote {
  return NOTES[status] ?? { label: status, detail: "" };
}
