// Copyright © Advanced Micro Devices, Inc., or its affiliates.
//
// SPDX-License-Identifier: MIT

import { createElement } from "react";
import type { ReactNode } from "react";

// The responder is told to lead each product with "**[SS-017] Title** — 44 USD"
// so select_cited_products can match cards to the reply. That format has to
// stay on the wire; it just shouldn't reach the customer's eye, since the card
// under it already shows the SKU, title and price.
const SKU_PREFIX = /\[SS-\d{3}\]\s*/g;
const BOLD = /\*\*(.+?)\*\*/g;

function inline(text: string, keyPrefix: string): ReactNode[] {
  const nodes: ReactNode[] = [];
  let cursor = 0;
  let index = 0;
  for (const match of text.matchAll(BOLD)) {
    const at = match.index ?? 0;
    if (at > cursor) nodes.push(text.slice(cursor, at));
    nodes.push(createElement("strong", { key: `${keyPrefix}-b${index}` }, match[1]));
    cursor = at + match[0].length;
    index += 1;
  }
  if (cursor < text.length) nodes.push(text.slice(cursor));
  return nodes;
}

/** Assistant text as paragraphs, with the citation markup rendered out. */
export function renderReply(text: string): ReactNode[] {
  const clean = text.replace(SKU_PREFIX, "");
  return clean
    .split(/\n{2,}/)
    .map((block) => block.trim())
    .filter(Boolean)
    .map((block, i) =>
      createElement(
        "p",
        { key: `p${i}` },
        ...block.split("\n").flatMap((line, j, lines) => {
          const parts = inline(line, `p${i}l${j}`);
          return j < lines.length - 1 ? [...parts, createElement("br", { key: `p${i}br${j}` })] : parts;
        }),
      ),
    );
}
