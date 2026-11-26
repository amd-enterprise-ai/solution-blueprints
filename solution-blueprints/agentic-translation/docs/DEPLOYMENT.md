<!--
Copyright © Advanced Micro Devices, Inc., or its affiliates.

SPDX-License-Identifier: MIT
-->

# Agentic Translation Deployment Guide

Solution Blueprints are provided as Helm Charts. The recommended approach to deploy them is to pipe the output of `helm template` to `kubectl apply -f -`.
This avoids creating a Helm release Secret, which does not work well with Enterprise clusters that often have limitations on the kinds of resources that regular users are allowed to create.
This does not work well with Enterprise clusters that often have limitations on the kinds of resources that
regular users are allowed to create.

This blueprint supports **AMD Instinct** (default) and **AMD Radeon** platforms. Unless otherwise specified, the commands below cover the default **Instinct** deployment. For deployment with Radeon, see:

- [Deploy on AMD Radeon](#amd-radeon-gpu)

## Multi-platform Support

The chart ships defaults for two platforms, selected with `--set global.platform=<platform>`: `instinct` (GPU, the default) and `radeon` (GPU). Each sets a matching AIM image and resource profile; inspect them with `helm show values . --jsonpath '{.llm.platformDefaults}'`.

### AMD Instinct (GPU, default)

To deploy the blueprint, run the following command:

```bash
name="my-deployment"
namespace="my-namespace"
helm template $name oci://registry-1.docker.io/amdenterpriseai/aimsb-agentic-translation \
  | kubectl apply -f - -n $namespace
```

To enable the bundled Qwen ASR voice path (requires a second GPU), add:

```bash
helm template $name oci://registry-1.docker.io/amdenterpriseai/aimsb-agentic-translation \
  --set qwen-asr.enabled=true \
  | kubectl apply -f - -n $namespace
```

> **Known issue (Helm 4.2.1+):** Helm 4.2.1 and newer leak `Pulled:`/`Digest:` metadata to stdout ([helm#32215](https://github.com/helm/helm/issues/32215)), which breaks the piped `helm template … | kubectl apply -f -`. Until the fix ships, either use Helm **3.16 – 4.2.0**, or split the pull and template steps, e.g.:
>
> ```bash
> helm pull oci://registry-1.docker.io/amdenterpriseai/aimsb-agentic-translation --untar
> helm template $name ./aimsb-agentic-translation \
>   # …same flags as the piped command above…
>   | kubectl apply -f - -n $namespace
> ```

### AMD Radeon (GPU)

Radeon currently runs in text-only mode (ASR remains disabled; the chart default). To deploy the blueprint, run the following command:

```bash
name="my-deployment"
namespace="my-namespace"
helm template $name oci://registry-1.docker.io/amdenterpriseai/aimsb-agentic-translation \
  --set global.platform=radeon \
  | kubectl apply -f - -n $namespace
```

## Qwen ASR configuration

Voice transcription is **optional** and **disabled by default**. Enable it with `--set qwen-asr.enabled=true` (Instinct only; needs a second GPU). That deploys `Qwen/Qwen3-ASR-1.7B` through the bundled `aimchart-qwen-asr` dependency. The service downloads its model on first startup. No API key is required for the bundled path.

To use an existing OpenAI-compatible ASR service instead of deploying Qwen ASR, enable the dependency and set `qwen-asr.existingService`:

```bash
asr_url="https://asr.example.com"
secretname="my-asr-credentials"

kubectl create secret generic $secretname -n $namespace \
  --from-literal=api-key="<YOUR_ASR_API_KEY>"

asr_model="qwen-1234"

helm template $name oci://registry-1.docker.io/amdenterpriseai/aimsb-agentic-translation \
  --set qwen-asr.enabled=true \
  --set qwen-asr.existingService=$asr_url \
  --set qwen-asr.model=$asr_model \
  --set env_vars.ASR_API_KEY.name=$secretname \
  --set env_vars.ASR_API_KEY.key=api-key \
  | kubectl apply -f - -n $namespace
```

The external service must expose an OpenAI-compatible `POST /v1/audio/transcriptions` endpoint. The application sends `qwen-asr.model` (default: `Qwen/Qwen3-ASR-1.7B`) on each request; if your ASR uses a different model id, set `--set qwen-asr.model=<their-model-id>`. The application reads `ASR_API_KEY` from the Kubernetes Secret reference. The bundled path has no required secrets.

## Audio input limits

The voice flow limits uploads to **25 MiB** and browser recordings to **5 minutes** by default. The backend accepts the formats verified with the bundled ASR service: WAV, AIFF/AIFC, MP3, FLAC, and OGG audio. The browser limits are only a convenience; backend validation remains authoritative.

Override the limits when rendering the chart:

```bash
helm template $name oci://registry-1.docker.io/amdenterpriseai/aimsb-agentic-translation \
  --set audio.maxUploadBytes=52428800 \
  --set audio.maxDurationSeconds=600 \
  | kubectl apply -f - -n $namespace
```

`audio.maxUploadBytes` is specified in bytes. The upload-size limit is enforced by the backend; the recording-duration limit is currently enforced by the browser. Keep the ingress or gateway request-body limit at least as large as this value, with some additional room for multipart request overhead.

## Using an existing deployment or external LLM

By default, any required AIMs are deployed by the helm chart. If you already have a compatible AIM deployed, you can use that instead and reuse resources.

To use an existing deployment or external LLM, set the value `llm.existingService` to that endpoint. Then, any other values you pass in the `llm` mapping are simply ignored, and your existing service is used instead. You should use the Kubernetes Service name, or if the service is in a different namespace, you can use the long form `<SERVICENAME>.<NAMESPACE>.svc.cluster.local:<SERVICEPORT>`. If needed, you can pass a whole URL.

Full example command:

```bash
name="my-deployment"
namespace="my-namespace"
servicename="aim-llm-my-model-123456"
helm template $name oci://registry-1.docker.io/amdenterpriseai/aimsb-agentic-translation \
  --set llm.existingService=$servicename \
  | kubectl apply -f - -n $namespace
```

### API Key and Model Configuration for External LLM

When using an external LLM service, you can optionally configure the API authentication credentials and specify a particular model:

- `llm.apiKey` (optional): Bearer token for API authentication
- `llm.model` (optional): The specific model identifier to use (e.g., `openai/gpt-oss-20b`, `gpt-4-turbo`)

Specifying the model is not needed when using AIMs, as the instance typically only serves one model. If `llm.model` is left empty, the list of models is queried from the API, and the first available model is used.

Example command:

```bash
name="my-deployment"
namespace="my-namespace"
api_url="https://llm-api.example.com"
api_key="<YOUR_API_KEY>"
model_name="openai/gpt-oss-20b"

helm template $name oci://registry-1.docker.io/amdenterpriseai/aimsb-agentic-translation \
  --set llm.existingService=$api_url \
  --set llm.apiKey=$api_key \
  --set llm.model=$model_name \
  | kubectl apply -f - -n $namespace
```

### Using Kubernetes Secrets for API Key

For enhanced security, you can store the API key in a Kubernetes secret and reference it:

```bash
name="my-deployment"
namespace="my-namespace"
secretname="my-secretname"
api_url="https://llm-api.example.com"

# Create the secret
kubectl create secret generic $secretname -n $namespace \
  --from-literal=api-key="<YOUR_API_KEY>"

# Deploy with secret reference
helm template $name oci://registry-1.docker.io/amdenterpriseai/aimsb-agentic-translation \
  --set llm.existingService=$api_url \
  --set llm.apiKeySecretRef.name=$secretname \
  --set llm.apiKeySecretRef.key=api-key \
  | kubectl apply -f - -n $namespace
```

## Default AIM image and GPU compatibility

By default, the chart deploys Meta Llama 3.3 70B with this AIM: `amdenterpriseai/aim-meta-llama-llama-3-3-70b-instruct:0.11.1`

On newer GPUs, this default image may not be the best match and can fail to start or run sub-optimally.
To choose a newer AIM or deploy a different LLM, override `llm.image` to a compatible image. See the [catalog of available AIMs](https://enterprise-ai.docs.amd.com/en/latest/aims/catalog/models.html) for options.

Example:

```bash
name="my-deployment"
namespace="my-namespace"
helm template $name oci://registry-1.docker.io/amdenterpriseai/aimsb-agentic-translation \
  --set llm.image=amdenterpriseai/aim-meta-llama-llama-3-3-70b-instruct:<NEWER_TAG> \
  | kubectl apply -f - -n $namespace
```

## Using a custom image and imagePullSecrets

To use a custom version of the image from another repo, you can set the `image` and `imagePullSecrets`, if necessary, from the command line as follows:

```bash
name="my-deployment"
namespace="my-namespace"
imagerepository="my-repo/custom-agentic-translation-application"
imagetag="0.0.1"
secretname="my-registry-secret"
helm template $name oci://registry-1.docker.io/amdenterpriseai/aimsb-agentic-translation \
  --set image.repository=$imagerepository \
  --set image.tag=$imagetag \
  --set imagePullSecrets[0].name=$secretname \
  | kubectl apply -f - -n $namespace
```

## Connecting

### Option 1: Port Forwarding

To connect to the UI, port-forward port 8501. The UI will then be available at <http://localhost:8501>.

```bash
kubectl port-forward service/aimsb-agentic-translation-$name 8501:8501 -n $namespace
```

### Option 2: HTTPRoute (Gateway Access)

If your cluster has a Gateway API compatible gateway (e.g., Kubernetes Gateway, Istio, etc.), you can enable HTTPRoute creation to route traffic through the gateway.

**Prerequisites:**

- A Gateway named `https` must exist in the `envoy-gateway-system` namespace (or configure a different gateway)
- The Gateway must be properly configured with listeners

**Enabling HTTPRoute:**

Use `--set http_route.enabled=true` in the `helm template` command to enable HTTPRoute creation:

```bash
name="my-deployment"
namespace="my-namespace"
helm template $name oci://registry-1.docker.io/amdenterpriseai/aimsb-agentic-translation \
  --set http_route.enabled=true \
  | kubectl apply -f - -n $namespace
```

**Obtaining the URL:**

The URL to access the blueprint via HTTPRoute is formed by the service name and the hostname of the gateway. Use this command to produce the URL by querying the hostname from the cluster:

```bash
echo "https://aimsb-agentic-translation-$name$(kubectl get gtw -A -o jsonpath='{.items[*].spec.listeners[?(@.name=="https")].hostname}' | tr -d \*)/"
```

## Clean Up

When you are finished, remove the deployed resources:

```bash
helm template $name oci://registry-1.docker.io/amdenterpriseai/aimsb-agentic-translation \
  | kubectl delete -f - -n $namespace
```
