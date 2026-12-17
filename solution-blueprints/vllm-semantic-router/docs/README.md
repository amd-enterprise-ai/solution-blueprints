<!--
Copyright © Advanced Micro Devices, Inc., or its affiliates.

SPDX-License-Identifier: MIT
-->

# vLLM Semantic Router

## Overview

![vLLm Semantic Router UI](./vllm-semantic-router-blueprint-ui.png)
*This screenshot shows a portion of the user interface as rendered by vLLM Semantic Router.*

Routing is a practical way to match each prompt to a model that fits it. Everyday
questions can stay on the general model, while harder or more specialized prompts
go to a larger one, all through one OpenAI-compatible endpoint.

> **Note:** This Solution Blueprint deploys a **demo** version of the
> [vLLM Semantic Router](https://vllm-sr.ai/). The router includes many more features and
> benefits than this deployment turns on. For the full feature set, customization options,
> and guidance on productionizing a deployment, see the
> [vLLM Semantic Router product page](https://vllm-sr.ai/),
> [GitHub repository](https://github.com/vllm-project/semantic-router) or for another deployment method, the [AMD Enterprise AI documentation](https://enterprise-ai.docs.amd.com/en/latest/platform-infrastructure/advanced-topics/semantic-router.html#semantic-routing-with-vllm-semantic-router).

This demo deployment uses the router's **standalone** mode: the router serves the
OpenAI-compatible API itself and forwards each request to the selected model tier. The
router's **extproc** mode, where it runs as an external processor behind Envoy AI Gateway,
is not part of this blueprint. It is available in the official
[vLLM Semantic Router](https://github.com/vllm-project/semantic-router).

AMD Solution Blueprints are packaged as [Helm charts](https://helm.sh/) for deployment on
a Kubernetes cluster. For development or further exploration, the source code is available
in the [Solution Blueprints GitHub repository](https://github.com/amd-enterprise-ai/solution-blueprints/tree/main/solution-blueprints/vllm-semantic-router).

## Architecture

<picture>
  <source media="(prefers-color-scheme: light)" srcset="architecture-diagram-light-scheme.png">
  <source media="(prefers-color-scheme: dark)" srcset="architecture-diagram-dark-scheme.png">
  <img alt="vLLM Semantic Router routes each request to one of three AIM LLM tiers: General, Medium, or Large. A Router Dashboard manages the router." src="architecture-diagram-light-scheme.png">
</picture>

The blueprint integrates **vLLM Semantic Router** with three **AMD Inference Microservices (AIMs)** LLM services. The chosen AIMs are examples only, feel free to change them or moved them around.

| Component | Role |
|---|---|
| **vLLM Semantic Router** | Serves the OpenAI-compatible API on port 8899, classifies each prompt, and forwards the request to the selected tier |
| **Router Dashboard** | Web UI for editing routing policies, monitoring decisions, and replaying requests live |
| **General AIM** | Tier for everyday queries, small talk and catch-all (default: Gemma 4 12B IT) |
| **Medium AIM** | Mid-tier for business, history, law, economics, math, physics, and easy computer science questions (default: Gemma 4 26B A4B IT) |
| **Large AIM** | Large tier for prompts rated hard (any domain) and medium computer science (default: GPT-OSS 120B) |

Each model tier can be replaced with any OpenAI-compatible endpoint via `existingService`; see
[Using External (Existing) AIM Services](./DEPLOYMENT.md#using-external-existing-aim-services).

### Request flow

1. A client sends an OpenAI-compatible request to the router.
2. The router classifies the prompt and picks a routing decision.
3. The router forwards the request to the model tier that decision names.

### Key Features

This blueprint ships with prepacked complexity and domain routing examples:

- **Complexity routing**: prompts rated hard go to the large tier, in any domain
  (for example a hard law or business question).
- **Domain routing**: medium computer science prompts go to the large tier; easy computer
  science prompts and (non-hard) business, history, law, economics, math, and physics questions
  go to the medium tier with reasoning enabled. Everyday conversation, small talk,
  and everything else goes to the general tier.

The chosen models are examples, feel free to change them.

## Getting Started

This is a quick start guide for the default standalone deployment. The default deployment is a scaled-down version with limited requirements. See the [deployment guide](./DEPLOYMENT.md#advanced-deployment) for the advanced deployment.

### Prerequisites

#### System Requirements

This blueprint can be deployed on **AMD Instinct** (default). The blueprint requires the following cluster resources by default:

| Resource | Requests | Limits |
|---|---|---|
| GPUs | 3 (1 per LLM tier) | 3 |
| CPU | 13.1 cores | 14.5 cores |
| RAM | ~195 GiB | ~199.5 GiB |
| Storage | ~479 GiB (model weight volumes plus router and dashboard volumes) | — |

Each tier set to `existingService` is not deployed and needs none of its share. When all
three tiers use `existingService`, the chart needs no GPUs, 1.1 cores and ~3.1 GiB RAM
requested (2.5 cores and 7.5 GiB limits), and about 31 GiB of storage.

The Kubernetes cluster requires a usable StorageClass. The default is `mlstorage`; see the [Storage configuration](./DEPLOYMENT.md#storage) section for details and override instructions.

#### Tools

- [kubectl](https://kubernetes.io/docs/tasks/tools/): installed and configured for the cluster
- [Helm](https://helm.sh/docs/intro/install/) 3.16 – 4.2.0

### Deployment

```bash
name="my-deployment"
namespace="my-namespace"

# Create the namespace.
kubectl create namespace $namespace --dry-run=client -o yaml | kubectl apply -f -

# Dashboard admin account (required to sign in to the dashboard).
# The dashboard requires an email address and a password of at least 9 characters.
kubectl create secret generic $name-dashboard-admin \
  --from-literal=DASHBOARD_ADMIN_EMAIL=admin@example.com \
  --from-literal=DASHBOARD_ADMIN_PASSWORD=<password-at-least-9-chars> \
  -n $namespace

# Dashboard JWT signing secret. Without it, a new random key is generated on every
# dashboard start and users must sign in again after each restart.
kubectl create secret generic $name-dashboard-jwt \
  --from-literal=jwt-secret=$(openssl rand -hex 32) \
  -n $namespace

# Dashboard management token. Without it, every deploy generates a new token and the
# dashboard can lose access to the router.
kubectl create secret generic $name-dashboard-management \
  --from-literal=token=$(openssl rand -hex 32) \
  -n $namespace

# Deploy.
helm template $name oci://registry-1.docker.io/amdenterpriseai/aimsb-vllm-semantic-router \
  --set "semantic-router.dashboard.envFrom[0].secretRef.name=$name-dashboard-admin" \
  --set "semantic-router.dashboard.jwtSecret.existingSecret=$name-dashboard-jwt" \
  --set "semantic-router.dashboard.managementApi.existingSecret=$name-dashboard-management" \
  -n $namespace | kubectl apply -n $namespace -f -
```

> **Note:** By default the router configuration is not visible in the dashboard UI. Enabling it
> requires ServiceAccounts and RBAC so the dashboard can read the router ConfigMap.

| Permission | Scope | Enable | Notes |
|---|---|---|---|
| `ServiceAccount` create | namespace | `--set semantic-router.serviceAccount.create=true` | Two ServiceAccounts (router and dashboard), required with RBAC. |
| `Role`, `RoleBinding` create | namespace | `--set semantic-router.rbac.create=true` | Lets the dashboard read the router ConfigMap. Needs `--set semantic-router.serviceAccount.create=true`. |

See [Enabling RBAC](./DEPLOYMENT.md#enabling-rbac) for more information.

> **Note:** The dashboard is read-only by default. To save changes in it, see
> [Enabling Dashboard Saving](./DEPLOYMENT.md#enabling-dashboard-saving).

### Verify Deployment

```bash
kubectl get pods -n $namespace
```

Wait until all pods report `Running` and `Ready`.

### Connect to the Dashboard

Port-forward the dashboard Service:

```bash
kubectl port-forward svc/$name-semantic-router-dashboard 8700:8700 -n $namespace
```

Open <http://localhost:8700> and sign in with the email and password from the
`dashboard-admin` Secret.

To reach the dashboard through an HTTPRoute instead, deploy with `http_route.enabled=true`;
see [Opening the Dashboard](./DEPLOYMENT.md#opening-the-dashboard).

### Send a Request

Port-forward the router Service and list the models it serves:

```bash
kubectl port-forward svc/$name-semantic-router 8899:8899 -n $namespace

curl http://localhost:8899/v1/models
```

Send a chat completion with the model `vllm-sr/auto`, the router's default entrypoint,
so the router picks the tier:

```bash
curl -i http://localhost:8899/v1/chat/completions \
  -H "Content-Type: application/json" \
  -d '{"model": "vllm-sr/auto", "messages": [{"role": "user", "content": "Hello!"}]}'
```

The `X-Vsr-Selected-Decision` and `X-Vsr-Selected-Model` response headers name the
routing decision and the model the router selected.

### Clean Up

Remove all deployed resources with the same template command, using `kubectl delete`
instead of `kubectl apply`, and delete the Secrets created above:

```bash
helm template $name oci://registry-1.docker.io/amdenterpriseai/aimsb-vllm-semantic-router \
  --set "semantic-router.dashboard.envFrom[0].secretRef.name=$name-dashboard-admin" \
  --set "semantic-router.dashboard.jwtSecret.existingSecret=$name-dashboard-jwt" \
  --set "semantic-router.dashboard.managementApi.existingSecret=$name-dashboard-management" \
  -n $namespace | kubectl delete -n $namespace -f -

kubectl delete secret $name-dashboard-admin $name-dashboard-jwt $name-dashboard-management -n $namespace
```

## Third-Party Components

| Component | License |
|---|---|
| vLLM Semantic Router (router and dashboard images) | Apache-2.0 |
| Python (config-sync image) | PSF-2.0 |
| Envoy Gateway, including the gateway-helm chart | Apache-2.0 |
| Kubernetes Gateway API | Apache-2.0 |
| vLLM | Apache-2.0 |
| Gemma 4 12B IT model weights (general AIM) | [Apache-2.0](https://huggingface.co/google/gemma-4-12B-it) |
| Gemma 4 26B A4B IT model weights (medium AIM) | [Apache-2.0](https://huggingface.co/google/gemma-4-26B-A4B-it) |
| gpt-oss-120b model weights (large AIM) | [Apache-2.0](https://huggingface.co/openai/gpt-oss-120b) |

## Terms of Use

AMD Solution Blueprints are released under the [MIT License](https://opensource.org/license/mit), which governs the parts of the software and materials created by AMD. Third-party software and materials used within the Solution Blueprint are governed by their respective licenses.
