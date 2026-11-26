// Copyright © Advanced Micro Devices, Inc., or its affiliates.
//
// SPDX-License-Identifier: MIT

import react from '@vitejs/plugin-react'
import { defineConfig } from 'vite'

// https://vite.dev/config/
export default defineConfig({
  plugins: [react()],
  server: {
    proxy: {
      '/translate': 'http://127.0.0.1:5000',
      '/transcribe': 'http://127.0.0.1:5000',
      '/asr-status': 'http://127.0.0.1:5000',
      '/health': 'http://127.0.0.1:5000',
      '/readiness': 'http://127.0.0.1:5000',
    },
  },
})
