<!--
Copyright © Advanced Micro Devices, Inc., or its affiliates.

SPDX-License-Identifier: MIT
-->

# Cofolding Agent Deployment Guide

Solution Blueprints are provided as Helm Charts. The recommended approach to deploy them is to pipe the output of `helm template` to `kubectl apply -f -`.
We don't recommend `helm install`, which by default uses a Secret to keep track of the related resources.
This does not work well with Enterprise clusters that often have limitations on the kinds of resources that
regular users are allowed to create.

This blueprint is designed to run on **AMD Instinct** GPUs.

> **Helm note**: Built and tested on Helm 3.17 or higher. On Helm v4, if the piped `kubectl apply` is rejected, run `helm pull oci://registry-1.docker.io/amdenterpriseai/aimsb-cofolding-agent --untar` first and template the local `./aimsb-cofolding-agent` directory instead.

This blueprint ships a web user interface — a chat beside a 3D structure viewer — and keeps the terminal agent as well. The web interface is on by default (`ui.enabled`); set it to `false` for a terminal-only deployment. See [Connecting](#connecting).

## Prerequisites

- [kubectl](https://kubernetes.io/docs/tasks/tools/) configured to communicate with the cluster, and [Helm](https://helm.sh/docs/intro/install/) 3.17 or higher.
- **A storage class for the volumes.** The chart uses the default StorageClass of the cluster. The shared volume is `ReadWriteMany`, which a multi-node cluster needs. On a single-node cluster, you can use `ReadWriteOnce` instead. See [Storage](#storage).
- **Three AMD Instinct GPUs**: one for the agent (REINVENT4 reinforcement learning), one for the Boltz2 AIM, one for the AIM LLM. You can drop to two by pointing the chart at an LLM that already runs in the cluster with `llm.existingService`.
- **The `pods/exec` permission on the namespace**, for terminal sessions and for the troubleshooting steps in this guide. The web interface does not need it, so with `ui.enabled` you can deploy and use the blueprint without it.
- Outbound internet access at the first start. The Boltz2 AIM downloads about 8 GB of model files at its first start.

## Default Deployment

To deploy the blueprint, run the following command:

```bash
name="my-deployment"
namespace="my-namespace"
helm template $name oci://registry-1.docker.io/amdenterpriseai/aimsb-cofolding-agent \
  | kubectl apply -f - -n $namespace
```

Check the result with `kubectl get pods -n $namespace`. The agent pod becomes `Ready` only after every enabled scoring service answers `GET /health`, so it is the last pod to come up. The Boltz-2 pod is `Ready` only after the Boltz2 AIM has loaded its model. See [Boltz2 AIM image](#boltz2-aim-image).

Useful values for a first run:

| Value | Default | Effect |
|---|---|---|
| `reinvent.batchSize` | `16` | Molecules generated per reinforcement-learning step. This is the main cost knob: every molecule in a step is cofolded by Boltz-2. |
| `agent.multiAgent` | `true` | Runs the Driver and the read-only Reviewer. Set to `false` for a single agent. |
| `agent.model` | `google/gemma-4-31B-it` | Model name sent to the LLM endpoint. Change it together with the AIM image. See [Default AIM image and GPU compatibility](#default-aim-image-and-gpu-compatibility). |
| `jobs.maxConcurrentJobs` | `2` | Reinforcement-learning jobs that may run at the same time. |
| `logging.level` | `info` | One of `debug`, `info`, `warning`, `error`, `critical`. |

The ADMET predictor and the RetroDMTA predictor are disabled by default. AMD does not publish images for them. To build and deploy them, see [Optional private scorers](./ADVANCED.md#optional-private-scorers).

## Using an existing deployment or external LLM

By default, any required AIMs are deployed by the Helm chart. If you already have a compatible AIM deployed, you can use that instead and reuse resources.

To use an existing deployment or external LLM, set the value `llm.existingService` to that endpoint. Then, any other values you pass in the `llm` mapping are simply ignored, and your existing service is used instead. You should use the Kubernetes Service name, or if the service is in a different namespace, you can use the long form `<SERVICENAME>.<NAMESPACE>.svc.cluster.local:<SERVICEPORT>`. If needed, you can pass a whole URL.

Full example command:

```bash
name="my-deployment"
namespace="my-namespace"
servicename="aim-llm-my-model-123456"
helm template $name oci://registry-1.docker.io/amdenterpriseai/aimsb-cofolding-agent \
  --set llm.existingService=$servicename \
  | kubectl apply -f - -n $namespace
```

The agent always talks to an OpenAI-compatible endpoint (`agent.backend: openai`). The chart derives `REINVENT4_AGENT_BASE_URL` from the same `llm` values, so you do not configure the endpoint twice.

### API Key Configuration for External LLM

When the LLM service needs authentication, set the API key in `llm.apiKey`. The agent sends it as a Bearer token to the LLM endpoint. You set the key in one place only.

Example command:

```bash
name="my-deployment"
namespace="my-namespace"
api_url="https://llm-api.example.com"
api_key="<YOUR_API_KEY>"

helm template $name oci://registry-1.docker.io/amdenterpriseai/aimsb-cofolding-agent \
  --set llm.existingService=$api_url \
  --set llm.apiKey=$api_key \
  | kubectl apply -f - -n $namespace
```

When you set a plain key, the chart creates a Secret named `aimsb-cofolding-agent-<name>-llm`. The Secret has the key `api-key`. The agent reads the key from this Secret. A Secret reference is better in production. See the next section.

If you set no key, the agent sends the placeholder `not-required`.

The agent uses the first of these values that is set:

1. `agent.apiKeySecretRef`
2. `agent.apiKey`
3. `llm.apiKeySecretRef`
4. `llm.apiKey`

Set `agent.apiKey` or `agent.apiKeySecretRef` only when the agent needs a different key from the LLM service. This is rare.

### Using Kubernetes Secrets for API Key

For better security, store the API key in a Kubernetes Secret and refer to it. The key then does not enter the rendered manifests:

```bash
name="my-deployment"
namespace="my-namespace"
secretname="my-secretname"
api_url="https://llm-api.example.com"

# Create the secret
kubectl create secret generic $secretname -n $namespace \
  --from-literal=api-key="<YOUR_API_KEY>"

# Deploy with secret reference
helm template $name oci://registry-1.docker.io/amdenterpriseai/aimsb-cofolding-agent \
  --set llm.existingService=$api_url \
  --set llm.apiKeySecretRef.name=$secretname \
  --set llm.apiKeySecretRef.key=api-key \
  | kubectl apply -f - -n $namespace
```

When a Secret reference is set, the chart creates no Secret of its own for the key.

## Default AIM image and GPU compatibility

By default, the chart deploys this AIM on one GPU:

- `llm.image=docker.io/amdenterpriseai/aim-google-gemma-4-31b-it:0.13.0-preview`

To choose a different AIM image or model, set `llm.image` and `agent.model` together. For the rules, an example, the LLM engine arguments and GPU notes, see [Default AIM image and GPU compatibility](./ADVANCED.md#default-aim-image-and-gpu-compatibility).

### Boltz2 AIM image

The `boltz` pod has two containers:

- `aim` runs the Boltz2 AIM image. It uses 1 GPU, 64 GiB of memory and 8 CPU cores. It serves the Boltz-2 model on port 8000 inside the pod.
- `boltz` is the adapter that this blueprint builds. It serves `POST /score` and `GET /health` on port 8080. It sends one molecule at a time to the AIM and writes the predictions to `/shared`. It uses no GPU.

The default image is in the value `boltz.aim.image`. It is a public preview image. To use another tag, set `boltz.aim.image` to the full image reference.

```bash
helm template $name oci://registry-1.docker.io/amdenterpriseai/aimsb-cofolding-agent \
  --set boltz.aim.image=docker.io/amdenterpriseai/aim-instinct-model-mit-boltz2:<tag> \
  | kubectl apply -f - -n $namespace
```

For the startup time, the logs and notes on GPU models, see [Boltz2 AIM image](./ADVANCED.md#boltz2-aim-image) in the advanced guide.

## Storage

The chart creates three PersistentVolumeClaims.

| Claim | Default size | Access mode | Mounted by | Holds |
|---|---|---|---|---|
| `aimsb-cofolding-agent-<name>-shared` | 200 GiB | `ReadWriteMany` (default) or `ReadWriteOnce` | every component | Predicted structures, ligand poses, batch files, and the MSA cache at `/shared/msa_cache` |
| `aimsb-cofolding-agent-<name>-agent-state` | 100 GiB | `ReadWriteOnce` | agent only | Therapeutic Target Profiles, job working directories, logs, TensorBoard runs and session transcripts |
| `aimsb-cofolding-agent-<name>-boltz-cache` | 50 GiB | `ReadWriteOnce` | Boltz2 AIM only | Boltz-2 model files, at `/cache` in the `aim` container |

The agent and the scoring services are separate Deployments. All of them mount the shared claim at the same time. It is the only channel between the components: the Boltz-2 adapter writes a predicted complex to `/shared`, and the scoring pipeline then passes that path to PoseBusters and to the interaction profiler. If they cannot read the same volume, every structure-dependent objective fails.

### Access mode of the shared volume

- `ReadWriteMany` (default, recommended for a multi-node cluster). The pods can run on any node. The StorageClass must support `ReadWriteMany`.
- `ReadWriteOnce` (for a single-node cluster). The chart adds a `podAffinity` rule to the boltz, posebusters and interaction-profiler pods. The rule puts them on the node of the agent pod. These pods stay `Pending` until the agent pod is scheduled.

On a multi-node cluster, `ReadWriteOnce` can fail. If the agent pod is replaced onto another node while the scoring pods hold the volume, the new agent pod gets a Multi-Attach error.

To use `ReadWriteOnce`:

```bash
helm template $name oci://registry-1.docker.io/amdenterpriseai/aimsb-cofolding-agent \
  --set 'storage.shared.accessModes={ReadWriteOnce}' \
  | kubectl apply -f - -n $namespace
```

For storage classes, existing claims and the init container, see [Storage options](./ADVANCED.md#storage-options). To supply your own MSA, see [Supplying an MSA](./ADVANCED.md#supplying-an-msa).

## Connecting

There are two ways in: the web interface (Options 1 and 2), and a terminal attached to the agent pod (Option 3). Both drive the same agent and the same scoring services.

With `ui.enabled` (the default), the agent container runs `dd-web` instead of idling, and an nginx pod serves the chat and proxies it. To publish the web interface with a NodePort or an Ingress, set its origin rules, or run without it, see [Exposing the web interface](./ADVANCED.md#exposing-the-web-interface), [Web interface settings](./ADVANCED.md#web-interface-settings) and [Running without the web interface](./ADVANCED.md#running-without-the-web-interface).

### Option 1: Port Forwarding

The UI Service is `ClusterIP` by default, so forward a port:

```bash
name="my-deployment"
namespace="my-namespace"
kubectl port-forward -n $namespace svc/aimsb-cofolding-agent-${name}-ui 8080:80
```

Then open `http://localhost:8080`.

### Option 2: HTTPRoute (Gateway Access)

If your cluster has a Gateway API compatible gateway, you can enable HTTPRoute creation to route traffic to the web interface through the gateway. The chart creates the route only when `ui.enabled` is `true`.

**Prerequisites:**

- A Gateway named `https` must exist in the `envoy-gateway-system` namespace, or set `http_route.gateway.name` and `http_route.gateway.namespace` to use a different gateway.
- The Gateway must have a listener named `https` with a wildcard hostname (for example `*.example.com`). The URL command below reads that hostname.

**Enabling HTTPRoute:**

Use `--set http_route.enabled=true` in the `helm template` command to enable HTTPRoute creation:

```bash
name="my-deployment"
namespace="my-namespace"
helm template $name oci://registry-1.docker.io/amdenterpriseai/aimsb-cofolding-agent \
  --set http_route.enabled=true \
  | kubectl apply -f - -n $namespace
```

**Obtaining the URL:**

The URL to access the web interface via HTTPRoute is formed by the UI service name and the hostname of the gateway. Use this command to produce the URL by querying the hostname from the cluster:

```bash
echo "https://aimsb-cofolding-agent-$name-ui$(kubectl get gtw -A -o jsonpath='{.items[*].spec.listeners[?(@.name=="https")].hostname}' | tr -d \*)/"
```

To serve the interface on a host name of your own, set `http_route.hostname`. See [Exposing the web interface](./ADVANCED.md#exposing-the-web-interface).

### Option 3: Terminal session

```bash
kubectl exec -it -n $namespace deploy/aimsb-cofolding-agent-${name}-agent -- dd-agent
```

This needs the `pods/exec` permission on the namespace. It works whether or not the web interface is deployed.

A terminal session started this way is **a separate conversation** from any browser session: it starts its own agent with its own history and its own MCP server. The two share the job store and the `/shared` volume, so a run started in one is visible to the other through `list_jobs` and `read_results`, but neither can see what the other said.

## Clean Up

> **Warning: this deletes your data.** The command below removes the three PersistentVolumeClaims the chart created and everything stored on them: the shared structures and MSA cache, your Therapeutic Target Profiles and job history, and the Boltz-2 model cache. Use the `storage.*.existingClaim` values described in [Storage options](./ADVANCED.md#storage-options) if you want the data to survive.

When you are finished, remove the deployed resources:

```bash
helm template $name oci://registry-1.docker.io/amdenterpriseai/aimsb-cofolding-agent \
  | kubectl delete -f - -n $namespace
```

Pass the same `--set` flags you used when you deployed, so the rendered manifests match what is in the cluster.
