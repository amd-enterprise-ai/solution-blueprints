#!/bin/bash
# Copyright © Advanced Micro Devices, Inc., or its affiliates.
#
# SPDX-License-Identifier: MIT


set -e

# Colors for output
RED='\033[0;31m'
GREEN='\033[0;32m'
YELLOW='\033[1;33m'
BLUE='\033[0;34m'
NC='\033[0m' # No Color

# Usage
usage() {
    echo "Usage: $0 <service-name> [namespace] [local-port] [access-type]"
    echo ""
    echo "Arguments:"
    echo "  service-name   Kubernetes service name (required)"
    echo "  namespace      Kubernetes namespace (default: blueprints)"
    echo "  local-port     Local port to forward to (default: 8080)"
    echo "  access-type    'local' or 'external' (default: external)"
    echo ""
    echo "Examples:"
    echo "  $0 google-gemma-3-27b-<hash>-predictor"
    echo "  $0 mistral-small-3-2-24b-predictor blueprints 8080 external"
    echo ""
    echo "Available services:"
    kubectl get svc -A --no-headers 2>/dev/null | grep -v kubernetes | awk '{print "  " $2 " (namespace: " $1 ")"}'
    exit 1
}

# Check arguments
if [ -z "$1" ]; then
    usage
fi

# Default values
SVC_NAME="${1}"
NAMESPACE="${2:-blueprints}"
LOCAL_PORT="${3:-8080}"
ACCESS_TYPE="${4:-external}"

echo -e "${BLUE}========================================${NC}"
echo -e "${BLUE}Inference Endpoint Port Forward${NC}"
echo -e "${BLUE}========================================${NC}"
echo ""

# Check if kubectl is available
if ! command -v kubectl &> /dev/null; then
    echo -e "${RED}Error: kubectl not found${NC}"
    exit 1
fi

# Check if service exists
if ! kubectl get svc "${SVC_NAME}" -n "${NAMESPACE}" &> /dev/null; then
    echo -e "${RED}Error: Service '${SVC_NAME}' not found in namespace '${NAMESPACE}'${NC}"
    echo ""
    echo "Available services:"
    kubectl get svc -n "${NAMESPACE}" --no-headers 2>/dev/null | awk '{print "  " $1}'
    exit 1
fi

echo -e "${GREEN}✓ Found service: ${SVC_NAME}${NC}"

# Get service port
SVC_PORT=$(kubectl get svc "${SVC_NAME}" -n "${NAMESPACE}" -o jsonpath='{.spec.ports[0].port}')
echo -e "${GREEN}✓ Service port: ${SVC_PORT}${NC}"
echo ""

# Display connection info
echo -e "${BLUE}Connection Info${NC}"
echo -e "  Service:    ${SVC_NAME}"
echo -e "  Namespace:  ${NAMESPACE}"
echo -e "  Local Port: ${LOCAL_PORT} -> ${SVC_PORT}"
echo ""

# Start port forwarding
if [ "$ACCESS_TYPE" = "external" ]; then
    SERVER_IP=$(hostname -I | awk '{print $1}')
    echo -e "${GREEN}Starting port-forward (external access)...${NC}"
    echo -e "Endpoint: ${YELLOW}http://${SERVER_IP}:${LOCAL_PORT}${NC}"
    echo ""
    echo -e "Test: curl http://${SERVER_IP}:${LOCAL_PORT}/v1/models"
    echo -e "${RED}Press Ctrl+C to stop${NC}"
    echo ""
    kubectl port-forward -n "${NAMESPACE}" --address 0.0.0.0 "svc/${SVC_NAME}" "${LOCAL_PORT}:${SVC_PORT}"
else
    echo -e "${GREEN}Starting port-forward (local access)...${NC}"
    echo -e "Endpoint: ${YELLOW}http://localhost:${LOCAL_PORT}${NC}"
    echo ""
    echo -e "Test: curl http://localhost:${LOCAL_PORT}/v1/models"
    echo -e "${RED}Press Ctrl+C to stop${NC}"
    echo ""
    kubectl port-forward -n "${NAMESPACE}" "svc/${SVC_NAME}" "${LOCAL_PORT}:${SVC_PORT}"
fi
