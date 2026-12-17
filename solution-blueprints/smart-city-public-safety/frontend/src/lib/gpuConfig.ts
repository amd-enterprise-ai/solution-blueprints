// Copyright © Advanced Micro Devices, Inc., or its affiliates.
//
// SPDX-License-Identifier: MIT

// GPU identity shown in the metrics panel, by platform ("instinct" or "radeon"). The API
// reports the platform of the deployment; until it answers, and where it reports none, the
// build's VITE_GPU_PLATFORM applies (default "instinct"). Live telemetry (compute, memory,
// temp, power) always comes from the GPU metrics exporter, whatever this label says.

import gpuImgRadeon from "../assets/AMDRadeonAIPROR9700S.webp";

export interface GpuSpec {
  key: string;
  val: string;
}

export interface GpuIdentity {
  name: string;
  image: string | null;
  specs: GpuSpec[];
}

const GPUS: Record<string, GpuIdentity> = {
  instinct: {
    name: "AMD Instinct\u2122",
    image: null,
    specs: [
      // VRAM is replaced by the detected figure; no model-specific spec belongs here,
      // since one Instinct label covers cards with different memory and architecture.
      { key: "VRAM", val: "" },
      { key: "Platform", val: "ROCm" },
    ],
  },
  radeon: {
    name: "AMD Radeon\u2122 AI PRO R9700S",
    image: gpuImgRadeon,
    specs: [
      { key: "Ray Accel", val: "64" },
      { key: "AI Accel", val: "128" },
      { key: "CUs", val: "64" },
      { key: "VRAM", val: "32 GB" },
    ],
  },
};

const buildPlatform = (import.meta.env.VITE_GPU_PLATFORM as string) || "instinct";

export function gpuFor(platform?: string | null): GpuIdentity {
  return GPUS[platform ?? ""] ?? GPUS[buildPlatform] ?? GPUS.instinct;
}
