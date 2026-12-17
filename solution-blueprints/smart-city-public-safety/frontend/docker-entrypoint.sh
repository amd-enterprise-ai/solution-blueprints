#!/bin/sh
# Copyright © Advanced Micro Devices, Inc., or its affiliates.
#
# SPDX-License-Identifier: MIT

# Render the nginx config from its template, substituting only the variables listed in the
# envsubst call (nginx's own $variables are preserved). Host defaults are the Docker Compose
# service names; Kubernetes overrides them with release-prefixed Service names.
set -e

: "${API_HOST:=api}"
: "${MEDIAMTX_HOST:=mediamtx}"
: "${PROMETHEUS_HOST:=prometheus}"
# Must be the port MediaMTX listens on for ICE over TCP, since that is the port it advertises.
: "${WEBRTC_ICE_TCP_PORT:=8189}"
# No default: it must match MediaMTX's MTX_HLSCDNSECRET.
if [ -z "${HLS_CDN_SECRET:-}" ]; then
    echo "HLS_CDN_SECRET is not set; it must match MediaMTX's MTX_HLSCDNSECRET." >&2
    exit 1
fi

# HTTPS uses tls.crt and tls.key from /etc/nginx/tls when both are mounted there. Otherwise this
# container makes its own self-signed certificate, which browsers warn about until it is trusted.
GATEWAY_TLS_DIR=/etc/nginx/tls
if [ ! -s "$GATEWAY_TLS_DIR/tls.crt" ] || [ ! -s "$GATEWAY_TLS_DIR/tls.key" ]; then
    GATEWAY_TLS_DIR=$(mktemp -d)
    openssl genpkey -algorithm EC -pkeyopt ec_paramgen_curve:P-256 -out "$GATEWAY_TLS_DIR/tls.key"
    openssl req -x509 -key "$GATEWAY_TLS_DIR/tls.key" -days 365 -subj "/CN=localhost" \
        -addext "subjectAltName=DNS:localhost,IP:127.0.0.1" -out "$GATEWAY_TLS_DIR/tls.crt"
    echo "No certificate mounted at /etc/nginx/tls; serving HTTPS with a self-signed one." >&2
fi
export API_HOST MEDIAMTX_HOST PROMETHEUS_HOST HLS_CDN_SECRET WEBRTC_ICE_TCP_PORT GATEWAY_TLS_DIR

envsubst '${API_HOST} ${MEDIAMTX_HOST} ${PROMETHEUS_HOST} ${HLS_CDN_SECRET} ${WEBRTC_ICE_TCP_PORT} ${GATEWAY_TLS_DIR}' \
    < /etc/nginx/nginx.conf.template > /etc/nginx/nginx.conf

exec nginx -g 'daemon off;'
