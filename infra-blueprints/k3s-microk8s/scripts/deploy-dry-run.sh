#!/bin/bash
# Copyright © Advanced Micro Devices, Inc., or its affiliates.
#
# SPDX-License-Identifier: MIT

# Dry-run deployment script for AMD Enterprise AI Stack
# Shows what would be executed without making changes

set -e

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
PROJECT_ROOT="$(cd "${SCRIPT_DIR}/.." && pwd)"

echo "=========================================="
echo "AMD Enterprise AI Stack Deployment Script"
echo "=========================================="
echo "MODE: DRY RUN (no changes will be made)"
echo ""

# Check if Ansible is installed
if ! command -v ansible &> /dev/null; then
    echo "Error: Ansible is not installed"
    echo "Please install Ansible first:"
    echo "  Ubuntu/Debian: sudo apt install -y ansible"
    echo "  macOS: brew install ansible"
    echo "  RHEL/CentOS: sudo yum install -y ansible"
    exit 1
fi

# Check if inventory file is configured
if ! grep -q "^[0-9]" "${PROJECT_ROOT}/inventory.ini" 2>/dev/null && \
   ! grep -q "^localhost" "${PROJECT_ROOT}/inventory.ini" 2>/dev/null; then
    echo "Error: inventory.ini is not configured"
    echo "Please edit inventory.ini and add your GPU node (IP address or localhost)"
    echo "  cp inventory.ini.example inventory.ini"
    exit 1
fi

# Install Ansible collections (dry-run doesn't skip this as it's local)
echo "Installing Ansible collections..."
ansible-galaxy collection install -r "${PROJECT_ROOT}/requirements.yml"

# Test connectivity
echo ""
echo "Testing SSH connectivity to GPU nodes..."
if ! ansible gpu_nodes -i "${PROJECT_ROOT}/inventory.ini" -m ping --ask-become-pass; then
    echo "Error: Cannot connect to GPU nodes"
    echo "Please check your SSH configuration and inventory.ini"
    exit 1
fi

echo ""
echo "Connectivity test passed!"
echo ""

# Run the playbook in check mode
echo "Starting DRY RUN installation..."
echo "This will show what changes would be made without applying them"
echo ""

ansible-playbook "${PROJECT_ROOT}/site.yml" \
    -i "${PROJECT_ROOT}/inventory.ini" \
    --ask-become-pass --check --diff "$@"

echo ""
echo "=========================================="
echo "Dry Run Complete!"
echo "=========================================="
echo ""
echo "This was a DRY RUN - no changes were made to your server."
echo ""
echo "NOTE: Verification playbook (verify.yml) is skipped in dry-run mode"
echo "      because services don't exist in check mode."
echo ""
echo "To perform the actual deployment with verification, run:"
echo "  ./scripts/deploy.sh"
echo ""
echo "Review the output above to see what would change."
echo ""
