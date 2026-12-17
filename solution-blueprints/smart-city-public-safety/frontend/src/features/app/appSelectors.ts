// Copyright © Advanced Micro Devices, Inc., or its affiliates.
//
// SPDX-License-Identifier: MIT

import type { RootState } from "../../store";

export const selectMode = (state: RootState) => state.app.mode;
export const selectSeverityFilter = (state: RootState) =>
  state.app.severityFilter;
export const selectTimeRange = (state: RootState) => state.app.timeRange;
export const selectMainLocationId = (state: RootState) =>
  state.app.selectedMainLocationId;
