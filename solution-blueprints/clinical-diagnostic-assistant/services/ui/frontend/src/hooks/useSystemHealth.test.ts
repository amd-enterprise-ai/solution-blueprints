// Copyright © Advanced Micro Devices, Inc., or its affiliates.
//
// SPDX-License-Identifier: MIT

import { describe, expect, it } from "vitest";
import { healthAfterFailure, type SystemHealthState } from "./useSystemHealth";

const healthy = (neo4j: SystemHealthState["neo4j"]): SystemHealthState => ({
  overall: "ok",
  ner: "ok",
  embedding: "ok",
  llm: "ok",
  orchestrator: "ok",
  neo4j,
});

describe("healthAfterFailure", () => {
  it("keeps Neo4j disabled so the Graph column stays hidden in the standard profile", () => {
    expect(healthAfterFailure(healthy("disabled")).neo4j).toBe("disabled");
  });

  it("keeps Neo4j unknown when no poll has succeeded yet", () => {
    expect(healthAfterFailure(healthy("unknown")).neo4j).toBe("unknown");
  });

  it("marks a confirmed Neo4j down", () => {
    expect(healthAfterFailure(healthy("ok")).neo4j).toBe("down");
  });

  it("keeps the title from the last successful poll", () => {
    expect(healthAfterFailure({ ...healthy("ok"), title: "From Chart" }).title).toBe("From Chart");
  });

  it("marks every other service down", () => {
    const next = healthAfterFailure(healthy("disabled"));
    expect([next.overall, next.ner, next.embedding, next.llm, next.orchestrator]).toEqual([
      "degraded",
      "down",
      "down",
      "down",
      "down",
    ]);
  });
});
