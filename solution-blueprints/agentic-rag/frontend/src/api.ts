// Copyright © Advanced Micro Devices, Inc., or its affiliates.
//
// SPDX-License-Identifier: MIT

export type Citation = {
  id?: string;
  citation_id?: string;
  document?: string;
  source?: string;
  page?: string | number;
  page_start?: string | number;
  page_end?: string | number;
  chunk?: string | number;
  score?: number;
  distance?: number;
  text?: string;
  metadata?: Record<string, unknown>;
};

export type ChatResponse = {
  answer?: string;
  result?: string;
  citations?: Citation[];
  retrieval_stats?: { searches?: number; chunks?: number; [key: string]: unknown };
};

export type AgentEvent = {
  type: "trace" | "final" | "error";
  data: Record<string, unknown>;
};

export type CollectionDocument = {
  name: string;
  chunks?: number;
};

const json = async (url: string, init?: RequestInit) => {
  const headers = new Headers(init?.headers || {});
  if (init?.body && !headers.has("Content-Type")) {
    headers.set("Content-Type", "application/json");
  }
  const response = await fetch(url, { ...init, headers });
  if (!response.ok) throw new Error((await response.text()) || `Request failed (${response.status})`);
  return response.json();
};

async function readNdjson(
  response: Response,
  onEvent: (event: AgentEvent) => void,
): Promise<AgentEvent | null> {
  if (!response.ok) throw new Error((await response.text()) || `Request failed (${response.status})`);
  if (!response.body) throw new Error("Streaming response body was empty");

  const reader = response.body.getReader();
  const decoder = new TextDecoder();
  let buffer = "";
  let last: AgentEvent | null = null;

  while (true) {
    const { done, value } = await reader.read();
    if (done) break;
    buffer += decoder.decode(value, { stream: true });
    const lines = buffer.split("\n");
    buffer = lines.pop() || "";
    for (const line of lines) {
      const trimmed = line.trim();
      if (!trimmed) continue;
      const event = JSON.parse(trimmed) as AgentEvent;
      last = event;
      onEvent(event);
    }
  }

  const trailing = buffer.trim();
  if (trailing) {
    const event = JSON.parse(trailing) as AgentEvent;
    last = event;
    onEvent(event);
  }
  return last;
}

export async function askAgentStream(
  question: string,
  settings: object,
  onEvent: (event: AgentEvent) => void,
): Promise<ChatResponse> {
  const response = await fetch("/process/stream", {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify({ question, ...settings }),
  });

  let finalPayload: ChatResponse | null = null;
  await readNdjson(response, (event) => {
    onEvent(event);
    if (event.type === "final") {
      finalPayload = {
        answer: String(event.data.answer || ""),
        result: String(event.data.answer || ""),
        citations: (event.data.citations as Citation[]) || [],
        retrieval_stats: (event.data.retrieval_stats as ChatResponse["retrieval_stats"]) || {},
      };
    }
    if (event.type === "error") {
      throw new Error(String(event.data.message || "Agent request failed"));
    }
  });

  if (!finalPayload) throw new Error("Agent did not return a final answer");
  return finalPayload;
}

export async function uploadDocuments(
  files: File[],
  collection: string,
  chunkSize: number,
  chunkOverlap: number,
  onEvent: (event: AgentEvent) => void,
): Promise<void> {
  const form = new FormData();
  files.forEach((file) => form.append("files", file));
  form.append("collection", collection);
  form.append("chunk_size", String(chunkSize));
  form.append("chunk_overlap", String(chunkOverlap));
  const response = await fetch("/api/kb/upload", { method: "POST", body: form });
  await readNdjson(response, (event) => {
    onEvent(event);
    if (event.type === "error") {
      throw new Error(String(event.data.message || "Upload failed"));
    }
  });
}

export async function clearKnowledgeBase(collection?: string): Promise<{ message: string }> {
  return json("/api/kb/clear", {
    method: "POST",
    body: JSON.stringify(collection ? { collection } : {}),
  });
}

export async function listCollections(): Promise<string[]> {
  const result = await json("/api/kb/collections");
  return result.collections || [];
}

export async function listCollectionDocuments(name: string): Promise<CollectionDocument[]> {
  const result = await json(`/api/kb/collections/${encodeURIComponent(name)}/documents`);
  return result.documents || [];
}

export async function createCollection(name: string, chunkSize = 300, chunkOverlap = 60): Promise<{ name: string }> {
  return json("/api/kb/collections", {
    method: "POST",
    body: JSON.stringify({ name, chunk_size: chunkSize, chunk_overlap: chunkOverlap }),
  });
}

export async function deleteCollection(name: string): Promise<{ message: string }> {
  return json(`/api/kb/collections/${encodeURIComponent(name)}`, { method: "DELETE" });
}
