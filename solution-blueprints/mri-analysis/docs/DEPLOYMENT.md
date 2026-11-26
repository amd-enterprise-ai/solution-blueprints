<!--
Copyright © Advanced Micro Devices, Inc., or its affiliates.

SPDX-License-Identifier: MIT
-->

# MRI Analysis Deployment Guide

Solution Blueprints are provided as Helm Charts. The recommended approach to deploy them is to pipe the output of `helm template` to `kubectl apply -f -`.
We do not recommend `helm install`, which by default uses a Secret to keep track of the related resources.
This does not work well with Enterprise clusters that often have limitations on the kinds of resources that
regular users are allowed to create.

This blueprint supports **AMD Instinct** (default) and **AMD Radeon** platforms. Unless otherwise specified, the commands below cover the default **Instinct** deployment. For deployment with Radeon, see:

- [Deploy on AMD Radeon](#amd-radeon-gpu)

## Multi-platform Support

The chart ships defaults for two platforms, selected with `--set global.platform=<platform>`: `instinct` (GPU, the default) and `radeon` (GPU). Each sets a matching AIM image and resource profile; inspect them with `helm show values . --jsonpath '{.llm.platformDefaults}'`.

### AMD Instinct (GPU, default)

This deploys two pods: one hosting the default LLM (Gemma 4 31B) and one for the user interface.

```bash
name="mri-analysis"
namespace="default"

helm template $name oci://registry-1.docker.io/amdenterpriseai/aimsb-mri-analysis \
  | kubectl apply -f - -n $namespace
```

> **Known issue (Helm 4.2.1+):** Helm 4.2.1 and newer leak `Pulled:`/`Digest:` metadata to stdout ([helm#32215](https://github.com/helm/helm/issues/32215)), which breaks the piped `helm template … | kubectl apply -f -`. Until the fix ships, either use Helm **3.16 – 4.2.0**, or split the pull and template steps, e.g.:
>
> ```bash
> helm pull oci://registry-1.docker.io/amdenterpriseai/aimsb-mri-analysis --untar
> helm template $name ./aimsb-mri-analysis \
>   # …same flags as the piped command above…
>   | kubectl apply -f - -n $namespace
> ```

### AMD Radeon (GPU)

To deploy the blueprint, run the following command:

```bash
name="mri-analysis"
namespace="default"

helm template $name oci://registry-1.docker.io/amdenterpriseai/aimsb-mri-analysis \
  --set global.platform=radeon \
  | kubectl apply -f - -n $namespace
```

## Storage configuration

The chart claims two ephemeral volumes, both from the
[StorageClass](https://kubernetes.io/docs/concepts/storage/storage-classes/) `mlstorage`. To use a different storage class, override both:

```bash
helm template $name oci://registry-1.docker.io/amdenterpriseai/aimsb-mri-analysis \
  --set storage.ephemeral.storageClassName=my-storage-class \
  --set llm.storage.ephemeral.storageClassName=my-storage-class \
  | kubectl apply -f - -n $namespace
```

If the cluster has no suitable storage class, set them to `null` to fall back to
`emptyDir`, which needs no provisioner:

```bash
helm template $name oci://registry-1.docker.io/amdenterpriseai/aimsb-mri-analysis \
  --set storage.ephemeral.storageClassName=null \
  --set llm.storage.ephemeral.storageClassName=null \
  | kubectl apply -f - -n $namespace
```

`emptyDir` lives on the node's disk and is deleted with the pod, so the AIM re-downloads
its weights on every restart. Note that a missing storage class fails quietly: the pod
stays `Pending` with its `PersistentVolumeClaim` unbound rather than reporting an error.

## Using a custom image and imagePullSecrets

To use a custom application image from a private registry, create an image-pull
secret in the target namespace and pass its name to the chart:

```bash
name="mri-analysis"
namespace="default"
imagerepository="my-registry.example.com/my-org/image-aimsb-mri-analysis-app"
imagetag="dev"
secretname="my-registry-secret"

helm template $name oci://registry-1.docker.io/amdenterpriseai/aimsb-mri-analysis \
  --set image.repository=$imagerepository \
  --set image.tag=$imagetag \
  --set "imagePullSecrets[0].name=$secretname" \
  | kubectl apply -f - -n $namespace
```

This covers the application image. The AIM is pulled by the LLM subchart, which has its
own key, so add `--set "llm.imagePullSecrets[0].name=$secretname"` as well if the model
image also comes from a private registry.

## Using an existing deployment or external LLM

By default, any required AIMs are deployed by the helm chart. If you already have a compatible AIM deployed, you can use that instead, and reuse resources.

To use an existing deployment or external LLM, set the value `llm.existingService` to that endpoint. Then, any other values you pass in the `llm` mapping are ignored, and your existing service is used instead. You should use the Kubernetes Service name, or if the service is in a different namespace, you can use the long form `<SERVICENAME>.<NAMESPACE>.svc.cluster.local:<SERVICEPORT>`. If needed, you can pass a whole URL.

Full example command:

```bash
name="mri-analysis"
namespace="default"
servicename="aim-llm-my-model-123456"

helm template $name oci://registry-1.docker.io/amdenterpriseai/aimsb-mri-analysis \
  --set llm.existingService=$servicename \
  | kubectl apply -f - -n $namespace
```

### API Key and Model Configuration for External LLM

When using an external LLM service, you can optionally configure the API authentication credentials and specify a particular model:

- `llm.apiKey` (optional): Bearer token for API authentication
- `llm.model` (optional): The specific model identifier to use (e.g., `google/gemma-4-31B-it`). The model must accept image input: the report prompt sends the scan alongside the measurements.

Specifying the model is not needed when using AIMs, as the instance typically only serves one model. If `llm.model` is left empty, the list of models is queried from the API, and the first available model is used.

Example command:

```bash
name="mri-analysis"
namespace="default"
api_url="https://llm-api.example.com"
api_key="<YOUR_API_KEY>"
model_name="google/gemma-4-31B-it"

helm template $name oci://registry-1.docker.io/amdenterpriseai/aimsb-mri-analysis \
  --set llm.existingService=$api_url \
  --set llm.apiKey=$api_key \
  --set llm.model=$model_name \
  | kubectl apply -f - -n $namespace
```

### Using Kubernetes Secrets for API Key

For enhanced security, you can store the API key in a Kubernetes secret and reference it:

```bash
name="mri-analysis"
namespace="default"
secretname="my-secretname"
api_url="https://llm-api.example.com"

# Create the secret
kubectl create secret generic $secretname -n $namespace \
  --from-literal=api-key="<YOUR_API_KEY>"

# Deploy with secret reference
helm template $name oci://registry-1.docker.io/amdenterpriseai/aimsb-mri-analysis \
  --set llm.existingService=$api_url \
  --set llm.apiKeySecretRef.name=$secretname \
  --set llm.apiKeySecretRef.key=api-key \
  | kubectl apply -f - -n $namespace
```

## Connecting

### Option 1: Port Forwarding

To connect to the UI, port-forward port 7861. The UI will then be available at <http://localhost:7861>.

```bash
kubectl port-forward services/aimsb-mri-analysis-$name 7861:80 -n $namespace
```
### Option 2: HTTPRoute (Gateway Access)

If your cluster has a Gateway API compatible gateway (e.g., Kubernetes Gateway, Istio, etc.), you can enable HTTPRoute creation to route traffic through the gateway.

**Prerequisites:**
- A Gateway named `https` must exist in the `envoy-gateway-system` namespace (or configure a different gateway).
- The Gateway must be properly configured with listeners.

**Enabling HTTPRoute:**

Use `--set http_route.enabled=true` in the `helm template` command to enable HTTPRoute creation:

```bash
name="mri-analysis"
namespace="default"
helm template $name oci://registry-1.docker.io/amdenterpriseai/aimsb-mri-analysis \
  --set http_route.enabled=true \
  | kubectl apply -f - -n $namespace
```

**Obtaining the URL:**

The URL to access the blueprint via HTTPRoute is formed by the service name and the hostname of the gateway. Use this command to produce the URL by querying the hostname from the cluster:

```bash
echo "https://aimsb-mri-analysis-$name$(kubectl get gtw -A -o jsonpath='{.items[*].spec.listeners[?(@.name=="https")].hostname}' | tr -d \*)/"
```

## Clean Up

When you are finished, remove the deployed resources:

```bash
helm template $name oci://registry-1.docker.io/amdenterpriseai/aimsb-mri-analysis \
  | kubectl delete -f - -n $namespace
```
