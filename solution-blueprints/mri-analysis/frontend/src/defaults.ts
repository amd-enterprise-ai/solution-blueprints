// Copyright © Advanced Micro Devices, Inc., or its affiliates.
//
// SPDX-License-Identifier: MIT

export const TITLE = "MRI Analysis";

export const SUBTITLE =
  "Upload an MRI scan to generate visualizations, quantitative measurements, and an LLM-assisted draft report.";

export const IMAGE_TYPES = ["MRI Abdomen", "MRI Brain", "MRI Knee", "MRI Spine", "Other"];

export const DEFAULT_IMAGE_TYPE = "MRI Abdomen";

export const ACCEPTED_FILE_TYPES = ".dcm,.nii,.nii.gz,.png,.jpg,.jpeg";

export const DEFAULT_CHAT_QUESTION =
  "Can you summarize the key findings and suggest reasonable next steps?";

/** How often to ask the backend for the running analysis's current step. */
export const JOB_POLL_INTERVAL_MS = 1000;

/** How often to re-check the LLM while it is down or unreachable. */
export const HEALTH_POLL_INTERVAL_MS = 15000;

/** How often to re-check once it has answered "ok" — it rarely changes after that. */
export const HEALTH_POLL_HEALTHY_MS = 120000;
