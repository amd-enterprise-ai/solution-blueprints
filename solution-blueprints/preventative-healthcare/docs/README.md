<!--
Copyright © Advanced Micro Devices, Inc., or its affiliates.

SPDX-License-Identifier: MIT
-->

# Preventative Healthcare

## Overview

![Preventative Healthcare UI](./preventive-healthcare-blueprint-ui.png)

This is a multi-agent system built on top of [AutoGen](https://github.com/microsoft/autogen) agents designed to automate and optimize preventative healthcare outreach. It uses multiple agents, Large Language Models (LLMs), and asynchronous programming to streamline the process of identifying patients who meet specific screening criteria and generating personalized outreach emails.

Credit: Though heavily modified, the original idea came from Mike Lynch's [Medium blog](https://medium.com/@micklynch_6905/hospitalgpt-managing-a-patient-population-with-autogen-powered-by-gpt-4-mixtral-8x7b-ef9f54f275f1).

AMD Solution Blueprints are packaged as [Helm charts](https://helm.sh/) for deployment on a Kubernetes cluster. For development or further exploration, the source code is public and available in the [Solution Blueprints GitHub repository](https://github.com/amd-enterprise-ai/solution-blueprints/tree/main/solution-blueprints/preventative-healthcare).

## Architecture

<picture>
  <source media="(prefers-color-scheme: light)" srcset="prev-healthcare-light-scheme.png">
  <source media="(prefers-color-scheme: dark)" srcset="prev-healthcare-dark-scheme.png">
  <img alt="The Preventative Healthcare application runs inside a single container. It is served by an AIM LLM deployed beside it." src="prev-healthcare-light-scheme.png">
</picture>

The blueprint integrates a web application and Python API with a multi-agent **AutoGen** workflow and an **AMD Inference Microservice (AIM)** LLM.

| Component | Role |
|-----------|------|
| React/API UI | Web interface and API for uploading patient data, configuring agent prompts, running analysis, explaining match reasons, reviewing draft outreach emails, and downloading selected emails |
| AutoGen agents | Multi-agent orchestration |
| AIM LLM | Inference for screening criteria, patient filtering, and email generation (defaults: Llama 3.3 70B on AMD Instinct; Qwen 3 VL 8B on AMD Radeon) |

The workflow proceeds in three stages:

1. **Define screening criteria**: After getting the general screening task from the user, the User Proxy Agent starts a conversation between the Epidemiologist Agent and the Doctor Critic Agent to define the criteria for patient outreach based on the target screening type. The resulting criteria include age range (e.g., 40–70), gender, and relevant medical history.

2. **Select and identify patients based on the screening criteria**: The Assistant Agent filters patient data from a CSV file based on the defined criteria, including age range, gender, and medical conditions. The patient data were synthetically generated. You can find the sample data under [data/patients.csv](https://github.com/amd-enterprise-ai/solution-blueprints/tree/main/solution-blueprints/preventative-healthcare/src/data).

3. **Generate and review outreach emails**: The program generates draft outreach emails for filtered patients using LLMs. Review each draft alongside its patient details, regenerate an individual draft when needed, and download selected drafts as text files in a ZIP archive.

### Key Features

- Multi-agent workflow
- Personalized outreach email generation using on-premises AIM LLMs
- React web UI for upload, analysis, campaign explanations, and download of draft emails
- Flexible LLM configuration — deploy the bundled AIM or connect to an existing service

## Getting Started

This is a quick start guide on how to deploy the blueprint. For advanced options, such as reusing an existing AIM, providing a Hugging Face token, or overriding storage classes, see [Deploying Solution Blueprints with Helm](https://enterprise-ai.docs.amd.com/en/latest/solution-blueprints/deployment.html) or explore the [advanced deployment guide](./DEPLOYMENT.md).

### Prerequisites

#### System Requirements

This blueprint can be deployed on **AMD Instinct** (default) and **AMD Radeon**. The blueprint requires the following cluster resources by default, depending on the hardware being used:

| Resource | Instinct | Radeon |
|--|--|--|
| GPUs | 1 | 1 |
| CPUs | 5 CPU cores | 5 CPU cores |
| RAM | 68 Gi | 36 Gi |

To deploy to the Kubernetes cluster, ensure the following prerequisites are met:

- [kubectl](https://kubernetes.io/docs/tasks/tools/): Installed and configured to communicate with the cluster
- [Helm](https://helm.sh/docs/intro/install/) 3.16 – 4.2.0: Installed on your local machine

### Deployment

Solution Blueprints are packaged as OCI-compliant Helm charts in the Docker Hub registry and can be deployed to a Kubernetes cluster with a single command. Define the `name` (deployment name) and `namespace` (Kubernetes namespace), then pipe the output of `helm template` to `kubectl apply -f -`.

Find the deployment command below. Note: You can create a namespace using `kubectl create namespace <my-namespace>`.

<!-- platform-tabs:start -->

#### AMD Instinct (GPU, default)

```bash
name="my-deployment"
namespace="my-namespace"
helm template $name oci://registry-1.docker.io/amdenterpriseai/aimsb-preventative-healthcare \
  | kubectl apply -f - -n $namespace
```

#### AMD Radeon (GPU)

```bash
name="my-deployment"
namespace="my-namespace"
helm template $name oci://registry-1.docker.io/amdenterpriseai/aimsb-preventative-healthcare \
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
kubectl port-forward services/aimsb-preventative-healthcare-${name} 8501:80 -n $namespace
```

Once connected, use the application as follows:

1. Open **settings** to review or modify the agent instructions. Tooltips describe the required placeholders and `TERMINATE` markers.
2. Upload a CSV or select **Use default dataset (recommended)**. Uploaded CSVs must contain `patient_id`, `First Name`, `Last Name`, `Email`, `Patient diagnosis summary`, `age`, `gender`, and `condition`.
3. Provide the screening task and provider contact information.
4. Click **Generate outreach drafts** to create drafts for matching patients.
5. Review the structured criteria, campaign totals, and patient-level match reasons.
6. Use the **Campaign Assistant** for read-only explanations of the current campaign, selected patient, match reason, and draft.
7. In **Generated Email Review**, select a draft to inspect it alongside the patient details. Edit the draft and save it.
8. Select individual drafts or choose **Download selected ZIP** to download the generated drafts.
9. Use **Start a new screening session** before beginning another campaign. This clears the task inputs, prior generated output, and restores the default agent prompts.

### Clean Up

When you are finished, remove the deployed resources using the same deployment command, with `kubectl delete` instead of `kubectl apply`. For example, for Instinct use the following command:

```bash
helm template $name oci://registry-1.docker.io/amdenterpriseai/aimsb-preventative-healthcare \
  | kubectl delete -f - -n $namespace
```

## Disclaimer

The models and workloads described are intended for research and development use. AMD does not represent them as medical devices or intend them for diagnosis, treatment, or other clinical decision-making unless the applicable developer and regulatory authorities separately authorize such use. GD-258.

## Third-Party Components

This Solution Blueprint utilizes multiple components. For third-party license information, refer to each component's documentation. Key third-party components are listed below.

| Component | License |
|---------|---------|
| AutoGen | MIT |
| OpenAI Python SDK | Apache-2.0 |
| React | MIT |
| ReactDOM | MIT |
| FastAPI | MIT |
| Pydantic | MIT |
| Pandas | BSD-3-Clause |
| python-multipart | Apache-2.0 |
| uvicorn | BSD-3-Clause |
| TypeScript | Apache-2.0 |
| Vite | MIT |

## Terms of Use

AMD Solution Blueprints are released under the [MIT License](https://opensource.org/license/mit), which governs the parts of the software and materials created by AMD. Third-party software and materials used within the Solution Blueprints are governed by their respective licenses.
