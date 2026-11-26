// Copyright © Advanced Micro Devices, Inc., or its affiliates.
//
// SPDX-License-Identifier: MIT

export interface Seed {
  label: string;
  /** `image` opens the file picker instead of sending the label as a message. */
  kind: "query" | "image";
}

export const SEEDS: Seed[] = [
  { label: "Find an outfit for spring", kind: "query" },
  { label: "Show me dark casual jackets", kind: "query" },
  { label: "Shop from an image", kind: "image" },
];
