#!/bin/bash
# Copyright © Advanced Micro Devices, Inc., or its affiliates.
#
# SPDX-License-Identifier: MIT

# Validate Stack script for AIM Platform on K3S or MicroK8s
# Runs comprehensive validation of cluster, AI components, and AIM deployments
# Generates consolidated reports in reports/ directory
#
# Usage:
#   Full validation:       ./validate-stack.sh
#   With GPU metrics:      ./validate-stack.sh --gpu-metrics
#   Pass ansible options:  ./validate-stack.sh -- -e kubernetes_distribution=microk8s
#
# Options after "--" are passed to ansible-playbook. Note that only
# validate_ai_components.yml defines tags (gpu, kserve, aim, nfs, ...); filtering
# validate_stack.yml with --tags skips the other playbooks and the consolidated
# report. To validate one component, run that playbook directly:
#   ansible-playbook playbooks/validate_ai_components.yml --tags kserve --ask-become-pass
#
# For individual validations:
#   ansible-playbook playbooks/validate_cluster.yml --ask-become-pass
#   ansible-playbook playbooks/validate_ai_components.yml --ask-become-pass
#   ansible-playbook playbooks/validate_aim_deployment.yml --ask-become-pass
#   ansible-playbook playbooks/validate_gpu_metrics.yml --ask-become-pass

set -e

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
PROJECT_ROOT="$(cd "${SCRIPT_DIR}/.." && pwd)"

# Parse arguments
GPU_METRICS=false
ANSIBLE_ARGS=()
while [[ $# -gt 0 ]]; do
    case $1 in
        --gpu-metrics)
            GPU_METRICS=true
            shift
            ;;
        --)
            shift
            ANSIBLE_ARGS+=("$@")
            break
            ;;
        *)
            ANSIBLE_ARGS+=("$1")
            shift
            ;;
    esac
done

echo "=========================================="
echo "  AIM Platform Stack Validation"
echo "=========================================="
echo ""
echo "This will run comprehensive validation checks:"
echo "  1. Cluster health (K3S or MicroK8s)"
echo "  2. AI/GPU components (GPU Operator, KServe, etc.)"
echo "  3. AIM deployments (models, services)"
if [ "$GPU_METRICS" = true ]; then
echo "  4. GPU metrics (requires port-forward running)"
fi
echo ""
echo "Reports will be generated in: ${PROJECT_ROOT}/reports/"
echo ""

# Check if Ansible is installed
if ! command -v ansible &> /dev/null; then
    echo "Error: Ansible is not installed"
    exit 1
fi

# Check if inventory file is configured
if ! grep -q "^[0-9]" "${PROJECT_ROOT}/inventory.ini"; then
    if ! grep -q "localhost" "${PROJECT_ROOT}/inventory.ini"; then
        echo "Error: inventory.ini is not configured"
        echo "Please edit inventory.ini and add your GPU node IP address"
        exit 1
    fi
fi

# Change to project root so reports are created there
cd "${PROJECT_ROOT}"

# Create reports directory
mkdir -p reports

echo "Testing SSH connectivity to GPU nodes..."
if ! ansible gpu_nodes -i "${PROJECT_ROOT}/inventory.ini" -m ping --ask-become-pass; then
    echo "Error: Cannot connect to GPU nodes"
    exit 1
fi

echo ""
echo "Running stack validation..."
echo ""

# Run the consolidated stack validation playbook
ansible-playbook "${PROJECT_ROOT}/playbooks/validate_stack.yml" \
    -i "${PROJECT_ROOT}/inventory.ini" \
    --ask-become-pass "${ANSIBLE_ARGS[@]}"

# Run GPU metrics validation if requested
if [ "$GPU_METRICS" = true ]; then
    echo ""
    echo "Running GPU metrics validation..."
    echo "Note: This requires port-forward to metrics exporter:"
    echo "  kubectl port-forward -n kube-amd-gpu svc/gpu-config-metrics-exporter 5000:5000"
    echo ""
    ansible-playbook "${PROJECT_ROOT}/playbooks/validate_gpu_metrics.yml" \
        -i "${PROJECT_ROOT}/inventory.ini" \
        --ask-become-pass "${ANSIBLE_ARGS[@]}" || echo "GPU metrics validation skipped (port-forward not running?)"
fi

echo ""
echo "=========================================="
echo "  Stack Validation Complete"
echo "=========================================="
echo ""
echo "Reports generated in: $(pwd)/reports/"
echo ""
echo "Individual reports:"
ls -1 reports/*.json 2>/dev/null | while read f; do echo "  $f"; done || echo "  (no JSON reports)"
echo ""
echo "Consolidated reports:"
ls -1 reports/stack-validation-*.html reports/stack-validation-*.md 2>/dev/null | while read f; do echo "  $f"; done || echo "  (no consolidated reports)"
if [ "$GPU_METRICS" = true ]; then
echo ""
echo "GPU metrics reports:"
ls -1 reports/gpu-metrics.* 2>/dev/null | while read f; do echo "  $f"; done || echo "  (no GPU metrics reports)"
fi
echo ""
