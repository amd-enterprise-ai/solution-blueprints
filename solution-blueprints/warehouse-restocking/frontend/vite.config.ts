// Copyright © Advanced Micro Devices, Inc., or its affiliates.
//
// SPDX-License-Identifier: MIT

import { defineConfig } from "vite";
import react from "@vitejs/plugin-react";

// `npm run dev` serves the UI with hot reload and forwards the API to a running simulation (restock-sim).
const sim = process.env.RESTOCK_SIM_URL || "http://localhost:8080";

export default defineConfig({
  plugins: [react()],
  server: {
    proxy: {
      "/api": sim,
      "/events": sim,
      "/stream.mjpg": sim,
      "/health": sim,
    },
  },
});
