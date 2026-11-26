// Copyright © Advanced Micro Devices, Inc., or its affiliates.
//
// SPDX-License-Identifier: MIT

import { defineConfig } from 'vite'
import react from '@vitejs/plugin-react'

// The FastAPI backend serves the built UI in production. During local development we
// proxy the API routes to a backend running on :7861 so the dev server (:5173) can talk
// to it without CORS juggling.
const BACKEND = process.env.VITE_PROXY_TARGET ?? 'http://localhost:7861'

export default defineConfig({
  plugins: [react()],
  server: {
    proxy: {
      '/api': { target: BACKEND, changeOrigin: true },
      '/healthz': { target: BACKEND, changeOrigin: true },
    },
  },
})
