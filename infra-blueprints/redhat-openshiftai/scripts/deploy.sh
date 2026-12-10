#!/bin/bash
# Copyright © Advanced Micro Devices, Inc., or its affiliates.
#
# SPDX-License-Identifier: MIT

# Red Hat OpenShift AI Infra Blueprint - deployment
#
# Installs onto an EXISTING OpenShift cluster (the cluster itself is not created):
#   - Node Feature Discovery, Kernel Module Management (Red Hat operators)
#   - OpenShift internal image registry (for the GPU driver build)
#   - amdgpu blacklist MachineConfig (REBOOTS the GPU nodes)
#   - AMD GPU Operator with a DeviceConfig (driver built through KMM)
#   - Red Hat OpenShift AI with KServe (RawDeployment) and the dashboard gateway
#   - ai-workloads project, secrets, AMD Instinct hardware profile, AIM serving runtime templates
#   - Model cache PVC (LVMS, NFS or an existing StorageClass)
#
# Prerequisites: oc logged in as cluster-admin (KUBECONFIG or ~/.kube/config),
# Ansible core 2.14+, jq.
#
# Usage:
#   Full installation:     ./scripts/deploy.sh
#   Single steps:          ./scripts/deploy.sh --tags step2
#   Single parts:          ./scripts/deploy.sh --tags setup   (components, setup, storage: same tags as destroy.sh)
#   Single components:     ./scripts/deploy.sh --tags gpu-operator
#   No prompts:            ./scripts/deploy.sh -y        (or --no-prompt)
#   Other ansible options are passed through, e.g. -e gpu_enabled=false

set -euo pipefail

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
PROJECT_ROOT="$(cd "${SCRIPT_DIR}/.." && pwd)"

NO_PROMPT=false
ANSIBLE_ARGS=()
for arg in "$@"; do
    if [ "$arg" == "--no-prompt" ] || [ "$arg" == "-y" ]; then
        NO_PROMPT=true
    else
        ANSIBLE_ARGS+=("$arg")
    fi
done

echo "=============================================="
echo "  Red Hat OpenShift AI with AMD Instinct GPUs"
echo "=============================================="
echo ""

for tool in ansible-playbook oc jq; do
    if ! command -v "$tool" &>/dev/null; then
        echo "Error: $tool is not installed or not on PATH"
        exit 1
    fi
done

export KUBECONFIG="${KUBECONFIG:-$HOME/.kube/config}"
if ! oc whoami &>/dev/null; then
    echo "Error: cannot reach the cluster with KUBECONFIG=$KUBECONFIG"
    echo "Log in first, for example: oc login https://api.<cluster>:6443 -u kubeadmin"
    exit 1
fi

echo "Cluster:    $(oc whoami --show-server)"
echo "User:       $(oc whoami)"
echo "KUBECONFIG: $KUBECONFIG"
echo ""
echo "Steps:"
echo "  1. Pre-flight checks (access, nodes, operator catalogs, AMD GPUs)"
echo "  2. NFD, KMM, image registry, amdgpu blacklist (node reboot), AMD GPU Operator, OpenShift AI"
echo "  3. ai-workloads project, secrets, hardware profile, AIM serving runtime templates"
echo "  4. Model cache storage ($(grep -E '^model_storage_backend:' "${PROJECT_ROOT}/vars/configuration.yml" | awk -F'"' '{print $2}'))"
echo "  5. Validation reports (reports/)"
echo ""
echo "WARNING: step 2 applies a MachineConfig that reboots the GPU nodes."
echo ""

if [ "$NO_PROMPT" = false ]; then
    read -rp "Continue? (y/N) " answer
    [[ "$answer" =~ ^[Yy]$ ]] || { echo "Aborted."; exit 0; }
fi

cd "${PROJECT_ROOT}"
ansible-playbook site.yml "${ANSIBLE_ARGS[@]}"

echo ""
echo "=============================================="
echo "  Done"
echo "=============================================="
echo ""
echo "OpenShift AI dashboard:"
echo "  https://$(oc get route -n openshift-ingress data-science-gateway -o jsonpath='{.spec.host}' 2>/dev/null || echo '<pending>')"
echo ""
echo "Deploy a model:"
echo "  ./scripts/deploy-models.sh"
echo ""
