<!--
Copyright © Advanced Micro Devices, Inc., or its affiliates.

SPDX-License-Identifier: MIT
-->

# Agentic RAG

## Overview

![Agentic RAG UI](./agentic-rag-ui.png)

This Solution Blueprint is an AI-powered document Q&A system that uses a LangGraph agent with Model Context Protocol (MCP) for modular, tool-based retrieval. The agent interprets user questions, iteratively searches a vector knowledge base via MCP tool calls, grades the retrieved context for relevance, and synthesizes a final answer using an LLM.

The architecture separates the reasoning agent from the data tools, allowing for a more modular and scalable deployment.

To summarize, the system consists of:

- MCP Server: Handles document embeddings, vector storage (ChromaDB), and retrieval tools.
- RAG Agent: The reasoning engine that connects to the MCP server to fetch context and generate answers.
- React UI: UI for document management, question settings, answers, and citations.

AMD Solution Blueprints are packaged as [helm charts](https://helm.sh/) for deployment on a Kubernetes cluster. For development or further exploration, the source code is public and available in the [Solution Blueprints GitHub repository](https://github.com/amd-enterprise-ai/solution-blueprints/tree/main/solution-blueprints/agentic-rag).

## Architecture

<picture>
  <source media="(prefers-color-scheme: light)" srcset="architecture-diagram-light-scheme.png">
  <source media="(prefers-color-scheme: dark)" srcset="architecture-diagram-dark-scheme.png">
  <img alt="Agentic RAG consists of an embedding service, ChromaDB, an LLM service, an MCP knowledge server, and a React client." src="architecture-diagram-light-scheme.png">
</picture>


The user creates or selects a collection and uploads documents into it. Documents are chunked and indexed into ChromaDB via the MCP server. For each question, the RAG agent runs a LangGraph loop, reasoning with the LLM, retrieving relevant chunks through MCP tools, grading their relevance, and re-searching if needed, until a complete answer and structured citations are returned to the UI.

| Component | Role |
| --- | --- |
| LLM Service | OpenAI-compatible endpoint (AIM vLLM or external), used for reasoning, grading, and answer synthesis (default: GPT-OSS 120B on Instinct, Qwen3-VL 8B Instruct on Radeon, Llama 3.2 1B Instruct on EPYC) |
| MCP Server | Exposes collection, ingestion, retrieval, and database tools via Model Context Protocol Streamable HTTP |
| React UI | Web interface for uploading documents and asking questions, with activity status |
| RAG Agent | LangGraph state machine that orchestrates LLM and MCP interactions |
| Embedding Service | vLLM-based embedding server that generates vector embeddings for document chunks and queries (defaults: `intfloat/multilingual-e5-large-instruct` on Instinct and Radeon; `intfloat/multilingual-e5-small` on EPYC) |
| ChromaDB | Persistent vector store used for MMR-based semantic retrieval |

### Key Features

* **Document ingestion:** PDF and TXT files into collection-scoped persistent vector knowledge bases
* **Agentic retrieval loop:** reason → search → grade → re-search until fully answered (maximum 3 searches by default)
* **Relevance grading:** Deduplication of retrieved chunks before answer synthesis
* **Structured citations:** Document, page when available, and chunk text are returned with each answer
* **Configurable retrieval:** Question-level collection selection, temperature, top-k, and maximum search rounds
* **Configurable chunking:** Knowledge Base defaults of 300-token chunks and 60-token overlap, with collection overrides
* **MCP-based tool separation:** Retrieval logic runs in an isolated pod, decoupled from the agent
* **Agent activity status:** Retrieval and answer-generation status shown in the UI
* **MCP connection:** Connects to the MCP server via Streamable HTTP with automatic tool discovery

## Getting Started

This is a quick start guide on how to deploy the blueprint. For advanced options, such as reusing an existing AIM, providing a Hugging Face token, or overriding storage classes, see [Deploying Solution Blueprints with Helm](https://enterprise-ai.docs.amd.com/en/latest/solution-blueprints/deployment.html) or explore the [advanced deployment guide](./DEPLOYMENT.md).

### Prerequisites

#### System Requirements

This blueprint can be deployed on **AMD Instinct** (default), **AMD EPYC**, and **AMD Radeon**. The blueprint requires the following cluster resources by default, depending on the hardware being used:

| Resource | Instinct | Radeon | EPYC |
|--|--|--|--|
| GPUs | 2 | 2 | 0 |
| CPUs | 13 CPU cores | 13 CPU cores | 147 CPU cores |
| RAM | 272 Gi | 80 Gi | 144 Gi |

To deploy to the Kubernetes cluster, ensure the following prerequisites are met:

- [kubectl](https://kubernetes.io/docs/tasks/tools/): Installed and configured to communicate with the cluster
- [Helm](https://helm.sh/docs/intro/install/) 3.16 – 4.2.0: Installed on your local machine
- A Kubernetes cluster with a usable StorageClass. The default is `mlstorage`; see the [Storage configuration](./DEPLOYMENT.md#storage-configuration) section for details and override instructions.

### Deployment

Solution Blueprints are packaged as OCI-compliant Helm charts in the Docker Hub registry and can be deployed to a Kubernetes cluster with a single command. Define the `name` (deployment name) and the `namespace` (Kubernetes namespace), then pipe the output of `helm template` to `kubectl apply -f -`.

Find the deployment command below. Note: You can create a namespace using `kubectl create namespace <my-namespace>`.

<!-- platform-tabs:start -->

#### AMD Instinct (GPU, default)

```bash
name="my-deployment"
namespace="my-namespace"
helm template $name oci://registry-1.docker.io/amdenterpriseai/aimsb-agentic-rag \
  | kubectl apply -f - -n $namespace
```

#### AMD EPYC (CPU)

The default EPYC LLM (Llama 3.2 1B Instruct) is a gated model on Hugging Face, so a token is required to access it.

```bash
name="my-deployment"
namespace="my-namespace"
kubectl create secret generic hf-token --from-literal=hf-token=<YOUR_HF_TOKEN> -n $namespace
helm template $name oci://registry-1.docker.io/amdenterpriseai/aimsb-agentic-rag \
  --set global.platform=epyc \
  | kubectl apply -f - -n $namespace
```

#### AMD Radeon (GPU)

```bash
name="my-deployment"
namespace="my-namespace"
helm template $name oci://registry-1.docker.io/amdenterpriseai/aimsb-agentic-rag \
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

To connect to the UI, port-forward the agent application service to any chosen port, e.g., 8080. The UI will then be available at [http://localhost:8080](http://localhost:8080) in your browser.

```bash
kubectl port-forward services/aimsb-agentic-rag-${name}-agent-app 8080:80 -n $namespace
```

### Use the UI

1. Open the UI at [http://localhost:8080](http://localhost:8080).
2. Create a folder, or use the default folder, for your documents.
3. Click **Upload documents** and select PDF or TXT files. Wait for indexing to complete.
   - Upload and indexing progress is shown in the **Activity** panel on the right.
4. Select the folder or folders that the agent should search.
   - Open **Settings** on the right to adjust the selected folders, temperature, chunks per search, and maximum search attempts.
5. Enter a question about the indexed documents and submit it.
6. Review the answer, source citations, and agent trace shown in the UI.
   - The agent trace appears in the **Activity** panel on the right while the question is being processed.

Use **Clear knowledge base** to remove indexed documents when they are no longer needed.
To delete an individual folder and all of its indexed documents, click the delete button next to that folder. At least one folder must remain.

### Clean Up

When you are finished, remove the deployed resources using the same deployment command, with `kubectl delete` instead of `kubectl apply`. For example, for Instinct use the following command:

```bash
helm template $name oci://registry-1.docker.io/amdenterpriseai/aimsb-agentic-rag \
  | kubectl delete -f - -n $namespace
```

## Third-party Components

This Solution Blueprint utilizes multiple components. For third-party license information, refer to each component's documentation. Key third-party components are listed below.

| Component | License |
|---------|---------|
| LangGraph | MIT |
| LangChain | MIT |
| MCP Python SDK | MIT |
| FastAPI | MIT |
| React | MIT |
| ChromaDB | Apache-2.0 |
| vLLM | Apache-2.0 |
| pypdf | BSD-3-Clause |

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
helm pull oci://registry-1.docker.io/amdenterpriseai/aimsb-agentic-rag --untar
helm unittest ./aimsb-agentic-rag
```

That is worth doing if you change `values.yaml` or a template for your own deployment: the
suites pin the service names and derived URLs the components use to reach each other, so
they will tell you if an override has broken one of those contracts.

## Terms of Use

AMD Solution Blueprints are released under the [MIT License](https://opensource.org/license/mit), which governs the parts of the software and materials created by AMD. Third-party software and materials used within the Solution Blueprints are governed by their respective licenses.
