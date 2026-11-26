<!--
Copyright © Advanced Micro Devices, Inc., or its affiliates.

SPDX-License-Identifier: MIT
-->

# Agentic Translation

## Overview

![Agentic Translation UI](./agentic-translation-blueprint-ui.png)

This Solution Blueprint illustrates how language translation can be implemented using LLMs. It uses agentic translation, employing multiple LLM agents working collaboratively, where models critique, evaluate, and refine each other's outputs to improve the overall quality of the translation. Optionally, users can enable Qwen3-ASR to record or upload speech, review the transcript, and submit it to the same translation workflow.

The blueprint follows a trilateral collaboration framework from [Wu _et al._](https://arxiv.org/abs/2405.11804) with an *Action agent*, *Critique agent*, and *Judgment agent* iteratively contributing to the translation task until the Judgment agent approves the output. The prompting strategy is adapted from [Andrew Ng's example](https://github.com/andrewyng/translation-agent/tree/main).

AMD Solution Blueprints are packaged as [Helm charts](https://helm.sh/) for deployment on a Kubernetes cluster. For development or further exploration, the source code is public and available in the [Solution Blueprints GitHub repository](https://github.com/amd-enterprise-ai/solution-blueprints/tree/main/solution-blueprints/agentic-translation).

## Architecture

<picture>
  <source media="(prefers-color-scheme: light)" srcset="architecture-diagram-light-scheme.png">
  <source media="(prefers-color-scheme: dark)" srcset="architecture-diagram-dark-scheme.png">
  <img alt="Agentic translation is performed by a collaboration of three LLM agents." src="architecture-diagram-light-scheme.png">
</picture>

The blueprint provides a **React/Vite** web application for agentic translation with multi-agent LLM collaboration. By default, an AMD Inference Microservice (AIM) is deployed to power the Action, Critique, and Judgment agents.

| Component | Role |
|-----------|------|
| React/Vite UI | AMD-branded web interface for recording/uploading audio, editing transcripts, entering text and instructions, and reviewing translations and agent dialogue |
| Agentic translation pipeline | Action, Critique, and Judgment agents with iterative refinement |
| Qwen3-ASR | Optional speech-to-text for uploaded or recorded audio (disabled by default; enable with `--set qwen-asr.enabled=true`) |
| AIM LLM | Powers the multi-agent translation workflow (default: Llama-3.3-70B on Instinct, Qwen3-VL 8B Instruct on Radeon) |
| LangChain | Implementation of the agents |

### Key Features

- **Additional instructions:** The agentic translation can incorporate additional user-provided instructions
- **Multilingual support:** Users can freely use any languages supported by the underlying LLM
- **Visible agent dialogue:** The conversation between the agents is made visible to the user
- **Long inputs:** If the input text exceeds the model’s context window, it is automatically split into smaller chunks for processing
- **Optional voice transcription:** Enable with `--set qwen-asr.enabled=true` to record or upload speech, review the Qwen3-ASR transcript, and translate it through the existing agentic workflow (Instinct only; requires a second GPU)

## Getting Started

This is a quick start guide on how to deploy the blueprint. For advanced options, such as reusing an existing AIM, providing a Hugging Face token, or overriding storage classes, see [Deploying Solution Blueprints with Helm](https://enterprise-ai.docs.amd.com/en/latest/solution-blueprints/deployment.html) or explore the [advanced deployment guide](./DEPLOYMENT.md).

### Prerequisites

#### System Requirements

This blueprint can be deployed on **AMD Instinct** (default) and **AMD Radeon**. The blueprint requires the following cluster resources by default, depending on the hardware being used:

| Resource | Instinct | Radeon |
|--|--|--|
| GPUs | 1 | 1 |
| CPUs | 5 | 5 |
| RAM | 68 Gi | 36 Gi |

The default deployment is text-only (one GPU). Voice transcription can be enabled on AMD Instinct and requires a second GPU.

To deploy to the Kubernetes cluster, ensure the following prerequisites are met:

- [kubectl](https://kubernetes.io/docs/tasks/tools/): Installed and configured to communicate with the cluster
- [Helm](https://helm.sh/docs/intro/install/) 3.16 – 4.2.0: Installed on your local machine
- A Kubernetes cluster with a usable StorageClass. The default is `mlstorage`; see [Deploying Solution Blueprints with Helm](https://enterprise-ai.docs.amd.com/en/latest/solution-blueprints/deployment.html) for override instructions

### Deployment

Solution Blueprints are packaged as OCI-compliant Helm charts in the Docker Hub registry and can be deployed to a Kubernetes cluster with a single command. Define the `name` (deployment name) and the `namespace` (Kubernetes namespace), then pipe the output of `helm template` to `kubectl apply -f -`. The default deployment is text-only (one GPU). To enable voice transcription on Instinct, add `--set qwen-asr.enabled=true` (requires a second GPU).
The bundled Qwen ASR service is not supported on Radeon yet.

Find the deployment command below.

Note: You can create a namespace using `kubectl create namespace <my-namespace>`.

<!-- platform-tabs:start -->

#### AMD Instinct (GPU, default)

```bash
name="my-deployment"
namespace="my-namespace"
helm template $name oci://registry-1.docker.io/amdenterpriseai/aimsb-agentic-translation \
  | kubectl apply -f - -n $namespace
```

#### AMD Radeon (GPU)

```bash
name="my-deployment"
namespace="my-namespace"
helm template $name oci://registry-1.docker.io/amdenterpriseai/aimsb-agentic-translation \
  --set global.platform=radeon \
  | kubectl apply -f - -n $namespace
```

<!-- platform-tabs:end -->

### Verify Deployment

To check the status of the deployment, run:

```bash
kubectl get pods -n $namespace
```

Wait until all pods report `Running` and `Ready`.

### Connect to UI

To connect to the UI, port-forward to 8501. The UI will then be available at [http://localhost:8501](http://localhost:8501) in your browser.

```bash
kubectl port-forward services/aimsb-agentic-translation-${name} 8501:8501 -n $namespace
```

Once connected, use the application as follows:

1. Choose the source and target languages
2. Enter source text manually. If you deployed with `--set qwen-asr.enabled=true`, you can also record or upload speech; the audio is transcribed automatically. If your browser does not support audio recording, upload an audio file instead
3. Review and edit the transcript or source text
4. Add optional instructions, or adjust the advanced settings
5. Click **Translate** and review the Action, Critique, Judge, and final translation results

When ASR is enabled, recorded audio is held temporarily in browser memory and is not persisted by the web UI.

### Clean Up

When you are finished, remove the deployed resources using the same deployment command, with `kubectl delete` instead of `kubectl apply`. For example, for Instinct use the following command:

```bash
helm template $name oci://registry-1.docker.io/amdenterpriseai/aimsb-agentic-translation \
  | kubectl delete -f - -n $namespace
```

## Third-Party Components

This Solution Blueprint uses multiple third-party components. To see the full set of software and Python dependencies, explore the repository source and dependency files. The table below highlights some of the key components. For further license information, refer to each component's official documentation.

| Component | License |
|---------|---------|
| Vite | MIT |
| React | MIT |
| LangChain | MIT |
| translation-agent ([andrewyng/translation-agent](https://github.com/andrewyng/translation-agent)) | MIT |

- Translation Agent: Agentic translation using reflection workflow
  - Original source: https://github.com/andrewyng/translation-agent
  - License: MIT https://github.com/andrewyng/translation-agent?tab=MIT-1-ov-file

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
helm pull oci://registry-1.docker.io/amdenterpriseai/aimsb-agentic-translation --untar
helm unittest ./aimsb-agentic-translation
```

That is worth doing if you change `values.yaml` or a template for your own deployment: the
suites pin the service names and derived URLs the components use to reach each other, so
they will tell you if an override has broken one of those contracts.

## Terms of Use

AMD Solution Blueprints are released under the [MIT License](https://opensource.org/license/mit), which governs the parts of the software and materials created by AMD. Third-party Software and Materials used within the Solution Blueprints are governed by their respective licenses.
