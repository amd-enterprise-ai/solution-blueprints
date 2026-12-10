#!/bin/bash
# Copyright © Advanced Micro Devices, Inc., or its affiliates.
#
# SPDX-License-Identifier: MIT

# Validate the Red Hat OpenShift AI stack and write reports to reports/:
#   cluster-status-*.{md,html}, ai-components-*.{md,html},
#   aim-deployment-*.{md,html}, stack-validation-*.{html,json}
#
# Usage:
#   ./scripts/validate-stack.sh
#   ./scripts/validate-stack.sh -e aim_namespace=my-project    (extra ansible options)
#
# Individual checks:
#   ansible-playbook playbooks/validate_cluster.yml
#   ansible-playbook playbooks/validate_ai_components.yml [--tags gpu|openshift-ai|...]
#   ansible-playbook playbooks/validate_aim_deployment.yml

set -euo pipefail

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
PROJECT_ROOT="$(cd "${SCRIPT_DIR}/.." && pwd)"

for tool in ansible-playbook oc jq; do
    command -v "$tool" &>/dev/null || { echo "Error: $tool is not installed or not on PATH"; exit 1; }
done
export KUBECONFIG="${KUBECONFIG:-$HOME/.kube/config}"
oc whoami &>/dev/null || { echo "Error: cannot reach the cluster with KUBECONFIG=$KUBECONFIG"; exit 1; }

cd "${PROJECT_ROOT}"
mkdir -p reports
ansible-playbook playbooks/validate_stack.yml "$@"

echo ""
echo "Reports in ${PROJECT_ROOT}/reports/:"
ls -1t reports/ | head -8 | sed 's/^/  /'
