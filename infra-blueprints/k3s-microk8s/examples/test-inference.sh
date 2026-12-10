#!/bin/bash
# Copyright © Advanced Micro Devices, Inc., or its affiliates.
#
# SPDX-License-Identifier: MIT

# Test the inference endpoint of a deployed model (AIM Engine or KServe direct).
#
# Usage: ./test-inference.sh <model-name> [namespace]
#
#   <model-name>  AIMService name (AIM Engine) or InferenceService name (KServe direct),
#                 i.e. the metadata.name in the example YAML, e.g. google-gemma-3-27b
#   [namespace]   Namespace of the model (default: blueprints)
#
# What it does:
#   1. Finds the InferenceService (AIM Engine and KServe direct both create one)
#   2. Waits until it is Ready
#   3. Sends /v1/models and /v1/chat/completions through the Traefik ingress
#      (Host header = hostname KServe created), or through kubectl port-forward
#   4. Exits 0 only if both requests succeed
#
# Environment variables:
#   KUBECONFIG    Kubeconfig to use (default: your current kubectl configuration)
#   NODE_IP       Address of the node's ingress (default: host of the kubeconfig server)
#   INGRESS_PORT  Ingress HTTP port (default: 80)
#   METHOD        auto (default: ingress, then port-forward), ingress, or port-forward
#   TIMEOUT       Seconds to wait for the model to become Ready (default: 1800)

set -uo pipefail

NAME="${1:-}"
NAMESPACE="${2:-blueprints}"
INGRESS_PORT="${INGRESS_PORT:-80}"
METHOD="${METHOD:-auto}"
TIMEOUT="${TIMEOUT:-1800}"
PROMPT="What is the future of AI? Answer in one sentence."

PF_PID=""
PF_LOG=""
cleanup() {
    [ -n "$PF_PID" ] && kill "$PF_PID" 2>/dev/null
    [ -n "$PF_LOG" ] && rm -f "$PF_LOG"
}
trap cleanup EXIT

fail() { echo "✗ $*" >&2; exit 1; }

for tool in kubectl curl jq; do
    command -v "$tool" >/dev/null || fail "$tool is required but not installed"
done

if [ -z "$NAME" ]; then
    echo "Usage: $0 <model-name> [namespace]"
    echo ""
    echo "Models in namespace '$NAMESPACE':"
    echo "  AIM Engine (AIMService):"
    kubectl get aimservice -n "$NAMESPACE" --no-headers -o custom-columns='NAME:metadata.name' 2>/dev/null | sed 's/^/    /'
    echo "  KServe direct (InferenceService):"
    kubectl get inferenceservice -n "$NAMESPACE" --no-headers -l '!aim.eai.amd.com/service.name' \
        -o custom-columns='NAME:metadata.name' 2>/dev/null | sed 's/^/    /'
    exit 1
fi

echo "=========================================="
echo "Testing inference endpoint: $NAME ($NAMESPACE)"
echo "=========================================="

# ---------------------------------------------------------------------------
# 1+2. Find the InferenceService and wait for it to become Ready
# ---------------------------------------------------------------------------
if kubectl get aimservice "$NAME" -n "$NAMESPACE" &>/dev/null; then
    TYPE="AIM Engine"
elif kubectl get inferenceservice "$NAME" -n "$NAMESPACE" &>/dev/null; then
    TYPE="KServe direct"
else
    fail "'$NAME' is neither an AIMService nor an InferenceService in namespace '$NAMESPACE'"
fi
echo "Deployment type: $TYPE"

find_isvc() {
    if [ "$TYPE" = "AIM Engine" ]; then
        kubectl get inferenceservice -n "$NAMESPACE" -l "aim.eai.amd.com/service.name=$NAME" \
            -o jsonpath='{.items[0].metadata.name}' 2>/dev/null
    else
        echo "$NAME"
    fi
}

echo "Waiting for the model to be ready (timeout ${TIMEOUT}s; the first start downloads the weights)..."
ISVC=""
ready=""
elapsed=0
last=""
while [ "$elapsed" -lt "$TIMEOUT" ]; do
    ISVC=$(find_isvc)
    if [ -n "$ISVC" ]; then
        ready=$(kubectl get inferenceservice "$ISVC" -n "$NAMESPACE" \
            -o jsonpath='{.status.conditions[?(@.type=="Ready")].status}' 2>/dev/null)
        [ "$ready" = "True" ] && break
        state="InferenceService $ISVC not ready"
    else
        state="InferenceService not created yet"
    fi
    if [ "$TYPE" = "AIM Engine" ]; then
        state="$state (AIMService: $(kubectl get aimservice "$NAME" -n "$NAMESPACE" -o jsonpath='{.status.status}' 2>/dev/null))"
    fi
    [ "$state" != "$last" ] && echo "  $state" && last="$state"
    sleep 10
    elapsed=$((elapsed + 10))
done

if [ "$ready" != "True" ]; then
    kubectl get pods -n "$NAMESPACE" 2>/dev/null | grep -E "NAME|$NAME"
    fail "Model did not become ready within ${TIMEOUT}s"
fi
echo "✓ Ready: $ISVC"

HOST=$(kubectl get inferenceservice "$ISVC" -n "$NAMESPACE" -o jsonpath='{.status.url}' | sed 's|^[a-z]*://||')
[ -n "$HOST" ] || fail "InferenceService $ISVC has no URL"
echo "Ingress host: $HOST"

# ---------------------------------------------------------------------------
# 3. Send requests
# ---------------------------------------------------------------------------
# curl_json <url> [curl args...]  ->  sets BODY and CODE
curl_json() {
    local url="$1"; shift
    local out
    out=$(curl -sS -m 180 -w '\n%{http_code}' "$@" "$url" 2>&1) || { BODY="$out"; CODE="000"; return; }
    CODE="${out##*$'\n'}"
    BODY="${out%$'\n'*}"
}

# run_tests <base-url> [extra curl args...]
run_tests() {
    local base="$1"; shift

    echo ""
    echo "GET $base/v1/models"
    curl_json "$base/v1/models" "$@"
    [ "$CODE" = "200" ] || { echo "✗ HTTP $CODE: ${BODY:0:300}" >&2; return 1; }
    MODEL_ID=$(echo "$BODY" | jq -r '.data[0].id // empty')
    [ -n "$MODEL_ID" ] || { echo "✗ No model in /v1/models response: ${BODY:0:300}" >&2; return 1; }
    echo "✓ HTTP 200, model: $MODEL_ID"

    echo ""
    echo "POST $base/v1/chat/completions"
    local payload
    payload=$(jq -n --arg m "$MODEL_ID" --arg p "$PROMPT" \
        '{model: $m, messages: [{role: "user", content: $p}], max_tokens: 100}')
    curl_json "$base/v1/chat/completions" "$@" -H 'Content-Type: application/json' -d "$payload"
    [ "$CODE" = "200" ] || { echo "✗ HTTP $CODE: ${BODY:0:300}" >&2; return 1; }
    CONTENT=$(echo "$BODY" | jq -r '.choices[0].message.content // empty')
    [ -n "$CONTENT" ] || { echo "✗ Empty completion: ${BODY:0:300}" >&2; return 1; }
    echo "✓ HTTP 200"
    echo "  Prompt:   $PROMPT"
    echo "  Response: $CONTENT"
}

test_ingress() {
    local ip="${NODE_IP:-}"
    if [ -z "$ip" ]; then
        ip=$(kubectl config view --minify -o jsonpath='{.clusters[0].cluster.server}' 2>/dev/null \
            | sed -E 's|^[a-z]+://||; s|:[0-9]+$||; s|/.*$||')
    fi
    [ -n "$ip" ] || { echo "✗ Cannot determine the node address; set NODE_IP" >&2; return 1; }
    echo ""
    echo "--- Via ingress: http://$ip:$INGRESS_PORT  (Host: $HOST)"
    run_tests "http://$ip:$INGRESS_PORT" -H "Host: $HOST"
}

test_port_forward() {
    echo ""
    echo "--- Via kubectl port-forward: svc/${ISVC}-predictor"
    PF_LOG=$(mktemp)
    kubectl port-forward -n "$NAMESPACE" "svc/${ISVC}-predictor" :80 >"$PF_LOG" 2>&1 &
    PF_PID=$!
    local port=""
    for _ in $(seq 1 30); do
        port=$(sed -nE 's/^Forwarding from 127\.0\.0\.1:([0-9]+) .*/\1/p' "$PF_LOG" | head -1)
        [ -n "$port" ] && break
        kill -0 "$PF_PID" 2>/dev/null || break
        sleep 0.5
    done
    [ -n "$port" ] || { echo "✗ Port-forward failed: $(cat "$PF_LOG")" >&2; return 1; }
    run_tests "http://127.0.0.1:$port"
}

rc=1
case "$METHOD" in
    ingress)      test_ingress && rc=0 ;;
    port-forward) test_port_forward && rc=0 ;;
    auto)
        if test_ingress; then
            rc=0
        else
            echo "Ingress test failed, falling back to port-forward"
            test_port_forward && rc=0
        fi ;;
    *) fail "METHOD must be auto, ingress or port-forward" ;;
esac

echo ""
echo "=========================================="
if [ "$rc" -eq 0 ]; then
    echo "✓ Inference test successful"
    echo "=========================================="
    echo ""
    echo "Access from your machine (add to /etc/hosts: <node-ip> $HOST):"
    echo "  curl http://$HOST/v1/models"
    echo "  curl -H 'Host: $HOST' http://<node-ip>/v1/models   # without /etc/hosts"
else
    echo "✗ Inference test FAILED"
    echo "=========================================="
fi
exit "$rc"
