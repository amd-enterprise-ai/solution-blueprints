#!/bin/bash
# Copyright © Advanced Micro Devices, Inc., or its affiliates.
#
# SPDX-License-Identifier: MIT

# AIM Platform Deployment Script
#
# Installs the complete AI infrastructure stack on K3S or MicroK8s:
#   - AMD GPU drivers (amdgpu-dkms)
#   - K3S or MicroK8s Kubernetes cluster
#   - cert-manager, AMD GPU Operator, Gateway API
#   - KServe (model serving)
#   - AIM Engine (model management)
#   - NFS storage provisioner
#
# Configure kubernetes_distribution in vars/configuration.yml:
#   "k3s"      - K3S (default)
#   "microk8s" - Canonical MicroK8s
#
# After installation, deploy models using:
#   ./deploy-models.sh
#
# Usage:
#   Full installation:     ./deploy.sh
#   Specific layers:       ./deploy.sh --tags "k3s-cluster"
#   Dry run (preview):     ./deploy-dry-run.sh
#   No prompts:            ./deploy.sh --no-prompt
#   No prompts (short):    ./deploy.sh -y

set -e

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
PROJECT_ROOT="$(cd "${SCRIPT_DIR}/.." && pwd)"

# Parse arguments for --no-prompt flag
NO_PROMPT=false
ANSIBLE_ARGS=()
for arg in "$@"; do
    if [ "$arg" == "--no-prompt" ] || [ "$arg" == "-y" ]; then
        NO_PROMPT=true
    else
        ANSIBLE_ARGS+=("$arg")
    fi
done

echo "=========================================="
echo "  AIM Platform on K3S - Infrastructure"
echo "=========================================="
echo ""

# ─────────────────────────────────────────────────────────────────────────────
# Pre-checks
# ─────────────────────────────────────────────────────────────────────────────

# Check if Ansible is installed
if ! command -v ansible &> /dev/null; then
    echo "Error: Ansible is not installed"
    echo ""
    echo "Please install Ansible first:"
    echo "  Ubuntu/Debian: sudo apt install -y ansible"
    echo "  macOS:         brew install ansible"
    echo "  RHEL/CentOS:   sudo yum install -y ansible"
    exit 1
fi

# Check if inventory file is configured
if ! grep -q "^[0-9]" "${PROJECT_ROOT}/inventory.ini" 2>/dev/null; then
    if ! grep -q "localhost" "${PROJECT_ROOT}/inventory.ini" 2>/dev/null; then
        echo "Error: inventory.ini is not configured"
        echo ""
        echo "Please edit inventory.ini and add your GPU node:"
        echo ""
        echo "  For remote node:"
        echo "    [gpu_nodes]"
        echo "    <NODE_IP> ansible_user=<USER>"
        echo ""
        echo "  For local node:"
        echo "    [gpu_nodes]"
        echo "    localhost ansible_connection=local ansible_user=\$USER"
        exit 1
    fi
fi

# ─────────────────────────────────────────────────────────────────────────────
# Install Ansible collections
# ─────────────────────────────────────────────────────────────────────────────

echo "Installing Ansible collections..."
ansible-galaxy collection install -r "${PROJECT_ROOT}/requirements.yml" --force

# ─────────────────────────────────────────────────────────────────────────────
# Test connectivity
# ─────────────────────────────────────────────────────────────────────────────

echo ""
echo "Testing SSH connectivity to GPU nodes..."
if ! ansible gpu_nodes -i "${PROJECT_ROOT}/inventory.ini" -m ping --ask-become-pass; then
    echo ""
    echo "Error: Cannot connect to GPU nodes"
    echo "Please check your SSH configuration and inventory.ini"
    exit 1
fi

echo ""
echo "Connectivity test passed!"

# ─────────────────────────────────────────────────────────────────────────────
# Show what will be installed
# ─────────────────────────────────────────────────────────────────────────────

echo ""
echo "The following components will be installed:"
echo ""
echo "  Step 1: preflight"
echo "    - Ubuntu version verification"
echo "    - AMD GPU hardware detection"
echo ""
echo "  Step 2: driver (if direct install method)"
echo "    - AMD GPU kernel driver (amdgpu-dkms)"
echo ""
echo "  Step 3: kubernetes"
echo "    - K3S or MicroK8s (based on kubernetes_distribution)"
echo "    - Helm package manager"
echo ""
echo "  Step 4: platform"
echo "    - cert-manager"
echo "    - Gateway API"
echo ""
echo "  Step 5: storage"
echo "    - NFS storage provisioner"
echo "    - Local registry (optional, for KMM)"
echo ""
echo "  Step 6: gpu-operator"
echo "    - AMD GPU Operator"
echo "    - DeviceConfig (with optional KMM driver build)"
echo ""
echo "  Step 7: kserve"
echo "    - KServe CRDs and controller"
echo ""
echo "  Step 8: aim"
echo "    - AIM Engine CRDs"
echo "    - AIM Engine controller"
echo ""
echo "Estimated time: 20-30 minutes (KMM mode adds 5-15 min for driver build)"
echo ""

# ─────────────────────────────────────────────────────────────────────────────
# Confirm and run
# ─────────────────────────────────────────────────────────────────────────────

if [ "$NO_PROMPT" = false ]; then
    read -rp "Continue with installation? [Y/n]: " confirm
    if [[ "$confirm" =~ ^[Nn]$ ]]; then
        echo "Installation cancelled."
        exit 0
    fi
else
    echo "Running in non-interactive mode (--no-prompt)"
fi

echo ""
echo "Starting installation..."
echo ""

# ─────────────────────────────────────────────────────────────────────────────
# Run the playbook
# ─────────────────────────────────────────────────────────────────────────────

ansible-playbook "${PROJECT_ROOT}/site.yml" \
    -i "${PROJECT_ROOT}/inventory.ini" \
    "${ANSIBLE_ARGS[@]}" \
    --ask-become-pass

# ─────────────────────────────────────────────────────────────────────────────
# Run verification (if full install)
# ─────────────────────────────────────────────────────────────────────────────

ARGS_STR="${ANSIBLE_ARGS[*]}"
if [[ "$ARGS_STR" != *"--tags"* ]] && [[ "$ARGS_STR" != *"--skip-tags"* ]]; then
    echo ""
    echo "Running verification checks..."
    ansible-playbook "${PROJECT_ROOT}/playbooks/09_validate.yml" \
        -i "${PROJECT_ROOT}/inventory.ini" \
        "${ANSIBLE_ARGS[@]}" \
        --ask-become-pass
fi

# ─────────────────────────────────────────────────────────────────────────────
# Done
# ─────────────────────────────────────────────────────────────────────────────

echo ""
echo "=========================================="
echo "  Infrastructure Installation Complete!"
echo "=========================================="
echo ""
echo "Both AIM Engine and KServe are now available."
echo ""
echo "Kubeconfig copied to local machine:"
echo "  K3S:      ~/.kube/k3s-aim-config"
echo "  MicroK8s: ~/.kube/microk8s-aim-config"
echo ""
echo "To use cluster:"
echo "  export KUBECONFIG=~/.kube/<config-file>"
echo "  kubectl get nodes"
echo ""
echo "Next steps - deploy a model:"
echo ""
echo "  Option 1: Interactive menu"
echo "    ./scripts/deploy-models.sh"
echo ""
echo "  Option 2: Apply YAML directly"
echo "    kubectl apply -f examples/aim-engine-model-deployments/openai-gpt-oss-20b.yaml"
echo "    kubectl apply -f examples/kserve-model-deployments/openai-gpt-oss-20b.yaml"
echo ""
echo "Monitor deployments:"
echo "    kubectl get aimservice -w"
echo "    kubectl get inferenceservice -w"
echo ""
