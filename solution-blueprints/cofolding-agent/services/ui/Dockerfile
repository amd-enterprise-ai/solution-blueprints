# Copyright © Advanced Micro Devices, Inc., or its affiliates.
#
# SPDX-License-Identifier: MIT

# ─────────────────────────────────────────────
# Cofolding Agent — web UI
# Stage 1 – build the React/Vite single-page app
# Stage 2 – serve it with nginx and proxy the agent gateway
# ─────────────────────────────────────────────

# ── build stage ──────────────────────────────
FROM node:22-alpine@sha256:4e5e4d771c83a7427bf92fa7706b43a3bb0e0374ff2583319a4af2e46e05e694 AS builder

WORKDIR /app

# Dependencies first, so a source-only change reuses the cached install.
COPY services/ui/frontend/package.json services/ui/frontend/package-lock.json ./
# --include=dev is explicit: the build needs TypeScript, Vite and Tailwind,
# and a builder with NODE_ENV=production would otherwise omit them.
RUN npm ci --prefer-offline --include=dev

COPY services/ui/frontend/ ./
RUN npm run build

# ── runtime stage ────────────────────────────
FROM nginx:1.27-alpine@sha256:65645c7bb6a0661892a8b03b89d0743208a18dd2f3f17a54ef4b76fb8e2f2a10

RUN rm /etc/nginx/conf.d/default.conf

# Templates in this directory are rendered with envsubst by the nginx
# entrypoint, which is how AGENT_UPSTREAM reaches the config at start-up.
COPY services/ui/nginx.conf.template /etc/nginx/templates/default.conf.template
COPY services/ui/security-headers.conf /etc/nginx/snippets/security-headers.conf

COPY --from=builder /app/dist /usr/share/nginx/html

# Where the agent gateway listens. The chart overrides this with the agent
# Service; the default matches dd-web's own default port.
ENV AGENT_UPSTREAM="localhost:8000"
# Access token that the proxy adds to every request to the gateway. Empty means
# the gateway runs without a token; nginx then sends no X-DD-Token header.
ENV AGENT_TOKEN=""

EXPOSE 8080

HEALTHCHECK --interval=15s --timeout=5s --start-period=5s --retries=3 \
    CMD wget -qO- http://localhost:8080/nginx-health || exit 1

CMD ["nginx", "-g", "daemon off;"]
