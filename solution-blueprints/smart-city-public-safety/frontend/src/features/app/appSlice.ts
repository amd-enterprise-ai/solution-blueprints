// Copyright © Advanced Micro Devices, Inc., or its affiliates.
//
// SPDX-License-Identifier: MIT

import { createSlice, PayloadAction } from "@reduxjs/toolkit";

export type Severity = "critical" | "safe";
export type AppMode = "plan" | "ops";
export type TimeRange = "day" | "week" | "month";

export const RANGE_LABELS: Record<TimeRange, string> = {
  day: "Today",
  week: "7 Days",
  month: "30 Days",
};

interface AppState {
  mode: AppMode;
  severityFilter: "all" | Severity;
  timeRange: TimeRange;
  selectedMainLocationId: string;
}

const initialState: AppState = {
  mode: "ops",
  severityFilter: "all",
  timeRange: "month",
  selectedMainLocationId: "austin_downtown",
};

const appSlice = createSlice({
  name: "app",
  initialState,
  reducers: {
    setMode(state, action: PayloadAction<AppMode>) {
      state.mode = action.payload;
    },
    setSeverityFilter(state, action: PayloadAction<"all" | Severity>) {
      state.severityFilter = action.payload;
    },
    setTimeRange(state, action: PayloadAction<TimeRange>) {
      state.timeRange = action.payload;
    },
    setSelectedMainLocationId(state, action: PayloadAction<string>) {
      state.selectedMainLocationId = action.payload;
    },
  },
});

export const {
  setMode,
  setSeverityFilter,
  setTimeRange,
  setSelectedMainLocationId,
} = appSlice.actions;

export default appSlice.reducer;
