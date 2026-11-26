// Copyright © Advanced Micro Devices, Inc., or its affiliates.
//
// SPDX-License-Identifier: MIT

export function toggleClusterInSet(current: Set<string>, parentCui: string): Set<string> {
  const next = new Set(current);
  if (next.has(parentCui)) {
    next.delete(parentCui);
  } else {
    next.add(parentCui);
  }
  return next;
}
