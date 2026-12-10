#!/bin/bash
# Copyright © Advanced Micro Devices, Inc., or its affiliates.
#
# SPDX-License-Identifier: MIT

# Destroy script for AMD Enterprise AI Stack
# Removes all installed components
#
# Usage:
#   Full destruction:           ./destroy.sh
#   Selective (by tags):        ./destroy.sh --tags "aim,kserve"
#   Skip K3S uninstall:         ./destroy.sh --skip-tags "k3s-cluster"
#   No prompts (automation):    ./destroy.sh --no-prompt
#
# For selective component removal, use individual playbooks:
#   ansible-playbook playbooks/uninstall_aim.yml --ask-become-pass
#   ansible-playbook playbooks/uninstall_kserve.yml --ask-become-pass
#   ansible-playbook playbooks/uninstall_gpu_operator.yml --ask-become-pass
#   ansible-playbook playbooks/uninstall_storage.yml --ask-become-pass
#   ansible-playbook playbooks/uninstall_platform.yml --ask-become-pass

set -e

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
PROJECT_ROOT="$(cd "${SCRIPT_DIR}/.." && pwd)"

# Parse arguments: --no-prompt/-y is ours, everything else is passed to
# ansible-playbook. --tags/--skip-tags are also read to show what will be removed.
NO_PROMPT=false
ANSIBLE_ARGS=()
SELECTED_TAGS=""
SKIPPED_TAGS=""
while [ $# -gt 0 ]; do
    case "$1" in
        --no-prompt|-y)
            NO_PROMPT=true ;;
        --tags|-t)
            ANSIBLE_ARGS+=("$1")
            if [ $# -gt 1 ]; then shift; ANSIBLE_ARGS+=("$1"); SELECTED_TAGS="${SELECTED_TAGS},$1"; fi ;;
        --tags=*)
            ANSIBLE_ARGS+=("$1"); SELECTED_TAGS="${SELECTED_TAGS},${1#--tags=}" ;;
        --skip-tags)
            ANSIBLE_ARGS+=("$1")
            if [ $# -gt 1 ]; then shift; ANSIBLE_ARGS+=("$1"); SKIPPED_TAGS="${SKIPPED_TAGS},$1"; fi ;;
        --skip-tags=*)
            ANSIBLE_ARGS+=("$1"); SKIPPED_TAGS="${SKIPPED_TAGS},${1#--skip-tags=}" ;;
        *)
            ANSIBLE_ARGS+=("$1") ;;
    esac
    shift
done

# Steps, in removal order: "<default 1|0>|<label>|<tags that select it>"
# Must match the tags in playbooks/destroy.yml. Steps with default=0 are tagged
# "never" there and only run when explicitly selected.
STEPS=(
    "1|AIM Engine|all,step1,aim,remove-aim"
    "1|KServe|all,step2,kserve,remove-kserve"
    "1|GPU Operator (and KMM artifacts)|all,step3,gpu-operator,remove-gpu-operator"
    "1|Storage (NFS, Local Registry)|all,step4,storage,remove-storage"
    "1|Platform (cert-manager, Gateway API)|all,step5,platform,remove-platform"
    "0|K3S cluster|step6,k3s,remove-k3s"
    "0|MicroK8s|step6b,microk8s,remove-microk8s"
    "0|GPU driver|step7,driver,remove-driver"
)

# True if any tag in comma list $1 appears in comma list $2
tags_overlap() {
    local a b
    IFS=',' read -ra a <<< "$1"
    IFS=',' read -ra b <<< "$2"
    for x in "${a[@]}"; do
        [ -z "$x" ] && continue
        for y in "${b[@]}"; do
            [ "$x" == "$y" ] && return 0
        done
    done
    return 1
}

# Work out which steps ansible will run (mirrors ansible's tag selection)
SELECTED_LABELS=()
for step in "${STEPS[@]}"; do
    IFS='|' read -r default label step_tags <<< "$step"
    if [ -n "$SELECTED_TAGS" ]; then
        tags_overlap "$SELECTED_TAGS" "$step_tags" || continue
    else
        [ "$default" == "1" ] || continue
    fi
    if [ -n "$SKIPPED_TAGS" ] && tags_overlap "$SKIPPED_TAGS" "$step_tags"; then
        continue
    fi
    SELECTED_LABELS+=("$label")
done

echo "=========================================="
echo "  AIM Stack Destruction Script"
echo "=========================================="
echo ""
echo "WARNING: This will remove installed components!"
echo ""
if [ ${#SELECTED_LABELS[@]} -eq 0 ]; then
    echo "No components match the given --tags/--skip-tags; nothing will be removed."
else
    echo "Components to be removed (in dependency order):"
    n=1
    for label in "${SELECTED_LABELS[@]}"; do
        echo "  ${n}. ${label}"
        n=$((n + 1))
    done
fi
echo ""
if [ -z "$SELECTED_TAGS" ]; then
    echo "Optional (not removed unless selected with --tags):"
    echo "  K3S cluster   (--tags k3s)"
    echo "  MicroK8s      (--tags microk8s)"
    echo "  GPU driver    (--tags driver)"
    echo ""
fi

# Check if Ansible is installed
if ! command -v ansible &> /dev/null; then
    echo "Error: Ansible is not installed"
    exit 1
fi

# Check if inventory file is configured
if ! grep -q "^[0-9]" "${PROJECT_ROOT}/inventory.ini" 2>/dev/null; then
    if ! grep -q "localhost" "${PROJECT_ROOT}/inventory.ini" 2>/dev/null; then
        echo "Error: inventory.ini is not configured"
        echo "Please edit inventory.ini and add your GPU node IP address"
        exit 1
    fi
fi

# Confirmation prompt (skip if --no-prompt)
if [ "$NO_PROMPT" = false ]; then
    read -p "Are you sure you want to destroy the setup? (yes/no): " confirm
    if [ "$confirm" != "yes" ]; then
        echo "Destruction cancelled."
        exit 0
    fi
else
    echo "Running in non-interactive mode (--no-prompt)"
fi

echo ""
echo "Testing SSH connectivity to GPU nodes..."
if ! ansible gpu_nodes -i "${PROJECT_ROOT}/inventory.ini" -m ping --ask-become-pass; then
    echo "Error: Cannot connect to GPU nodes"
    exit 1
fi

echo ""
echo "Starting destruction process..."
echo ""

# Run the destruction playbook
if [ "$NO_PROMPT" = true ]; then
    ansible-playbook "${PROJECT_ROOT}/playbooks/destroy.yml" \
        -i "${PROJECT_ROOT}/inventory.ini" \
        --ask-become-pass \
        -e skip_confirmation=true \
        "${ANSIBLE_ARGS[@]}"
else
    ansible-playbook "${PROJECT_ROOT}/playbooks/destroy.yml" \
        -i "${PROJECT_ROOT}/inventory.ini" \
        --ask-become-pass "${ANSIBLE_ARGS[@]}"
fi

echo ""
echo "=========================================="
echo "  Destruction process completed!"
echo "=========================================="
echo ""
echo "If you want to reinstall, run:"
echo "  ./scripts/deploy.sh"
echo ""
