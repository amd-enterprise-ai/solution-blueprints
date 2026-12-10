#!/bin/bash
# Copyright © Advanced Micro Devices, Inc., or its affiliates.
#
# SPDX-License-Identifier: MIT

# AIM Model Deployment Script
#
# Interactive menu-driven deployment of AI models on K3S.
# Supports two deployment methods:
#   - aim-engine: Recommended, auto-manages GPU allocation and caching
#   - kserve: Direct KServe deployment, full control over spec
#
# Usage:
#   Interactive:  ./deploy-models.sh
#   With args:    ./deploy-models.sh --method aim-engine --model openai-gpt-oss-20b

set -eo pipefail

# ─────────────────────────────────────────────────────────────────────────────
# Configuration
# ─────────────────────────────────────────────────────────────────────────────

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
PROJECT_ROOT="$(cd "${SCRIPT_DIR}/.." && pwd)"
EXAMPLES_DIR="${PROJECT_ROOT}/examples"
AIM_ENGINE_DIR="${EXAMPLES_DIR}/aim-engine-model-deployments"
KSERVE_DIR="${EXAMPLES_DIR}/kserve-model-deployments"
# Namespace per deployment method. Both the AIM Engine and the KServe examples live
# in "blueprints" (the infra playbooks create it with the hf-token and registry
# secrets). NAMESPACE is the active one and is set per method by use_namespace_for().
AIM_NAMESPACE="blueprints"
KSERVE_NAMESPACE="blueprints"
NAMESPACE="$AIM_NAMESPACE"
HF_SECRET_NAME="hf-token"

# Colors for output
RED='\033[0;31m'
GREEN='\033[0;32m'
YELLOW='\033[1;33m'
BLUE='\033[0;34m'
NC='\033[0m' # No Color

# ─────────────────────────────────────────────────────────────────────────────
# Helper Functions
# ─────────────────────────────────────────────────────────────────────────────

print_header() {
    echo ""
    echo -e "${BLUE}==========================================${NC}"
    echo -e "${BLUE}  $1${NC}"
    echo -e "${BLUE}==========================================${NC}"
    echo ""
}

print_success() {
    echo -e "${GREEN}✓ $1${NC}"
}

print_warning() {
    echo -e "${YELLOW}⚠ $1${NC}"
}

print_error() {
    echo -e "${RED}✗ $1${NC}"
}

print_info() {
    echo -e "  $1"
}

# Get list of available models from a directory
get_available_models() {
    local dir="$1"
    local models=()

    if [[ -d "$dir" ]]; then
        for file in "$dir"/*.yaml; do
            if [[ -f "$file" && "$(basename "$file")" != "model-cache-pvc.yaml" ]]; then
                local name=$(basename "$file" .yaml)
                models+=("$name")
            fi
        done
    fi

    echo "${models[@]}"
}

# Get model size from YAML comments (if present) or return "N/A"
get_model_info() {
    local file="$1"
    local size="N/A"
    local note=""

    # Try to extract size from comment
    if grep -q "70B\|70b" "$file" 2>/dev/null; then
        size="70B"
        note="[requires HF token]"
    elif grep -q "120B\|120b" "$file" 2>/dev/null; then
        size="120B"
    elif grep -q "32B\|32b" "$file" 2>/dev/null; then
        size="32B"
    elif grep -q "27B\|27b" "$file" 2>/dev/null; then
        size="27B"
    elif grep -q "24B\|24b" "$file" 2>/dev/null; then
        size="24B"
    elif grep -q "20B\|20b" "$file" 2>/dev/null; then
        size="20B"
    fi

    # Check if Llama (requires HF token)
    if grep -qi "llama" "$file" 2>/dev/null; then
        note="[requires HF token]"
    fi

    echo "$size|$note"
}

# Check kubectl access
check_kubectl() {
    if ! command -v kubectl &> /dev/null; then
        print_error "kubectl not found. Please install kubectl or ensure K3S is installed."
        exit 1
    fi

    if ! kubectl cluster-info &> /dev/null; then
        print_error "Cannot connect to Kubernetes cluster."
        print_info "Ensure KUBECONFIG is set or you're running on a K3S node."
        exit 1
    fi
}

# Point NAMESPACE at the namespace used by the given method (aim-engine|kserve)
use_namespace_for() {
    if [[ "$1" == "aim-engine" ]]; then
        NAMESPACE="$AIM_NAMESPACE"
    else
        NAMESPACE="$KSERVE_NAMESPACE"
    fi
}

# Check if HF token secret exists
check_hf_secret() {
    if kubectl get secret "$HF_SECRET_NAME" -n "$NAMESPACE" &>/dev/null; then
        return 0
    else
        return 1
    fi
}

# Create HF token secret
create_hf_secret() {
    echo ""
    print_warning "HuggingFace token secret not found in namespace '$NAMESPACE'."
    print_info "Some models (Llama, Gemma) require a HuggingFace token."
    echo ""
    read -rp "  Enter HF token (or press Enter to skip): " -s hf_token
    echo ""

    if [[ -n "$hf_token" ]]; then
        kubectl create secret generic "$HF_SECRET_NAME" \
            --from-literal=token="$hf_token" \
            -n "$NAMESPACE" &>/dev/null
        print_success "HuggingFace token secret created"
    else
        print_warning "Skipping HF token - gated models may fail to download"
    fi
}

# Create model cache PVC for KServe deployments
ensure_model_cache_pvc() {
    if kubectl get pvc model-cache -n "$NAMESPACE" &>/dev/null; then
        print_success "Model cache PVC exists"
        return 0
    fi

    local pvc_file="${KSERVE_DIR}/model-cache-pvc.yaml"
    if [[ -f "$pvc_file" ]]; then
        print_info "Creating model cache PVC..."
        kubectl apply -f "$pvc_file" &>/dev/null
        print_success "Model cache PVC created"
    else
        print_warning "model-cache-pvc.yaml not found - KServe deployments may fail"
    fi
}

# Wait for AIM Engine deployment to be ready
wait_for_aim_service() {
    local service_name="$1"
    local timeout=1800  # 30 minutes
    local elapsed=0
    local last_status=""

    echo ""
    print_info "Waiting for AIMService to be ready (timeout: 30 min)..."

    while (( elapsed < timeout )); do
        local status=$(kubectl get aimservice "$service_name" -n "$NAMESPACE" \
            -o jsonpath='{.status.status}' 2>/dev/null || echo "Pending")

        if [[ "$status" != "$last_status" ]]; then
            print_info "Status: $status"
            last_status="$status"
        fi

        case "$status" in
            Running)
                echo ""
                print_success "Model is running! (${elapsed}s)"
                return 0
                ;;
            Failed|Error)
                echo ""
                print_error "Deployment failed after ${elapsed}s"
                kubectl describe aimservice "$service_name" -n "$NAMESPACE" 2>/dev/null | tail -20
                return 1
                ;;
        esac

        sleep 10
        elapsed=$(( elapsed + 10 ))
    done

    print_error "Timeout waiting for deployment"
    return 1
}

# Wait for KServe InferenceService to be ready
wait_for_inference_service() {
    local service_name="$1"
    local timeout=1800  # 30 minutes
    local elapsed=0
    local last_status=""

    echo ""
    print_info "Waiting for InferenceService to be ready (timeout: 30 min)..."

    while (( elapsed < timeout )); do
        local ready=$(kubectl get inferenceservice "$service_name" -n "$NAMESPACE" \
            -o jsonpath='{.status.conditions[?(@.type=="Ready")].status}' 2>/dev/null || echo "Unknown")

        if [[ "$ready" != "$last_status" ]]; then
            print_info "Ready: $ready"
            last_status="$ready"
        fi

        if [[ "$ready" == "True" ]]; then
            echo ""
            print_success "Model is ready! (${elapsed}s)"
            return 0
        fi

        sleep 10
        elapsed=$(( elapsed + 10 ))
    done

    print_error "Timeout waiting for deployment"
    return 1
}

# Show deployment summary
show_summary() {
    local method="$1"
    local model="$2"

    use_namespace_for "$method"
    print_header "Deployment Complete!"

    echo "  Method:  $method"
    echo "  Model:   $model"
    echo ""

    # Get the actual predictor service name
    local predictor_svc
    if [[ "$method" == "aim-engine" ]]; then
        predictor_svc=$(kubectl get svc -n "$NAMESPACE" -o name 2>/dev/null | grep "${model}.*predictor" | head -1 | sed 's|service/||')
    else
        predictor_svc=$(kubectl get svc -n "$NAMESPACE" -o name 2>/dev/null | grep "${model}-predictor" | head -1 | sed 's|service/||')
    fi

    # KServe creates a Traefik Ingress per InferenceService; its host is the ISVC URL
    local isvc_url ingress_host
    if [[ "$method" == "aim-engine" ]]; then
        isvc_url=$(kubectl get inferenceservice -n "$NAMESPACE" -l "aim.eai.amd.com/service.name=${model}" \
            -o jsonpath='{.items[0].status.url}' 2>/dev/null || true)
    else
        isvc_url=$(kubectl get inferenceservice "$model" -n "$NAMESPACE" -o jsonpath='{.status.url}' 2>/dev/null || true)
    fi
    ingress_host="${isvc_url#*://}"

    if [[ -n "$ingress_host" ]]; then
        echo "  Ingress Host: $ingress_host"
        echo ""
        echo "  Access via Ingress (add to /etc/hosts: <node-ip> ${ingress_host}):"
        echo "    curl http://${ingress_host}/v1/models"
        echo "  Or without /etc/hosts:"
        echo "    curl -H 'Host: ${ingress_host}' http://<node-ip>/v1/models"
        echo ""
    fi

    if [[ -n "$predictor_svc" ]]; then
        echo "  Predictor Service: $predictor_svc"
        echo ""
        echo "  Access your model (localhost only):"
        echo "    kubectl port-forward -n $NAMESPACE svc/${predictor_svc} 8080:80"
        echo ""
        echo "  Access from external hosts:"
        echo "    kubectl port-forward -n $NAMESPACE --address 0.0.0.0 svc/${predictor_svc} 8080:80"
        echo ""
        echo "  Test:"
        echo "    curl http://localhost:8080/v1/models"
    else
        echo "  Service is starting up. Check with:"
        echo "    kubectl get svc -n $NAMESPACE | grep $model"
    fi
    echo ""
}

# ─────────────────────────────────────────────────────────────────────────────
# Main Menu Functions
# ─────────────────────────────────────────────────────────────────────────────

select_method() {
    echo "Select deployment method:"
    echo ""
    echo -e "  ${GREEN}1)${NC} aim-engine  - Recommended, auto-manages GPU/caching"
    echo -e "  ${BLUE}2)${NC} kserve      - Direct KServe, full control over spec"
    echo ""

    while true; do
        read -rp "  Method [1/2] (default: 1): " choice
        case "$choice" in
            ""|1|aim-engine)
                echo ""
                print_success "Selected: aim-engine"
                SELECTED_METHOD="aim-engine"
                return
                ;;
            2|kserve)
                echo ""
                print_success "Selected: kserve"
                SELECTED_METHOD="kserve"
                return
                ;;
            *)
                print_error "Invalid choice. Enter 1 or 2."
                ;;
        esac
    done
}

select_model() {
    local method="$1"
    local dir

    if [[ "$method" == "aim-engine" ]]; then
        dir="$AIM_ENGINE_DIR"
    else
        dir="$KSERVE_DIR"
    fi

    # Get available models into array
    local models=()
    if [[ -d "$dir" ]]; then
        for file in "$dir"/*.yaml; do
            if [[ -f "$file" && "$(basename "$file")" != "model-cache-pvc.yaml" && "$(basename "$file")" != "README.md" ]]; then
                models+=("$(basename "$file" .yaml)")
            fi
        done
    fi

    if [[ ${#models[@]} -eq 0 ]]; then
        print_error "No models found in $dir"
        exit 1
    fi

    echo ""
    echo "Available models ($method):"
    echo ""

    local i=1
    for model in "${models[@]}"; do
        local file="$dir/${model}.yaml"
        local info=$(get_model_info "$file")
        local size=$(echo "$info" | cut -d'|' -f1)
        local note=$(echo "$info" | cut -d'|' -f2)

        printf "  ${GREEN}%d)${NC} %-25s (%s) %s\n" "$i" "$model" "$size" "$note"
        ((i++))
    done

    echo ""

    while true; do
        read -rp "  Select model [1-${#models[@]}]: " choice

        if [[ "$choice" =~ ^[0-9]+$ ]] && (( choice >= 1 && choice <= ${#models[@]} )); then
            SELECTED_MODEL="${models[$((choice-1))]}"
            echo ""
            print_success "Selected: $SELECTED_MODEL"
            return
        else
            print_error "Invalid choice. Enter a number between 1 and ${#models[@]}."
        fi
    done
}

deploy_model() {
    local method="$1"
    local model="$2"
    local dir
    local yaml_file

    use_namespace_for "$method"

    if [[ "$method" == "aim-engine" ]]; then
        dir="$AIM_ENGINE_DIR"
    else
        dir="$KSERVE_DIR"
    fi

    yaml_file="$dir/${model}.yaml"

    if [[ ! -f "$yaml_file" ]]; then
        print_error "YAML file not found: $yaml_file"
        exit 1
    fi

    echo ""
    print_info "Deploying $model via $method..."
    print_info "Applying: $yaml_file"
    echo ""

    if kubectl apply -f "$yaml_file"; then
        print_success "Resources applied successfully"
    else
        print_error "Failed to apply resources"
        exit 1
    fi

    # Wait for deployment
    if [[ "$method" == "aim-engine" ]]; then
        wait_for_aim_service "$model"
    else
        wait_for_inference_service "$model"
    fi

    return $?
}

# ─────────────────────────────────────────────────────────────────────────────
# List deployed models
# ─────────────────────────────────────────────────────────────────────────────

list_deployments() {
    print_header "Current Deployments"

    echo "AIM Engine Services (namespace: $AIM_NAMESPACE):"
    kubectl get aimservice -n "$AIM_NAMESPACE" 2>/dev/null || echo "  (none)"
    echo ""

    echo "KServe InferenceServices (namespace: $KSERVE_NAMESPACE):"
    kubectl get inferenceservice -n "$KSERVE_NAMESPACE" 2>/dev/null || echo "  (none)"
    echo ""

    echo "GPU Allocation:"
    kubectl describe node 2>/dev/null | grep -A3 "Allocated resources:" | grep "amd.com/gpu" || echo "  (no GPU info)"
    echo ""
}

# ─────────────────────────────────────────────────────────────────────────────
# Delete model
# ─────────────────────────────────────────────────────────────────────────────

delete_model() {
    print_header "Delete Model Deployment"

    echo "Select deployment type to delete:"
    echo ""
    echo "  1) AIM Engine (AIMService)"
    echo "  2) KServe (InferenceService)"
    echo ""

    read -rp "  Type [1/2]: " type_choice

    local services=()
    local kind

    if [[ "$type_choice" == "1" ]]; then
        kind="aimservice"
        use_namespace_for "aim-engine"
        mapfile -t services < <(kubectl get aimservice -n "$NAMESPACE" -o jsonpath='{.items[*].metadata.name}' 2>/dev/null | tr ' ' '\n')
    else
        kind="inferenceservice"
        use_namespace_for "kserve"
        mapfile -t services < <(kubectl get inferenceservice -n "$NAMESPACE" -o jsonpath='{.items[*].metadata.name}' 2>/dev/null | tr ' ' '\n')
    fi

    if [[ ${#services[@]} -eq 0 || -z "${services[0]}" ]]; then
        print_warning "No deployments found"
        return
    fi

    echo ""
    echo "Available services:"
    local i=1
    for svc in "${services[@]}"; do
        echo "  $i) $svc"
        ((i++))
    done
    echo ""

    read -rp "  Select service to delete [1-${#services[@]}]: " del_choice

    if [[ "$del_choice" =~ ^[0-9]+$ ]] && (( del_choice >= 1 && del_choice <= ${#services[@]} )); then
        local to_delete="${services[$((del_choice-1))]}"

        read -rp "  Delete '$to_delete'? [y/N]: " confirm
        if [[ "$confirm" =~ ^[Yy]$ ]]; then
            kubectl delete "$kind" "$to_delete" -n "$NAMESPACE"

            # Also delete ServingRuntime if KServe
            if [[ "$kind" == "inferenceservice" ]]; then
                kubectl delete servingruntime "${to_delete}-runtime" -n "$NAMESPACE" 2>/dev/null || true
            fi

            # Also delete AIMClusterModel if AIM Engine
            if [[ "$kind" == "aimservice" ]]; then
                kubectl delete aimclustermodel "$to_delete" 2>/dev/null || true
            fi

            print_success "Deleted: $to_delete"
        else
            print_info "Cancelled"
        fi
    fi
}

# ─────────────────────────────────────────────────────────────────────────────
# Main
# ─────────────────────────────────────────────────────────────────────────────

main() {
    print_header "AIM Model Deployment"

    # Check prerequisites
    check_kubectl

    # Main menu
    echo "What would you like to do?"
    echo ""
    echo "  1) Deploy a new model"
    echo "  2) List current deployments"
    echo "  3) Delete a deployment"
    echo "  4) Exit"
    echo ""

    read -rp "  Choice [1-4]: " action

    case "$action" in
        1)
            # Select method (sets SELECTED_METHOD)
            select_method

            # Use the namespace for the chosen method, then check/create the
            # HF secret there (both methods use the blueprints namespace)
            use_namespace_for "$SELECTED_METHOD"
            if ! check_hf_secret; then
                create_hf_secret
            fi

            # For KServe, ensure PVC exists
            if [[ "$SELECTED_METHOD" == "kserve" ]]; then
                ensure_model_cache_pvc
            fi

            # Select model (sets SELECTED_MODEL)
            select_model "$SELECTED_METHOD"

            # Deploy
            if deploy_model "$SELECTED_METHOD" "$SELECTED_MODEL"; then
                show_summary "$SELECTED_METHOD" "$SELECTED_MODEL"
            fi
            ;;
        2)
            list_deployments
            ;;
        3)
            delete_model
            ;;
        4|"")
            echo "Goodbye!"
            exit 0
            ;;
        *)
            print_error "Invalid choice"
            exit 1
            ;;
    esac
}

# Run main
main "$@"
