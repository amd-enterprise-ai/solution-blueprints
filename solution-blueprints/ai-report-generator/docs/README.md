<!--
Copyright © Advanced Micro Devices, Inc., or its affiliates.

SPDX-License-Identifier: MIT
-->

# AI Report Generator

## Overview

![AI Report Generator UI](./ai-report-generator-blueprint-ui.png)

This Solution Blueprint illustrates how automated technical report generation can be implemented using AMD Inference Microservices (AIMs). It employs a multi-stage LLM workflow with integrated web research, where the system plans, researches, writes, and compiles content to produce comprehensive, evidence-based technical documents on any topic.

AI Report Generator was previously published as Report Generation Engine (chart `aimsb-report-generation-engine`).

The blueprint follows a four-stage pipeline:

- **Planning**: Generates search queries and creates a section outline
- **Research**: Gathers sources for each section, either from live web search via the Tavily API or from a bundled offline sample corpus
- **Writing**: Generates content for each section using the gathered research
- **Compilation**: Assembles the final markdown report with introduction and conclusion

The blueprint runs out of the box with no third-party account. By default it researches from a small bundled corpus of AMD sources, which is enough to demonstrate the full pipeline end to end. Supplying a Tavily API key switches it to live web search across any topic.

AMD Solution Blueprints are packaged as [Helm charts](https://helm.sh/) for deployment on a Kubernetes cluster. For development or further exploration, the source code is public and available in the [Solution Blueprints GitHub repository](https://github.com/amd-enterprise-ai/solution-blueprints/tree/main/solution-blueprints/ai-report-generator).

## Architecture

<picture>
  <source media="(prefers-color-scheme: light)" srcset="architecture-diagram-light-scheme.png">
  <source media="(prefers-color-scheme: dark)" srcset="architecture-diagram-dark-scheme.png">
  <img alt="Report generation is performed by a four-stage pipeline with LLM and web research integration." src="architecture-diagram-light-scheme.png">
</picture>

The blueprint integrates a **Streamlit** web UI, a **FastAPI** backend, an **AIM** LLM service, and **Tavily** web search. LangChain orchestrates the multi-stage workflow across planning, research, writing, and compilation.

| Component | Role |
|-----------|------|
| Streamlit | Web-based user interface |
| FastAPI | REST API backend |
| AIM (LLM) | Technical writing and synthesis (defaults: GPT OSS 20B on AMD Instinct; Qwen 3 VL 8B on AMD Radeon; Llama 3.1 8B on AMD EPYC) |
| LangChain | Orchestration of LLM calls |
| Offline corpus | Bundled AMD sample sources used when no Tavily key is configured (default) |
| Tavily API | Optional live web search for research integration |

### Key Features

- Offline and online search: runs out of the box on a bundled AMD sample corpus, or switch to live web search across any topic by adding a Tavily API key
- Generates comprehensive technical reports on any user-provided topic
- Users can customize the report structure or use intelligent defaults
- Real-time progress tracking shows each stage of the generation process
- Research results are automatically integrated and cited in the final report
- The active research mode is shown in the UI and recorded in the generated report

## Getting Started

This is a quick start guide on how to deploy the blueprint. For advanced options, such as reusing an existing AIM, configuring search parameters, or overriding storage classes, see [Deploying Solution Blueprints with Helm](https://enterprise-ai.docs.amd.com/en/latest/solution-blueprints/deployment.html) or explore the [advanced deployment guide](./DEPLOYMENT.md).

### Prerequisites

#### System Requirements

This blueprint can be deployed on **AMD Instinct** (default), **AMD Radeon**, and **AMD EPYC**. The blueprint requires the following cluster resources by default, depending on the hardware being used:

| Resource | Instinct | Radeon | EPYC |
|--|--|--|--|
| GPUs | 1 | 1 | — |
| CPUs | 6 CPU cores | 6 CPU cores | 190 CPU cores (default) |
| RAM | 68 GiB | 36 GiB | 132 GiB |

To deploy to the Kubernetes cluster, ensure the following prerequisites are met:

- [kubectl](https://kubernetes.io/docs/tasks/tools/): Installed and configured to communicate with the cluster
- [Helm](https://helm.sh/docs/intro/install/) 3.16 – 4.2.0: Installed on your local machine
- Storage: A Kubernetes `StorageClass` named `mlstorage` must be available. To use a different storage class or temporary `emptyDir` storage, see [DEPLOYMENT.md](./DEPLOYMENT.md#storage-configuration).

No third-party credentials are required for the default deployment. Optionally, a [Tavily API](https://tavily.com) key (free tier: 1,000 requests/month) enables live web search instead of the bundled sample corpus.

### Deployment

Solution Blueprints are packaged as OCI-compliant Helm charts in the Docker Hub registry and can be deployed to a Kubernetes cluster with a single command. Define the `name` (deployment name) and `namespace` (Kubernetes namespace), then pipe the output of `helm template` to `kubectl apply -f -`.

Find the deployment command below.

Note: You can create a namespace using `kubectl create namespace <my-namespace>`.

<!-- platform-tabs:start -->

#### AMD Instinct (GPU, default)

```bash
name="my-deployment"
namespace="my-namespace"
helm template $name oci://registry-1.docker.io/amdenterpriseai/aimsb-ai-report-generator \
  | kubectl apply -f - -n $namespace
```

#### AMD EPYC (CPU)

EPYC runs the model on CPU (`gpus=0`, `bf16`, `AIM_ALLOW_UNOPTIMIZED=true`), sized via `llm.cpus`/`llm.memory`. The default EPYC AIM is a **gated** image, so provide a Hugging Face token through a Secret.

```bash
name="my-deployment"
namespace="my-namespace"
kubectl create namespace $namespace
kubectl create secret generic hf-token --from-literal=hf-token=<YOUR_HF_TOKEN> -n $namespace

helm template $name oci://registry-1.docker.io/amdenterpriseai/aimsb-ai-report-generator \
  --set global.platform=epyc \
  --set llm.cpus=188 \
  --set llm.memory=128 \
  --set llm.env_vars.HF_TOKEN.name=hf-token \
  --set llm.env_vars.HF_TOKEN.key=hf-token \
  | kubectl apply -f - -n $namespace
```

Specify the CPU and memory resources here depending on your chosen LLM, hardware configuration, and performance needs.

> **Performance note**: On multi-socket EPYC nodes, configure the kubelet for NUMA alignment (CPU Manager `static`, Topology Manager `single-numa-node`, Memory Manager `Static`); otherwise the LLM's CPUs and memory can land on different NUMA nodes and vLLM runs effectively single-threaded.

#### AMD Radeon (GPU)

```bash
name="my-deployment"
namespace="my-namespace"
helm template $name oci://registry-1.docker.io/amdenterpriseai/aimsb-ai-report-generator \
  --set global.platform=radeon \
  | kubectl apply -f - -n $namespace
```

<!-- platform-tabs:end -->

### Optional: enable live web search

Without a Tavily API key the blueprint researches from its bundled sample corpus, which covers the default demo topic. To research any topic against the live web, add your key to any of the commands above:

```bash
  --set config.tavily.apiKey=tvly-your-key-here \
```

### Verify Deployment

To check the status of the deployment, run:

```bash
kubectl get pods -n $namespace
```

Wait until all pods report `Running` and `Ready`.

### Connect to UI

To connect to the UI, port-forward to 8501. The UI will then be available at [http://localhost:8501](http://localhost:8501) in your browser.

```bash
kubectl port-forward services/aimsb-ai-report-generator-${name} 8501:8501 -n $namespace
```

To generate a report:

- Enter a topic, and optionally customize the report structure (or use the intelligent default)
- Start generation. Progress is tracked live through each pipeline stage: Planning, Research, Writing, Compilation
- The active research mode (offline corpus or live Tavily search) is shown above the form and recorded in the generated report

### Clean Up

When you are finished, remove the deployed resources using the same deployment command, with `kubectl delete` instead of `kubectl apply`. For example, for Instinct use the following command:

```bash
helm template $name oci://registry-1.docker.io/amdenterpriseai/aimsb-ai-report-generator \
  | kubectl delete -f - -n $namespace
```

## Third-party Components

This Solution Blueprint utilizes multiple components. For third-party license information, refer to each component's documentation. Key third-party components are listed below.

| Component | License |
|---------|---------|
| FastAPI | MIT |
| LangChain | MIT |
| Streamlit | Apache 2.0 |

Tavily API: Optional web search API for live research integration. Not used by the default deployment, which researches from the bundled sample corpus.

- Website: https://tavily.com
- Terms of Use: https://tavily.com/terms-of-service
- License: Commercial API service; requires API key

Bundled sample corpus: `src/offline_sources.yaml` summarises publicly published AMD product and documentation pages, each entry linking to the page it came from. It exists so the blueprint can be demoed without a third-party account, and is not a substitute for live research.


## Unit tests

The suites in `tests/` render this chart's templates and assert on the resulting manifests.
Nothing is deployed and no cluster is needed. They run with the
[helm-unittest](https://github.com/helm-unittest/helm-unittest) plugin:

```bash
helm plugin install https://github.com/helm-unittest/helm-unittest   # once
```

Running the suites against the blueprint source requires vendoring the subcharts first,
since the suites assert on subchart templates:

```bash
helm dependency build
helm unittest .
```

The suites also ship inside the published chart, so you can run them against a release you
have pulled. The subcharts are already vendored in the package, so there is no dependency
build step here:

```bash
helm pull oci://registry-1.docker.io/amdenterpriseai/aimsb-ai-report-generator --untar
helm unittest ./aimsb-ai-report-generator
```

That is worth doing if you change `values.yaml` or a template for your own deployment: the
suites pin the service names and derived URLs the components use to reach each other, so
they will tell you if an override has broken one of those contracts.

## Terms of Use

AMD Solution Blueprints are released under the [MIT License](https://opensource.org/license/mit), which governs the parts of the software and materials created by AMD. Third-party software and materials used within the Solution Blueprints are governed by their respective licenses.
