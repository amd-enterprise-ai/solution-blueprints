// Copyright © Advanced Micro Devices, Inc., or its affiliates.
//
// SPDX-License-Identifier: MIT

// hourCycle "h23" keeps midnight at 00:00; hour12: false renders it as 24:00 in some engines.
const CLOCK_OPTIONS: Intl.DateTimeFormatOptions = {
  hourCycle: "h23",
  hour: "2-digit",
  minute: "2-digit",
  second: "2-digit",
};

export function formatClockTime(value: string | number | Date): string {
  return new Date(value).toLocaleTimeString("en-US", CLOCK_OPTIONS);
}

// Clock time for a moment today, with the date in front for any other day.
export function formatAlertTime(value: string | number | Date): string {
  const at = new Date(value);
  const clock = formatClockTime(at);
  if (at.toDateString() === new Date().toDateString()) return clock;
  return `${at.toLocaleDateString("en-US", { month: "short", day: "numeric" })} ${clock}`;
}
