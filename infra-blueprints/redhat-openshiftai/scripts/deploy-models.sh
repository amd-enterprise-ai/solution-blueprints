#!/bin/bash
# Copyright © Advanced Micro Devices, Inc., or its affiliates.
#
# SPDX-License-Identifier: MIT

# Deploy, list, test and delete AMD AIM models on Red Hat OpenShift AI.
#
# The models are the manifests in examples/model-deployments/ (a KServe
# ServingRuntime plus an InferenceService each). Models can also be deployed from
# the OpenShift AI dashboard with the AMD AIM serving runtime templates.
#
# Usage:
#   ./scripts/deploy-models.sh                 interactive menu
#   ./scripts/deploy-models.sh deploy <model>  deploy and wait until Ready
#   ./scripts/deploy-models.sh list            list deployed models and how they were deployed
#   ./scripts/deploy-models.sh test <model>    send /v1/models and a chat request
#   ./scripts/deploy-models.sh delete <model>  delete a model and its ServingRuntime
#
# Environment: NAMESPACE (default ai-workloads) and PVC_NAME (default
# ai-model-cache) select the project and model cache PVC; deploy writes both
# into the manifest before applying it. TIMEOUT: readiness wait in seconds.
#
# For deploy, <model> is a file name in examples/model-deployments/ without .yaml,
# for example google-gemma-4-26b. For test and delete it can also be the name of
# any deployed InferenceService, including models deployed from the OpenShift AI
# dashboard (templates). The interactive delete first asks for the source:
# OpenShift AI template (dashboard) or KServe manifest (CLI).

set -uo pipefail

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
PROJECT_ROOT="$(cd "${SCRIPT_DIR}/.." && pwd)"
MODELS_DIR="${PROJECT_ROOT}/examples/model-deployments"
NAMESPACE="${NAMESPACE:-ai-workloads}"
PVC_NAME="${PVC_NAME:-ai-model-cache}"
TIMEOUT="${TIMEOUT:-2700}"   # seconds; the first start downloads the model weights

RED='\033[0;31m'; GREEN='\033[0;32m'; YELLOW='\033[1;33m'; BLUE='\033[0;34m'; NC='\033[0m'
ok()   { echo -e "${GREEN}✓${NC} $*"; }
warn() { echo -e "${YELLOW}!${NC} $*"; }
err()  { echo -e "${RED}✗${NC} $*" >&2; }
info() { echo -e "${BLUE}→${NC} $*"; }

if [[ "${1:-}" == "-h" || "${1:-}" == "--help" ]]; then
    sed -n '/^# Usage:/,/^# OpenShift AI template (dashboard) or KServe manifest (CLI)\./p' "$0" | sed 's/^# \{0,1\}//'; exit 0
fi

for tool in oc jq curl; do
    command -v "$tool" &>/dev/null || { err "$tool is not installed or not on PATH"; exit 1; }
done
export KUBECONFIG="${KUBECONFIG:-$HOME/.kube/config}"
oc whoami &>/dev/null || { err "cannot reach the cluster with KUBECONFIG=$KUBECONFIG (oc login first)"; exit 1; }

models() { for f in "$MODELS_DIR"/*.yaml; do basename "$f" .yaml; done; }

# InferenceService name declared in a model manifest (the item of kind InferenceService)
isvc_name() {
    [[ -f "$MODELS_DIR/$1.yaml" ]] || return 1
    awk '/kind: InferenceService/ {f=1} f && /^ *name:/ {print $2; exit}' "$MODELS_DIR/$1.yaml"
}

model_file() {
    local f="$MODELS_DIR/$1.yaml"
    [[ -f "$f" ]] || { err "unknown model '$1'. Available: $(models | tr '\n' ' ')"; return 1; }
    echo "$f"
}

check_prereqs() {
    local okay=true
    if oc get pvc "$PVC_NAME" -n "$NAMESPACE" &>/dev/null; then
        ok "PVC $NAMESPACE/$PVC_NAME exists ($(oc get pvc "$PVC_NAME" -n "$NAMESPACE" -o jsonpath='{.status.phase}'))"
    else
        err "PVC $NAMESPACE/$PVC_NAME not found - run: ansible-playbook playbooks/04_setup_model_storage.yml"; okay=false
    fi
    if oc get secret hf-token -n "$NAMESPACE" &>/dev/null; then ok "secret hf-token exists"
    else warn "secret hf-token not found in $NAMESPACE (needed only for gated models) - set huggingface_token in vars/secrets.yml and run playbooks/03_setup_openshift_ai.yml"; fi
    local gpus
    gpus=$(oc get nodes -o json | jq '[.items[].status.allocatable["amd.com/gpu"] // "0" | tonumber] | add // 0')
    if [[ "$gpus" -gt 0 ]]; then ok "$gpus amd.com/gpu allocatable"; else err "no node advertises amd.com/gpu (AMD GPU driver not loaded)"; okay=false; fi
    $okay
}

wait_ready() {
    local name="$1" elapsed=0 last=""
    info "Waiting for InferenceService $name to be Ready (timeout ${TIMEOUT}s; the first start downloads the weights)"
    while (( elapsed < TIMEOUT )); do
        local ready reason
        ready=$(oc get inferenceservice "$name" -n "$NAMESPACE" -o jsonpath='{.status.conditions[?(@.type=="Ready")].status}' 2>/dev/null)
        [[ "$ready" == "True" ]] && { ok "$name is Ready ($((elapsed / 60)) min)"; return 0; }
        reason=$(oc get pods -n "$NAMESPACE" -l serving.kserve.io/inferenceservice="$name" \
            -o jsonpath='{.items[0].status.phase}{" "}{.items[0].status.containerStatuses[0].state.waiting.reason}' 2>/dev/null)
        [[ "$reason" != "$last" ]] && { echo "    pod: ${reason:-not created yet}"; last="$reason"; }
        sleep 15; elapsed=$((elapsed + 15))
    done
    err "$name did not become Ready within ${TIMEOUT}s"
    echo "    oc describe inferenceservice $name -n $NAMESPACE"
    echo "    oc logs -n $NAMESPACE -l serving.kserve.io/inferenceservice=$name -c kserve-container --tail=50"
    return 1
}

url_of() { oc get inferenceservice "$1" -n "$NAMESPACE" -o jsonpath='{.status.url}' 2>/dev/null; }

do_deploy() {
    local f name; f=$(model_file "$1") || return 1; name=$(isvc_name "$1")
    echo ""; info "Checking prerequisites"; check_prereqs || return 1
    echo ""; info "Deploying $1 into $NAMESPACE"
    # The manifests declare namespace ai-workloads and PVC ai-model-cache. Render
    # them with $NAMESPACE and $PVC_NAME (the values the checks above and the
    # readiness wait use); 'oc apply -n' alone would conflict with the explicit
    # namespaces in the file.
    oc create --dry-run=client -f "$f" -o json \
        | jq --arg ns "$NAMESPACE" --arg pvc "$PVC_NAME" '
            def render:
              .metadata.namespace = $ns
              | (.spec.volumes[]?.persistentVolumeClaim | select(. != null) | .claimName) = $pvc
              | (.spec.predictor.model | select(. != null and (.storageUri // "" | startswith("pvc://")))
                 | .storageUri) |= sub("^pvc://[^/]+"; "pvc://" + $pvc);
            if .kind == "List" then .items[] |= render else render end' \
        | oc apply -f - || return 1
    wait_ready "$name" || return 1
    echo ""; echo "  Endpoint: $(url_of "$name")"
    echo "  Test:     ./scripts/deploy-models.sh test $1"
}

# Deployed models in $NAMESPACE, one line each:
#   <source> <inferenceservice> <servingruntime> <ready> <gpus>
# source: "template" = deployed from the OpenShift AI dashboard with a serving
# runtime template (the dashboard copies the template name onto the
# ServingRuntime as opendatahub.io/template-name); "kserve" = applied directly as
# KServe manifests (examples/model-deployments/, or any other oc apply).
deployed_models() {
    local isvcs runtimes
    isvcs=$(oc get inferenceservice -n "$NAMESPACE" -o json 2>/dev/null) || { echo ""; return; }
    runtimes=$(oc get servingruntime -n "$NAMESPACE" -o json 2>/dev/null || echo '{"items":[]}')
    jq -r --argjson rt "$runtimes" '
        ($rt.items | map({key: .metadata.name, value: (.metadata.annotations["opendatahub.io/template-name"] // "")}) | from_entries) as $tpl
        | .items[]
        | (.spec.predictor.model.runtime // "-") as $r
        | [ (if ($tpl[$r] // "") != "" then "template" else "kserve" end),
            .metadata.name, $r,
            ((.status.conditions // []) | map(select(.type == "Ready")) | (.[0].status // "Unknown")),
            (.spec.predictor.model.resources.limits["amd.com/gpu"] // .spec.predictor.model.resources.requests["amd.com/gpu"] // "0") ]
        | @tsv' <<<"$isvcs"
}

source_label() { [[ "$1" == "template" ]] && echo "OpenShift AI template (dashboard)" || echo "KServe manifest (CLI)"; }

print_header() {
    echo ""
    echo -e "${BLUE}==========================================${NC}"
    echo -e "${BLUE}  $1${NC}"
    echo -e "${BLUE}==========================================${NC}"
    echo ""
}

# Same layout as the k3s-microk8s deploy-models.sh: one oc table per deployment source
do_list() {
    local rows names
    rows=$(deployed_models)
    print_header "Current Deployments"

    echo "OpenShift AI template deployments - dashboard (namespace: $NAMESPACE):"
    names=$(awk -F'\t' '$1 == "template" {print $2}' <<<"$rows" | tr '\n' ' ')
    if [[ -n "${names// /}" ]]; then oc get inferenceservice $names -n "$NAMESPACE"; else echo "  (none)"; fi
    echo ""

    echo "KServe manifest deployments - CLI (namespace: $NAMESPACE):"
    names=$(awk -F'\t' '$1 == "kserve" {print $2}' <<<"$rows" | tr '\n' ' ')
    if [[ -n "${names// /}" ]]; then oc get inferenceservice $names -n "$NAMESPACE"; else echo "  (none)"; fi
    echo ""

    echo "GPU Allocation:"
    local node alloc
    for node in $(oc get nodes -o jsonpath='{.items[*].metadata.name}'); do
        alloc=$(oc describe node "$node" 2>/dev/null | sed -n '/^Allocated resources:/,/^Events:/p' | awk '$1 == "amd.com/gpu" {print $2}')
        echo "  $node: ${alloc:-0} of $(oc get node "$node" -o jsonpath='{.status.allocatable.amd\.com/gpu}' 2>/dev/null || echo 0) amd.com/gpu allocated"
    done
    echo ""
}

# Accept an InferenceService name in $NAMESPACE, or an example model name
# (file name in examples/model-deployments/ without .yaml)
resolve_isvc() {
    if oc get inferenceservice "$1" -n "$NAMESPACE" &>/dev/null; then echo "$1"; return 0; fi
    local n; n=$(isvc_name "$1" 2>/dev/null)
    if [[ -n "$n" ]] && oc get inferenceservice "$n" -n "$NAMESPACE" &>/dev/null; then echo "$n"; return 0; fi
    err "no deployed model '$1' in $NAMESPACE. Deployed: $(deployed_models | cut -f2 | tr '\n' ' ')"
    return 1
}

do_test() {
    local name url model reply; name=$(resolve_isvc "$1") || return 1
    url=$(url_of "$name"); [[ -n "$url" ]] || { err "$name has no URL (is it Ready, and exposed with networking.kserve.io/visibility=exposed?)"; return 1; }
    info "GET $url/v1/models"
    model=$(curl -sk -m 60 "$url/v1/models" | jq -r '.data[0].id // empty')
    [[ -n "$model" ]] || { err "no model returned by $url/v1/models"; return 1; }
    ok "model: $model"
    info "POST $url/v1/chat/completions"
    reply=$(curl -sk -m 180 "$url/v1/chat/completions" -H 'Content-Type: application/json' \
        -d "$(jq -n --arg m "$model" '{model: $m, messages: [{role: "user", content: "What is the future of AI? Answer in one sentence."}], max_tokens: 600}')" \
        | jq -r '.choices[0].message.content // empty')
    [[ -n "$reply" ]] || { err "empty completion"; return 1; }
    ok "response: $reply"
}

# Delete an InferenceService and its ServingRuntime (unless another
# InferenceService still uses that runtime), then wait until the model pods are
# gone so the GPU is free again. The model cache PVC is kept.
do_delete() {
    local name rt others
    name=$(resolve_isvc "$1") || return 1
    rt=$(oc get inferenceservice "$name" -n "$NAMESPACE" -o jsonpath='{.spec.predictor.model.runtime}')
    info "Deleting InferenceService $name"
    oc delete inferenceservice "$name" -n "$NAMESPACE" --wait=true --timeout=300s || return 1
    if [[ -n "$rt" ]]; then
        others=$(oc get inferenceservice -n "$NAMESPACE" -o json \
            | jq -r --arg r "$rt" '[.items[] | select(.spec.predictor.model.runtime == $r)] | length')
        if [[ "$others" == "0" ]]; then
            info "Deleting ServingRuntime $rt"
            oc delete servingruntime "$rt" -n "$NAMESPACE" --ignore-not-found --timeout=120s
        else
            warn "ServingRuntime $rt is still used by $others other model(s) - kept"
        fi
    fi
    info "Waiting for the model pods to terminate"
    local i
    for i in $(seq 1 40); do
        [[ -z "$(oc get pods -n "$NAMESPACE" -l serving.kserve.io/inferenceservice="$name" -o name 2>/dev/null)" ]] && { ok "$name deleted, GPU released"; return 0; }
        sleep 5
    done
    warn "pods of $name are still terminating: oc get pods -n $NAMESPACE -l serving.kserve.io/inferenceservice=$name"
}

# Interactive delete: choose the deployment source, then the model
delete_menu() {
    local rows src choice list=() i=1 n name
    rows=$(deployed_models)
    [[ -n "$rows" ]] || { echo ""; echo "  No models deployed in $NAMESPACE"; return 0; }
    echo ""
    echo "  Delete a model deployed with:"
    echo "    1) OpenShift AI template (dashboard)   [$(grep -c '^template' <<<"$rows")]"
    echo "    2) KServe manifest (CLI)               [$(grep -c '^kserve' <<<"$rows")]"
    read -rp "  Source [1-2]: " choice
    case "$choice" in 1) src=template ;; 2) src=kserve ;; *) err "invalid choice"; return 1 ;; esac
    while IFS=$'\t' read -r s nm rt ready gpus; do
        [[ "$s" == "$src" ]] && list+=("$nm"$'\t'"$rt"$'\t'"$ready"$'\t'"$gpus")
    done <<<"$rows"
    (( ${#list[@]} > 0 )) || { echo "  No models deployed from $(source_label "$src")"; return 0; }
    echo ""
    printf "     %-24s %-28s %-7s %s\n" "INFERENCESERVICE" "SERVINGRUNTIME" "READY" "GPUS"
    for row in "${list[@]}"; do
        IFS=$'\t' read -r nm rt ready gpus <<<"$row"
        printf "  %d) %-24s %-28s %-7s %s\n" "$i" "$nm" "$rt" "$ready" "$gpus"; i=$((i + 1))
    done
    read -rp "  Select model to delete [1-${#list[@]}]: " n
    [[ "$n" =~ ^[0-9]+$ ]] && (( n >= 1 && n <= ${#list[@]} )) || { err "invalid choice"; return 1; }
    name=$(cut -f1 <<<"${list[$((n - 1))]}")
    read -rp "  Delete $name and its ServingRuntime? The model cache PVC is kept. (y/N) " yn
    [[ "$yn" =~ ^[Yy]$ ]] || { echo "  Cancelled."; return 0; }
    do_delete "$name"
}

# Example models (for deploy)
pick_model() {
    local list=($(models)) i=1
    echo "" >&2
    for m in "${list[@]}"; do printf "  %d) %s\n" "$i" "$m" >&2; i=$((i + 1)); done
    read -rp "  Select model [1-${#list[@]}]: " n
    [[ "$n" =~ ^[0-9]+$ ]] && (( n >= 1 && n <= ${#list[@]} )) || { err "invalid choice"; return 1; }
    echo "${list[$((n - 1))]}"
}

# Deployed models (for test)
pick_deployed() {
    local names=($(deployed_models | cut -f2)) i=1
    (( ${#names[@]} > 0 )) || { err "no models deployed in $NAMESPACE"; return 1; }
    echo "" >&2
    for m in "${names[@]}"; do printf "  %d) %s\n" "$i" "$m" >&2; i=$((i + 1)); done
    read -rp "  Select model [1-${#names[@]}]: " n
    [[ "$n" =~ ^[0-9]+$ ]] && (( n >= 1 && n <= ${#names[@]} )) || { err "invalid choice"; return 1; }
    echo "${names[$((n - 1))]}"
}

menu() {
    while true; do
        echo ""
        echo "=========================================="
        echo "  AMD AIM models on OpenShift AI ($NAMESPACE)"
        echo "=========================================="
        echo "  1) Deploy a model"
        echo "  2) List deployed models"
        echo "  3) Test a model"
        echo "  4) Delete a model"
        echo "  5) Exit"
        read -rp "  Choice [1-5]: " c
        case "$c" in
            1) m=$(pick_model) && do_deploy "$m" ;;
            2) do_list ;;
            3) m=$(pick_deployed) && do_test "$m" ;;
            4) delete_menu ;;
            5) exit 0 ;;
            *) err "invalid choice" ;;
        esac
    done
}

case "${1:-}" in
    "")     menu ;;
    deploy) [[ -n "${2:-}" ]] || { err "usage: $0 deploy <model>"; exit 1; }; do_deploy "$2" ;;
    list)   do_list ;;
    test)   [[ -n "${2:-}" ]] || { err "usage: $0 test <model>"; exit 1; }; do_test "$2" ;;
    delete) [[ -n "${2:-}" ]] || { err "usage: $0 delete <model>"; exit 1; }; do_delete "$2" ;;
    -h|--help) sed -n '/^# Usage:/,/^# OpenShift AI template (dashboard) or KServe manifest (CLI)\./p' "$0" | sed 's/^# \{0,1\}//' ;;
    *) err "unknown command '$1' (deploy, list, test, delete)"; exit 1 ;;
esac
