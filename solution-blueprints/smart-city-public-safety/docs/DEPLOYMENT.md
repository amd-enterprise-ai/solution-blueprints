<!--
Copyright © Advanced Micro Devices, Inc., or its affiliates.

SPDX-License-Identifier: MIT
-->

# Smart City Public Safety Deployment Guide

Solution Blueprints are provided as Helm charts. The recommended approach to deploy them is to pipe the output of `helm template` to `kubectl apply -f -`.
We don't recommend `helm install`, which by default uses a Secret to keep track of the related resources.
This does not work well with enterprise clusters that often have limitations on the kinds of resources that
regular users are allowed to create.

> **Helm note**: The chart needs Helm 3.17 or later. Some Helm 4 releases print `Pulled:` and `Digest:` lines to stdout when templating an OCI chart, which `kubectl apply` cannot parse. If that happens, run `helm pull oci://registry-1.docker.io/amdenterpriseai/aimsb-smart-city-public-safety --untar` first and template the local `./aimsb-smart-city-public-safety` directory instead.

This blueprint supports **AMD Instinct** (default) and **AMD Radeon** platforms. Unless otherwise specified, the commands below cover the default **Instinct** deployment. For deployment with Radeon, see:

- [Deploy on AMD Radeon](#amd-radeon-gpu)

## Prerequisites

### Credentials

The chart ships no credentials. The database, object-store and HLS credentials are read from one Kubernetes Secret, which must exist in the namespace before the chart is applied:

```bash
name="my-deployment"
namespace="my-namespace"
kubectl create namespace $namespace
kubectl create secret generic smart-city-credentials -n $namespace \
  --from-literal=postgres-password="$(openssl rand -hex 24)" \
  --from-literal=rustfs-access-key="$(openssl rand -hex 10)" \
  --from-literal=rustfs-secret-key="$(openssl rand -hex 24)" \
  --from-literal=hls-cdn-secret="$(openssl rand -hex 24)"
```

| Key | Used by |
|---|---|
| `postgres-password` | TimescaleDB, and the database URL the API and simulator connect with. Use letters and digits only, since it is placed inside that URL; `openssl rand -hex` satisfies this. |
| `rustfs-access-key`, `rustfs-secret-key` | RustFS, the object store behind Milvus, and Milvus itself |
| `hls-cdn-secret` | MediaMTX and the frontend gateway, which must agree on it to serve HLS video |

TimescaleDB reads its password only when its volume is first initialized, so keep this Secret for the life of the deployment; recreating it with new values locks the API out of an existing database. To use another Secret name, add `--set credentials.existingSecret=<name>` to the commands below. Rendering fails if that value is empty.

### Storage

The chart's PersistentVolumeClaims use the cluster's default StorageClass; each `storageClassName` in `values.yaml` names another for one volume. The LLM keeps its model cache in an emptyDir on the node's ephemeral storage, up to 200 GiB, unless `llm.storage.ephemeral.storageClassName` names a class to provision a volume from.

The pipeline and the API share a small stats volume across pods, which by default needs a StorageClass supporting **ReadWriteMany**. If the default class does not support it, name one that does with `pipeline.statsPersistence.storageClassName`. On a cluster with no such class, for example a single node with `local-path` storage, set `pipeline.statsPersistence.accessMode=ReadWriteOnce`: the chart then places the API pod on the pipeline's node, because a ReadWriteOnce volume is mounted on one node at a time.

The pipeline runs as a non-root user and writes to this volume and to its compile cache. The chart sets `fsGroup` on the pod, which storage that supports it uses to make both writable. Where a StorageClass hands out volumes that only root can write and ignores `fsGroup`, the streams show `Starting`, turn `Offline` after 15 minutes, and the pipeline log says `Cannot write pipeline stats`; set `gpu.runAsRoot=true` on such a cluster.

### GPU device groups

The pipeline opens the GPU devices through the groups listed in `gpu.deviceGroups` (`44`, `109`, `110`, `992` and `993` by default), which own `/dev/kfd` and `/dev/dri/render*` on common node images. Where a node's group is missing from the list, the pipeline does not start, and its log names the group that owns the device:

```bash
kubectl logs deployment/aimsb-smart-city-public-safety-$name-pipeline -n $namespace | grep "GPU unavailable"
```

Add the GID from that line, repeating the defaults because `--set` replaces the whole list (`--set 'gpu.deviceGroups={44,109,110,992,993,<gid>}'`), or set `gpu.runAsRoot=true`. With access to the node, `stat -c '%g' /dev/kfd /dev/dri/renderD*` gives the same numbers before you deploy.

### GPU and host telemetry (optional)

The dashboard's GPU, CPU and memory graphs read from two exporters that are off by default, because they need more than a regular namespace allows: the GPU metrics exporter is a privileged DaemonSet with a ClusterRole, and node-exporter is a DaemonSet that mounts the node's root filesystem. Without them the dashboard shows a note in place of those graphs, and everything else works. To deploy them, use a namespace at the privileged Pod Security level and an account that may create DaemonSets, ServiceAccounts and RBAC objects:

```bash
helm template $name oci://registry-1.docker.io/amdenterpriseai/aimsb-smart-city-public-safety \
  --namespace $namespace \
  --set amdMetricsExporter.enabled=true \
  --set nodeExporter.enabled=true \
  | kubectl apply -f - -n $namespace
```

`--namespace` is needed with the exporters: the chart writes the namespace into their permissions and into the pod discovery of its Prometheus. On a cluster that mixes GPU and CPU-only nodes, also set `amdMetricsExporter.nodeSelector` to a label your GPU nodes carry, or the GPU exporter's pods on the CPU-only nodes never start.

## Multi-platform Support

The chart ships defaults for two platforms, selected with `--set global.platform=<platform>`: `instinct` (GPU, the default) and `radeon` (GPU). Each sets the pipeline's GPU and ROCm settings and a matching AIM image; inspect them with `helm show values oci://registry-1.docker.io/amdenterpriseai/aimsb-smart-city-public-safety --jsonpath '{.platformDefaults}'` (pipeline settings) and the same command with `--jsonpath '{.llm.platformDefaults}'` (LLM image and resources).

### AMD Instinct (GPU, default)

To deploy the blueprint, run the following command:

```bash
helm template $name oci://registry-1.docker.io/amdenterpriseai/aimsb-smart-city-public-safety \
  | kubectl apply -f - -n $namespace
```

### AMD Radeon (GPU)

To deploy the blueprint, run the following command:

```bash
helm template $name oci://registry-1.docker.io/amdenterpriseai/aimsb-smart-city-public-safety \
  --set global.platform=radeon \
  | kubectl apply -f - -n $namespace
```

Radeon sets `HSA_OVERRIDE_GFX_VERSION=12.0.1` for gfx1201, decodes video with VA-API on the pipeline's second GPU (falling back to software per stream) and disables MLIR in MIGraphX for both vision models. With hardware decode each stream publishes about 23 frames per second from a 30 fps camera, with 16 streams as with 50. Instinct needs no override and decodes in software.

First start takes several minutes while the LLM loads its weights and the pipeline compiles its two vision models for MIGraphX. Until the pipeline delivers frames, each camera tile and map marker on the dashboard shows `Starting` in place of video and counts. The compiled models are kept on the `pipeline.compileCache` volume, so a later start of the pipeline loads them instead of compiling. The dashboard, video and analytics are usable while the LLM is still loading; report jobs fail until it is serving. Generated reports are kept in the API pod, so they do not survive a restart of that pod, and a report is removed once it is an hour old and another one is requested.

The simulator Job, which seeds TimescaleDB with synthetic history, deletes itself five minutes after it completes. To apply the chart again within those five minutes, delete the Job first:

```bash
kubectl delete job aimsb-smart-city-public-safety-$name-simulator -n $namespace --ignore-not-found
```

Every setting is described in the chart's `values.yaml`, which `helm show values oci://registry-1.docker.io/amdenterpriseai/aimsb-smart-city-public-safety` prints. `streams.count` sets how many cameras the pipeline processes, 50 by default.

## Default AIM image and GPU compatibility

On AMD Instinct, the chart deploys Qwen3-32B by default with this AIM: `amdenterpriseai/aim-qwen-qwen3-32b:0.11.1`. On AMD Radeon, it deploys Qwen3-VL-8B-Instruct with `amdenterpriseai/aim-radeon-qwen-qwen3-vl-8b-instruct:0.12.0-preview`.

On newer GPUs, this default image may not be the best match and can fail to start or run sub-optimally.
To choose a newer AIM or deploy a different LLM, override `llm.image` to a compatible image. See the [catalog of available AIMs](https://enterprise-ai.docs.amd.com/en/latest/aims/catalog/models.html) for options. The report agents call tools, so the model has to support OpenAI-style tool calling.

Example:

```bash
helm template $name oci://registry-1.docker.io/amdenterpriseai/aimsb-smart-city-public-safety \
  --set llm.image=amdenterpriseai/aim-qwen-qwen3-32b:<NEWER_TAG> \
  | kubectl apply -f - -n $namespace
```

On AMD Instinct MI350P, `aim-qwen-qwen3-32b:0.11.1` has no profile for the GPU, and the LLM pod restarts with `No compatible profile found`. Add `--set llm.env_vars.AIM_ACCELERATOR_MODEL=MI350X` there, which makes the AIM use its MI350X profile.

## Using an existing deployment or external LLM

By default, the chart deploys the report LLM as an AIM. If you already have a compatible AIM deployed, you can use that instead and reuse resources.

To use an existing deployment or external LLM, set the value `llm.existingService` to that endpoint. The subchart then deploys nothing, so the `llm` values that describe that deployment (image, resources, storage) have no effect; `llm.model`, `llm.apiKey` and `llm.apiKeySecretRef` still apply, as described below. You should use the Kubernetes Service name, or if the service is in a different namespace, you can use the long form `<SERVICENAME>.<NAMESPACE>.svc.cluster.local:<SERVICEPORT>`. If needed, you can pass a whole URL.

Full example command:

```bash
servicename="aim-llm-my-model-123456"
helm template $name oci://registry-1.docker.io/amdenterpriseai/aimsb-smart-city-public-safety \
  --set llm.existingService=$servicename \
  | kubectl apply -f - -n $namespace
```

The report agents call tools, so the endpoint has to support OpenAI-style tool calling. Report generation fails with a message naming the problem when it does not.

### API Key and Model Configuration for External LLM

When using an external LLM service, you can optionally configure the API authentication credentials and specify a particular model:

- `llm.apiKey` (optional): Bearer token for API authentication
- `llm.model` (optional): The specific model identifier to use (e.g., `openai/gpt-oss-20b`, `gpt-4-turbo`)

Specifying the model is not needed when using AIMs, as the instance typically only serves one model. If `llm.model` is left empty, the list of models is queried from the API, and the first available model is used.

Example command:

```bash
api_url="https://llm-api.example.com"
api_key="<YOUR_API_KEY>"
model_name="openai/gpt-oss-20b"

helm template $name oci://registry-1.docker.io/amdenterpriseai/aimsb-smart-city-public-safety \
  --set llm.existingService=$api_url \
  --set llm.apiKey=$api_key \
  --set llm.model=$model_name \
  | kubectl apply -f - -n $namespace
```

### Using Kubernetes Secrets for API Key

To keep the key out of the rendered manifest, store it in a Kubernetes Secret and reference it:

```bash
secretname="my-secretname"
api_url="https://llm-api.example.com"

# Create the secret
kubectl create secret generic $secretname -n $namespace \
  --from-literal=api-key="<YOUR_API_KEY>"

# Deploy with secret reference
helm template $name oci://registry-1.docker.io/amdenterpriseai/aimsb-smart-city-public-safety \
  --set llm.existingService=$api_url \
  --set llm.apiKeySecretRef.name=$secretname \
  --set llm.apiKeySecretRef.key=api-key \
  | kubectl apply -f - -n $namespace
```

## Using a custom image and imagePullSecrets

The blueprint publishes four images: `api`, `pipeline`, `frontend` and `publisher`. The simulator Job runs the `api` image, so it follows `api.image` too. To use a custom version of any of them from another repository, set that component's `image.repository` and `image.tag`, plus `imagePullSecrets` if the registry requires credentials:

```bash
imagerepository="my-repo/custom-smart-city-api"
imagetag="0.0.1"
secretname="my-registry-secret"
helm template $name oci://registry-1.docker.io/amdenterpriseai/aimsb-smart-city-public-safety \
  --set api.image.repository=$imagerepository \
  --set api.image.tag=$imagetag \
  --set "imagePullSecrets[0].name=$secretname" \
  | kubectl apply -f - -n $namespace
```

## Connecting

### Option 1: Port Forwarding

To connect to the UI, port-forward port 5173 to the frontend gateway, which also proxies the API, the video streams and Prometheus. The UI will then be available at <http://localhost:5173>.

```bash
kubectl port-forward services/aimsb-smart-city-public-safety-$name 5173:80 -n $namespace
```

Object names are cut to 48 characters, so this command and the URL command below assume `name` is 17 characters or fewer; with a longer name, find the Service with `kubectl get services -n $namespace`.

### Option 2: HTTPRoute (Gateway Access)

If your cluster has a Gateway API compatible gateway (for example Envoy Gateway or Istio), you can enable HTTPRoute creation to route traffic through the gateway. Viewers far from the cluster should use it: over HTTPS the browser carries every camera tile on one HTTP/2 connection, where port forwarding is limited to six.

The dashboard and the API have no authentication: whoever can reach the route can watch the camera feeds, acknowledge alerts and start reports. Enable it only where the gateway, or the network in front of it, limits who gets there.

**Prerequisites:**

- A Gateway named `https` must exist in the `envoy-gateway-system` namespace (or configure a different gateway with `http_route.gateway.name` and `http_route.gateway.namespace`).
- The Gateway has an HTTPS listener named `https` with a wildcard hostname such as `*.example.com`; the URL below is built from it. Without `http_route.hostname`, the route matches the `Host` header with a regular expression, which not every Gateway implementation supports; set `http_route.hostname` on those.

**Enabling HTTPRoute:**

Use `--set http_route.enabled=true` in the `helm template` command to enable HTTPRoute creation:

```bash
helm template $name oci://registry-1.docker.io/amdenterpriseai/aimsb-smart-city-public-safety \
  --set http_route.enabled=true \
  | kubectl apply -f - -n $namespace
```

**Obtaining the URL:**

The URL to access the blueprint via HTTPRoute is formed by the service name and the hostname of the gateway. Use this command to produce the URL by querying the hostname from the cluster:

```bash
echo "https://aimsb-smart-city-public-safety-$name$(kubectl get gtw -A -o jsonpath='{.items[*].spec.listeners[?(@.name=="https")].hostname}' | tr -d \* | awk '{print $1}')/"
```

To serve the blueprint on a name of your choosing instead, also set `--set http_route.hostname=<hostname>`.

## Clean Up

When you are finished, remove the deployed resources:

```bash
helm template $name oci://registry-1.docker.io/amdenterpriseai/aimsb-smart-city-public-safety \
  | kubectl delete -f - -n $namespace --ignore-not-found
kubectl delete secret smart-city-credentials -n $namespace
```

`--ignore-not-found` is there because the simulator Job removes itself five minutes after it finishes. The command deletes every PersistentVolumeClaim the chart created (TimescaleDB, Milvus, RustFS, etcd, Prometheus, the pipeline's compile cache and the shared stats volume); whether the data itself is erased depends on the StorageClass reclaim policy. If you keep TimescaleDB's volume for a later deployment, keep the credentials Secret as well, because TimescaleDB keeps the password it was initialized with.
