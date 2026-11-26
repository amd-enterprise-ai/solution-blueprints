// Copyright © Advanced Micro Devices, Inc., or its affiliates.
//
// SPDX-License-Identifier: MIT

import { useEffect, useState } from "react";
import type { SysHealthResponse, ServiceStatus } from "../types/api";

/**
 * Polls GET /sys/health on mount and every 30s. Used by the header service
 * pills.
 *
 * While a request is in flight on first load, services read as 'unknown'.
 * If the orchestrator is unreachable, all services read 'down', except Neo4j
 * when the graph was never confirmed (see healthAfterFailure).
 */

export type PollState = ServiceStatus | "unknown";

export interface SystemHealthState {
  overall: "ok" | "degraded" | "unknown";
  ner: PollState;
  embedding: PollState;
  llm: PollState;
  orchestrator: PollState;
  neo4j: PollState;
  /** Display title, once a poll has returned it. */
  title?: string;
}

const UNKNOWN: SystemHealthState = {
  overall: "unknown",
  ner: "unknown",
  embedding: "unknown",
  llm: "unknown",
  orchestrator: "unknown",
  neo4j: "unknown",
};

const POLL_MS = 30_000;

/**
 * State after a failed poll. A failure says nothing about whether the knowledge
 * graph is deployed, so Neo4j keeps a 'disabled' or 'unknown' status instead of
 * reading 'down', which the UI would take as the graph being enabled.
 */
export function healthAfterFailure(prev: SystemHealthState): SystemHealthState {
  return {
    overall: "degraded",
    ner: "down",
    embedding: "down",
    llm: "down",
    orchestrator: "down",
    neo4j: prev.neo4j === "disabled" || prev.neo4j === "unknown" ? prev.neo4j : "down",
    title: prev.title,
  };
}

export function useSystemHealth(): SystemHealthState {
  const [state, setState] = useState<SystemHealthState>(UNKNOWN);

  useEffect(() => {
    let cancelled = false;

    async function poll() {
      try {
        const resp = await fetch("/sys/health", {
          signal: AbortSignal.timeout(10_000),
        });
        if (!resp.ok) throw new Error(`HTTP ${resp.status}`);
        const data: SysHealthResponse = await resp.json();
        if (cancelled) return;
        const s = data.services;
        setState({
          overall: data.status,
          ner: s.ner?.status ?? "down",
          embedding: s.embedding?.status ?? "down",
          llm: s.llm?.status ?? "down",
          orchestrator: s.orchestrator?.status ?? "down",
          neo4j: s.neo4j?.status ?? "down",
          title: data.title,
        });
      } catch {
        if (cancelled) return;
        setState(healthAfterFailure);
      }
    }

    poll();
    const id = setInterval(poll, POLL_MS);
    return () => {
      cancelled = true;
      clearInterval(id);
    };
  }, []);

  return state;
}
