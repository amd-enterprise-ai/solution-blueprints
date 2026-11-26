<!--
Copyright © Advanced Micro Devices, Inc., or its affiliates.

SPDX-License-Identifier: MIT
-->

# PDF to Podcast

## Overview

![PDF to Podcast UI](./pdf-to-podcast-blueprint-ui.png)

This Solution Blueprint provides an end-to-end pipeline for converting PDF documents into podcast-style audio content. It uses agentic orchestration with microservices for PDF processing, LLM-powered script generation, and Text-to-Speech synthesis.

AMD Solution Blueprints are packaged as [Helm charts](https://helm.sh/) for deployment on a Kubernetes cluster. For development or further exploration, the source code is public and available in the [Solution Blueprints GitHub repository](https://github.com/amd-enterprise-ai/solution-blueprints/tree/main/solution-blueprints/pdf-to-podcast).

## Architecture

<picture>
  <source media="(prefers-color-scheme: light)" srcset="architecture-diagram-light-scheme.png">
  <source media="(prefers-color-scheme: dark)" srcset="architecture-diagram-dark-scheme.png">
  <img alt="Diagram of a PDF-to-podcast workflow: user uploads PDFs for ingestion, then an agent runs various stages to write the script with support from an AIM LLM, before using text-to-speech to produce the audio files for the user." src="architecture-diagram-light-scheme.png">
</picture>

The blueprint integrates a **Gradio** frontend, a **FastAPI** application with **Celery** workers, an **AMD Inference Microservice (AIM)** LLM, a **Qwen TTS** service, and **Redis** for task queuing.

| Component | Role |
|-----------|------|
| Frontend (Gradio) | Web UI for uploading PDFs and managing conversions |
| App (FastAPI) | REST API that coordinates the pipeline |
| Celery worker | Background processing for PDF extraction, LLM calls, and TTS |
| AIM LLM | Script generation (defaults: Llama 3.3 70B on AMD Instinct; Qwen 3 VL 8B on AMD Radeon) |
| Qwen TTS | Text-to-speech synthesis (default: Qwen3-TTS-12Hz-1.7B-CustomVoice) |
| Redis | Task queue and message broker |

### Key Features

- **End-to-end pipeline:** Ingest PDFs, extract text, summarize/plan, generate dialogue or monologue with LLM, synthesize audio via TTS, and store artifacts
- **Agentic orchestration:** Agent service coordinates PDF/TTS/LLM calls, uses Redis for task queuing, and stores artifacts on shared persistent storage
- **Multiple modes:** Podcast dialogue or monologue, controlled via request parameters
- **Flexible LLM and TTS configuration:** Deploy bundled AIM services or connect to existing endpoints

## Getting Started

This is a quick start guide on how to deploy the blueprint. For advanced options, such as reusing an existing AIM, providing a Hugging Face token, or overriding storage classes, see [Deploying Solution Blueprints with Helm](https://enterprise-ai.docs.amd.com/en/latest/solution-blueprints/deployment.html) or explore the [advanced deployment guide](./DEPLOYMENT.md).

### Prerequisites

#### System Requirements

This blueprint can be deployed on **AMD Instinct** (default) and **AMD Radeon**. The blueprint requires the following cluster resources by default, depending on the hardware being used:

| Resource | Instinct | Radeon |
|--|--|--|
| GPUs | 2 | 2 |
| CPUs | 16 CPU cores | 16 CPU cores |
| RAM | 104 Gi | 72 Gi |

The LLM and speech model each request one GPU, for a total of two GPUs. If you use `llm.existingService` and/or `qwen-tts.existingService`, GPU requirements for those external services are defined by their own deployments.

Persistent storage defaults (from `values.yaml` in the repository):

- **Ephemeral storage**: 20 Gi (`ReadWriteOnce`) for temporary workloads
- **App storage**: 10 Gi (`ReadWriteMany`) for shared PDF and temporary data. The access mode is configurable through `storage.appStorage.accessModes`, but a `ReadWriteMany (RWX)`-capable StorageClass is required for multi-node deployments.
- **LLM model storage**: 256 Gi (`ReadWriteOnce`) for the bundled LLM model cache
- **Shared memory (dshm)**: 32 Gi for `/dev/shm`

Storage classes, access modes, quantities, and existing PVCs can be configured. See the [Storage configuration](./DEPLOYMENT.md#storage-configuration) section in the deployment guide.

Note: Celery-worker resources should be increased to handle OOM issues during heavy PDF processing and LLM tasks. The specified memory requests for celery-worker are suitable for processing PDF files up to 20 MB in size. For larger files, significantly more memory may be required (proportionally to file size).

To deploy to the Kubernetes cluster, ensure the following prerequisites are met:

- [kubectl](https://kubernetes.io/docs/tasks/tools/): Installed and configured to communicate with the cluster
- [Helm](https://helm.sh/docs/intro/install/) 3.16 – 4.2.0: Installed on your local machine
- A Kubernetes cluster with a usable StorageClass. The default is `mlstorage`; see the [Storage configuration](./DEPLOYMENT.md#storage-configuration) section for details and override instructions.

### Deployment

For advanced deployment options, explore the [advanced deployment guide](./DEPLOYMENT.md). Solution Blueprints are packaged as OCI-compliant Helm charts in the Docker Hub registry and can be deployed to a Kubernetes cluster with a single command. Define the `name` (deployment name) and the `namespace` (Kubernetes namespace), then pipe the output of `helm template` to `kubectl apply -f -`.

Find the deployment command below. Note: You can create a namespace using `kubectl create namespace <my-namespace>`.

<!-- platform-tabs:start -->

#### AMD Instinct (GPU, default)

```bash
name="my-deployment"
namespace="my-namespace"
helm template $name oci://registry-1.docker.io/amdenterpriseai/aimsb-pdf-to-podcast \
  | kubectl apply -f - -n $namespace
```

#### AMD Radeon (GPU)

```bash
name="my-deployment"
namespace="my-namespace"
helm template $name oci://registry-1.docker.io/amdenterpriseai/aimsb-pdf-to-podcast \
  --set global.platform=radeon \
  | kubectl apply -f - -n $namespace
```

<!-- platform-tabs:end -->

### Verify Deployment

To check the status of the deployment, run:

```bash
kubectl get pods -n $namespace
```

Wait until all pods report `Running` and `Ready`. The default AIM LLM is large and can take several minutes to start.

### Connect to UI

To connect to the UI, port-forward to 7860. The UI will then be available at [http://localhost:7860](http://localhost:7860) in your browser.

```bash
kubectl port-forward services/aimsb-pdf-to-podcast-${name}-frontend 7860:7860 -n $namespace
```

Once connected, use the application as follows:

The UI provides two input modes via tabs:

**Upload PDF tab** — use your own documents:
1. Upload a **Target PDF**: The main document to convert into a podcast. Text is extracted from this file to generate the script.
2. Optionally upload one or more **Context PDFs**: Additional reference documents the LLM may consult when writing the script (e.g. background material or terminology). These are not the main podcast source.

**Use example tab** — try it without any files:
1. Click **Load example** to pre-fill the target and context text areas with a built-in demo document about AMD Inference Microservices. You can edit the text freely before generating.
2. Alternatively, paste or type your own document text directly into the text areas.

**Shared settings** (available in both modes):
- **Voice settings** (collapsed by default): Choose the voice for Speaker 1 and Speaker 2. Custom voice names are accepted for TTS endpoints that support them. Default voices are `Ryan` (Speaker 1) and `Aiden` (Speaker 2).
- **Monologue Only**: Single speaker, no dialogue.
- **No TTS**: Skip audio generation; output is transcript only.
- **Full audio**: Generate TTS for the complete podcast; otherwise TTS is generated only for a short preview limited to approximately 3000 dialogue characters.

Click **Generate Podcast** to start. Progress is shown in the status log on the right. When complete, the generated audio plays directly in the browser and the transcript is available for download.

If **No TTS** is selected, audio will not be generated even when **Full audio** is enabled.

### Clean Up

When you are finished, remove the deployed resources using the same deployment command, with `kubectl delete` instead of `kubectl apply`. For example, for Instinct use the following command:

```bash
helm template $name oci://registry-1.docker.io/amdenterpriseai/aimsb-pdf-to-podcast \
  | kubectl delete -f - -n $namespace
```

### LLM model compatibility

This blueprint is validated with LLM backends exposed via `llm.existingService` or the default `aimchart-llm` dependency. The AMD Instinct configuration is validated with Llama 3.3 70B, while the AMD Radeon configuration uses Qwen3-VL 8B. Using a smaller or less capable external model may lead to issues such as incorrect or unstable structured output; in such cases, additional prompt or configuration tuning may be necessary.

The AMD Radeon configuration uses a smaller LLM than the AMD Instinct configuration, so script quality and accuracy on Radeon should be considered with that in mind. The podcast script is generated by an LLM and may contain errors or omissions, so compare it against the source document.

## Third-Party Components

This Solution Blueprint uses multiple third-party components. To see the full set of software and Python dependencies, explore the repository source and dependency files. The table below highlights some of the key components. For further license information, refer to each component's official documentation.

| Component | License |
|---------|---------|
| Celery | BSD |
| FastAPI | MIT |
| Gradio | Apache 2.0 |
| LangChain | MIT |
| soundfile | BSD-3-Clause |

## Terms of Use

AMD Solution Blueprints are released under the [MIT License](https://opensource.org/license/mit), which governs the parts of the software and materials created by AMD. Third-party Software and Materials used within the Solution Blueprints are governed by their respective licenses.
