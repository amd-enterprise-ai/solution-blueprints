# Copyright © Advanced Micro Devices, Inc., or its affiliates.
#
# SPDX-License-Identifier: MIT

# Stage 1: build the frontend with Node 22 Alpine
# node:22-alpine (Node 22.22.3, Alpine 3.24.0), pinned by digest because the tag moves.
FROM node@sha256:9385cd9f3001dfc3431e8ead12c43e9e1f87cc1b9b5c6cfd0f73865d405b27c4 AS build

WORKDIR /app

ENV CI=true

# The pnpm version that wrote pnpm-lock.yaml.
RUN npm install -g pnpm@10.30.2

# The dependencies are installed from the lockfile alone, in a layer that is rebuilt only
# when the package files change.
COPY package.json pnpm-lock.yaml pnpm-workspace.yaml* .npmrc* ./
RUN pnpm install --frozen-lockfile

# Build-time UI configuration baked into the static bundle.
# VITE_GPU_PLATFORM selects GPU branding ("instinct" or "radeon").
# VITE_VIDEO_TRANSPORT selects the live video transport ("hls" or "webrtc").
# VITE_MAP_TILE_URL and VITE_MAP_TILE_ATTRIBUTION replace the dashboard's base map, the USGS
# topographic map of the United States, with another tile source, given as a Leaflet URL
# template such as https://tiles.example.com/{z}/{x}/{y}.png, and its credit line.
ARG VITE_GPU_PLATFORM=instinct
ARG VITE_VIDEO_TRANSPORT=hls
ARG VITE_MAP_TILE_URL=
ARG VITE_MAP_TILE_ATTRIBUTION=
ENV VITE_GPU_PLATFORM=${VITE_GPU_PLATFORM}
ENV VITE_VIDEO_TRANSPORT=${VITE_VIDEO_TRANSPORT}
ENV VITE_MAP_TILE_URL=${VITE_MAP_TILE_URL}
ENV VITE_MAP_TILE_ATTRIBUTION=${VITE_MAP_TILE_ATTRIBUTION}

# .dockerignore keeps a node_modules or dist directory on the host out of this copy.
COPY . ./
RUN pnpm run build

# Stage 2: serve the bundle and proxy the backends with nginx
# nginx:1.30.1-alpine, pinned by digest.
FROM nginx@sha256:c819f83c54b0361f5557601bf5eb4943d09360e7a7fdf426afc466570f45874d AS runtime

LABEL description="Smart City Public Safety - Gateway"

COPY --from=build /app/dist /usr/share/nginx/html

# nginx config is an envsubst template rendered at startup by the entrypoint, so upstream host
# names work in both Docker Compose and Kubernetes. The entrypoint defaults them to the Compose
# service names.
COPY nginx.conf.template /etc/nginx/nginx.conf.template
COPY docker-entrypoint.sh /docker-entrypoint-sc.sh

# The entrypoint uses openssl to make a self-signed HTTPS certificate when none is mounted.
RUN apk add --no-cache openssl

# nginx runs as the image's nginx user. The entrypoint writes nginx.conf as that user, so
# the file and nginx's working paths belong to it.
RUN chmod +x /docker-entrypoint-sc.sh && \
    touch /etc/nginx/nginx.conf && \
    chown -R nginx:nginx /usr/share/nginx/html && \
    chown -R nginx:nginx /var/cache/nginx && \
    chown -R nginx:nginx /var/log/nginx && \
    chown nginx:nginx /etc/nginx/nginx.conf && \
    touch /var/run/nginx.pid && \
    chown -R nginx:nginx /var/run/nginx.pid

EXPOSE 80 443
# WebRTC ICE over TCP on WEBRTC_ICE_TCP_PORT (8189 unless set), stream-proxied to MediaMTX
EXPOSE 8189

HEALTHCHECK --interval=30s --timeout=5s --start-period=5s --retries=3 \
    CMD wget -qO- http://127.0.0.1/health || exit 1

USER nginx

ENTRYPOINT ["/docker-entrypoint-sc.sh"]
