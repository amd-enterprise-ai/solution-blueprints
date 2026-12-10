#!/bin/bash
# Copyright © Advanced Micro Devices, Inc., or its affiliates.
#
# SPDX-License-Identifier: MIT

# Verify script for AIM Platform on K3S
# Checks installation status of all components

set -e

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
PROJECT_ROOT="$(cd "${SCRIPT_DIR}/.." && pwd)"

echo "=========================================="
echo "AIM Platform Verification"
echo "=========================================="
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

echo "Testing SSH connectivity to GPU nodes..."
if ! ansible gpu_nodes -i "${PROJECT_ROOT}/inventory.ini" -m ping --ask-become-pass; then
    echo "Error: Cannot connect to GPU nodes"
    exit 1
fi

# Change to project root
cd "${PROJECT_ROOT}"

echo ""
echo "Running verification checks..."
echo ""

# Run the verification playbook
ansible-playbook playbooks/verify.yml \
    -i inventory.ini \
    --ask-become-pass "$@"

echo ""
echo "=========================================="
echo "Verification Complete"
echo "=========================================="
echo ""
