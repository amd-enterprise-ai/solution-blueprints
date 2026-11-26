# Copyright © Advanced Micro Devices, Inc., or its affiliates.
#
# SPDX-License-Identifier: MIT

# ─────────────────────────────────────────────
# UI Service
# Stage 1 – build the React/Vite frontend
# Stage 2 – serve with nginx + reverse proxy
# ─────────────────────────────────────────────

# ── build stage ──────────────────────────────
# Bases pinned by digest (multi-arch indexes, so amd64/arm64 both still resolve).
# Re-resolve on a version bump: docker buildx imagetools inspect node:22-alpine
FROM node:22-alpine@sha256:c610fcdfb1d5b4740dd70c284ed3cb16bb857e0f7166196e36a5501df7a3aa32 AS builder

WORKDIR /app

COPY frontend/package.json frontend/package-lock.json ./
RUN npm ci --prefer-offline

COPY frontend/ ./
RUN npm run build

# ── runtime stage ────────────────────────────
FROM nginx:1.27-alpine@sha256:65645c7bb6a0661892a8b03b89d0743208a18dd2f3f17a54ef4b76fb8e2f2a10

# Remove default nginx config
RUN rm /etc/nginx/conf.d/default.conf

# Inject our config
COPY nginx.conf /etc/nginx/conf.d/ui.conf

# Copy compiled assets from builder
COPY --from=builder /app/dist /usr/share/nginx/html

# Non-root: nginx master still needs 0 to bind :80,
# but worker processes drop to 'nginx' user automatically.
EXPOSE 8080

HEALTHCHECK --interval=15s --timeout=5s --start-period=5s --retries=3 \
    CMD wget -qO- http://localhost:8080/nginx-health || exit 1

CMD ["nginx", "-g", "daemon off;"]
