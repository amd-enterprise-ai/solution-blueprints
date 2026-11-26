// Copyright © Advanced Micro Devices, Inc., or its affiliates.
//
// SPDX-License-Identifier: MIT

import type { Cart, ChatStreamRequest, ProductHit, Route } from "@/types";

export interface ChatStreamHandlers {
  /** Fires before any token -- the classifier's actual decision. */
  onRoute?: (route: Route) => void;
  onDelta?: (delta: string) => void;
  onProducts?: (products: ProductHit[]) => void;
  onCart?: (cart: Cart) => void;
  /** Assistant confirmed checkout. */
  onCheckout?: () => void;
  /** Output guard rolled the reply back: replace the bubble contents. */
  onSafetyOverride?: (response: string) => void;
  /** A citation/completeness guard silently fixed the reply: replace the
   * bubble contents the same way as onSafetyOverride. Kept as a distinct
   * event (not merged into onSafetyOverride) because it's a quality
   * correction, not a safety rollback -- a caller that ever wants to flag
   * safety rollbacks distinctly again must not do the same for this one. */
  onReplyCorrected?: (response: string) => void;
  onDone?: (response: string) => void;
  onError?: (error: Error) => void;
}

interface ParsedEvent {
  event: string;
  data: string;
}

/**
 * assistant-server sends named frames (route / products / cart /
 * safety_override / reply_corrected / done) plus unnamed `data:` frames
 * carrying {delta}. Parse the event name properly rather than sniffing the
 * payload shape.
 */
function parseFrame(raw: string): ParsedEvent | null {
  let event = "message";
  const dataLines: string[] = [];
  for (const line of raw.split("\n")) {
    if (line.startsWith("event:")) event = line.slice(6).trim();
    else if (line.startsWith("data:")) dataLines.push(line.slice(5).trim());
  }
  if (!dataLines.length) return null;
  return { event, data: dataLines.join("\n") };
}

function dispatch(frame: ParsedEvent, handlers: ChatStreamHandlers): void {
  let payload: Record<string, unknown>;
  try {
    payload = JSON.parse(frame.data);
  } catch {
    return; // a malformed frame shouldn't kill the turn
  }
  switch (frame.event) {
    case "route":
      handlers.onRoute?.(payload.route as Route);
      break;
    case "products":
      handlers.onProducts?.((payload.products ?? []) as ProductHit[]);
      break;
    case "cart":
      handlers.onCart?.(payload.cart as Cart);
      break;
    case "checkout":
      handlers.onCheckout?.();
      break;
    case "safety_override":
      handlers.onSafetyOverride?.((payload.response ?? "") as string);
      break;
    case "reply_corrected":
      handlers.onReplyCorrected?.((payload.response ?? "") as string);
      break;
    case "done":
      handlers.onDone?.((payload.response ?? "") as string);
      break;
    default:
      if (typeof payload.delta === "string") handlers.onDelta?.(payload.delta);
  }
}

/**
 * One chat turn. Resolves when the stream closes. `signal` aborts it -- used
 * by Start over so a reply in flight can't land in a cleared feed.
 */
export async function streamChat(
  request: ChatStreamRequest,
  handlers: ChatStreamHandlers,
  signal?: AbortSignal,
): Promise<void> {
  let response: Response;
  try {
    response = await fetch("/api/chat/stream", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify(request),
      signal,
    });
  } catch (error) {
    if ((error as Error).name === "AbortError") return;
    handlers.onError?.(error as Error);
    return;
  }

  if (!response.ok || !response.body) {
    const detail = await response.text().catch(() => "");
    handlers.onError?.(new Error(`chat ${response.status}: ${detail}`));
    return;
  }

  const reader = response.body.getReader();
  const decoder = new TextDecoder();
  let buffer = "";

  try {
    for (;;) {
      const { done, value } = await reader.read();
      if (done) break;
      buffer += decoder.decode(value, { stream: true });
      let split = buffer.indexOf("\n\n");
      while (split !== -1) {
        const frame = parseFrame(buffer.slice(0, split));
        buffer = buffer.slice(split + 2);
        if (frame) dispatch(frame, handlers);
        split = buffer.indexOf("\n\n");
      }
    }
  } catch (error) {
    if ((error as Error).name !== "AbortError") handlers.onError?.(error as Error);
  }
}
