#!/bin/bash
# Copyright © Advanced Micro Devices, Inc., or its affiliates.
#
# SPDX-License-Identifier: MIT

# Red Hat OpenShift AI Infra Blueprint - teardown
#
# Removes what scripts/deploy.sh installed, in dependency order. The OpenShift
# cluster itself is kept.
#   1. Model deployments (InferenceServices, ServingRuntimes) - releases the GPUs
#   2. OpenShift AI setup (AIM serving runtime templates, hardware profile)
#   3. OpenShift AI, AMD GPU Operator, KMM, NFD, amdgpu blacklist (node reboot)
#   4. Model cache storage (PVC; LVMS also removes the LVMCluster and operator)
#
# Usage:
#   Everything:            ./scripts/destroy.sh
#   Selected parts:        ./scripts/destroy.sh --tags models,setup
#   No prompts:            ./scripts/destroy.sh -y
#
# Tags: models, setup, storage, components (default: all four; run in the order models, setup, components, storage)
# Other arguments are passed to ansible-playbook, e.g. -e delete_ai_namespace=true

set -euo pipefail

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
PROJECT_ROOT="$(cd "${SCRIPT_DIR}/.." && pwd)"

NO_PROMPT=false
PARTS="models,setup,storage,components"
ANSIBLE_ARGS=()
while [[ $# -gt 0 ]]; do
    case "$1" in
        -y|--no-prompt) NO_PROMPT=true; shift ;;
        --tags) PARTS="$2"; shift 2 ;;
        --tags=*) PARTS="${1#--tags=}"; shift ;;
        *) ANSIBLE_ARGS+=("$1"); shift ;;
    esac
done

has() { [[ ",$PARTS," == *",$1,"* || ",$PARTS," == *",all,"* ]]; }

for tool in ansible-playbook oc jq; do
    command -v "$tool" &>/dev/null || { echo "Error: $tool is not installed or not on PATH"; exit 1; }
done
export KUBECONFIG="${KUBECONFIG:-$HOME/.kube/config}"
oc whoami &>/dev/null || { echo "Error: cannot reach the cluster with KUBECONFIG=$KUBECONFIG"; exit 1; }

echo "=============================================="
echo "  Teardown: Red Hat OpenShift AI blueprint"
echo "=============================================="
echo "Cluster: $(oc whoami --show-server)"
echo ""
echo "Will remove:"
has models     && echo "  - model deployments (InferenceServices, ServingRuntimes) in the blueprint namespace (ai_namespace; -e model_all_namespaces=true for all projects)"
has setup      && echo "  - AIM serving runtime templates and the AMD Instinct hardware profile"
has storage    && echo "  - model cache storage (model_storage_backend in vars/configuration.yml)"
has components && echo "  - OpenShift AI, AMD GPU Operator, KMM, NFD, amdgpu blacklist (GPU nodes reboot)"
echo ""

SKIP_CONFIRM=false
if [ "$NO_PROMPT" = false ]; then
    read -rp "Continue? (y/N) " answer
    [[ "$answer" =~ ^[Yy]$ ]] || { echo "Aborted."; exit 0; }
fi
SKIP_CONFIRM=true   # the playbooks' own pauses are covered by this prompt (or -y)

cd "${PROJECT_ROOT}"
run() { ansible-playbook "$1" -e skip_confirm="$SKIP_CONFIRM" "${ANSIBLE_ARGS[@]}"; }

has models     && run playbooks/uninstall_model_deployments.yml
has setup      && run playbooks/uninstall_openshift_ai_setup.yml
has components && run playbooks/uninstall_ai_components.yml
if has components && has storage; then
    # components ends with a GPU node reboot; wait until the nodes have settled before touching storage
    echo "Waiting for the nodes to be Ready after the reboot..."
    oc wait --for=condition=Ready nodes --all --timeout=1200s || true
fi
# storage goes last: OpenShift AI (model registry) can still use the same StorageClass
has storage    && run playbooks/uninstall_model_storage.yml

echo ""
echo "Teardown complete. The cluster and the ai-workloads project are kept"
echo "(remove the project with: oc delete project ai-workloads)."
