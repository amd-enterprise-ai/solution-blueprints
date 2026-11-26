// Copyright © Advanced Micro Devices, Inc., or its affiliates.
//
// SPDX-License-Identifier: MIT

const SYMBOLS: Record<string, string> = { USD: "$", EUR: "€", GBP: "£" };

/** Catalog prices are whole dollars; only show cents when there are any. */
export function money(amount?: number | null, currency?: string | null): string {
  if (amount == null || Number.isNaN(amount)) return "";
  const symbol = SYMBOLS[currency ?? "USD"];
  const value = Number.isInteger(amount) ? amount.toFixed(0) : amount.toFixed(2);
  return symbol ? `${symbol}${value}` : `${value} ${currency ?? ""}`.trim();
}

export function plural(n: number, one: string, many: string): string {
  return `${n} ${n === 1 ? one : many}`;
}
