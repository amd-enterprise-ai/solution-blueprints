<!--
Copyright © Advanced Micro Devices, Inc., or its affiliates.

SPDX-License-Identifier: MIT
-->

# AMD Solution Blueprints

Reference applications for AMD Inference Microservices (AIM). Each blueprint is a complete workload  containing models, orchestration, and a user interface, that you can deploy as a starting point for your own application. Kubernetes applications live in `solution-blueprints/` and are packaged as Helm charts named `aimsb-*`. Shared components, such as LLM, embedding, speech, and vector-store charts, live in `aimcharts/`.

Single-machine applications live in `platform-blueprints/`. Infrastructure automation that builds the cluster these blueprints run on lives in `infra-blueprints/`.

Charts are published to `registry-1.docker.io/amdenterpriseai`. Deployment instructions, platform support, and configuration options are in each blueprints documentation folder.

## Repository layout

| Path | Description |
|------|-------------|
| [`solution-blueprints/`](solution-blueprints/README.md) | Kubernetes applications. Each directory is a Helm chart. |
| [`platform-blueprints/`](platform-blueprints/deskside-secure-agent-gateway/README.md) | Single-machine applications. |
| [`infra-blueprints/`](infra-blueprints/README.md) | Automation that builds the Kubernetes infrastructure (cluster, GPU stack, storage, AIM Engine) for solution blueprints. |
| [`aimcharts/`](aimcharts/aimchart-llm/README.md) | Reusable Helm charts for AIM models and supporting services. |

## Solution Blueprints

Each chart below is a deployable application. Open the folder link for the short index, then use that blueprint's `docs/README.md` for the overview and `docs/DEPLOYMENT.md` for configuration and deployment.

<!-- CHART_TABLE_START -->
| Folder | Chart Name |
|--------|------------|
| [agentic-rag](solution-blueprints/agentic-rag/README.md) | aimsb-agentic-rag |
| [agentic-testing](solution-blueprints/agentic-testing/README.md) | aimsb-agentic-testing |
| [agentic-translation](solution-blueprints/agentic-translation/README.md) | aimsb-agentic-translation |
| [ai-report-generator](solution-blueprints/ai-report-generator/README.md) | aimsb-ai-report-generator |
| [autogen-studio](solution-blueprints/autogen-studio/README.md) | aimsb-autogenstudio |
| [clinical-diagnostic-assistant](solution-blueprints/clinical-diagnostic-assistant/README.md) | aimsb-clinical-diagnostic-assistant |
| [cofolding-agent](solution-blueprints/cofolding-agent/README.md) | aimsb-cofolding-agent |
| [continuedev-assistant](solution-blueprints/continuedev-assistant/README.md) | aimsb-continuedev-assistant |
| [financial-stock-intelligence](solution-blueprints/financial-stock-intelligence/README.md) | aimsb-financial-stock-intelligence |
| [fintech-fraud-detection](solution-blueprints/fintech-fraud-detection/README.md) | aimsb-fintech-fraud-detection |
| [fintech-kyc-onboarding](solution-blueprints/fintech-kyc-onboarding/README.md) | aimsb-fintech-kyc-onboarding |
| [llm-chat](solution-blueprints/llm-chat/README.md) | aimsb-llm-chat |
| [llm-router](solution-blueprints/llm-router/README.md) | aimsb-llm-router |
| [med-assist](solution-blueprints/med-assist/README.md) | aimsb-med-assist |
| [mri-analysis](solution-blueprints/mri-analysis/README.md) | aimsb-mri-analysis |
| [pdf-to-podcast](solution-blueprints/pdf-to-podcast/README.md) | aimsb-pdf-to-podcast |
| [preventative-healthcare](solution-blueprints/preventative-healthcare/README.md) | aimsb-preventative-healthcare |
| [protein-prediction](solution-blueprints/protein-prediction/README.md) | aimsb-protein-prediction |
| [retail-assistant](solution-blueprints/retail-assistant/README.md) | aimsb-retail-shopping-assistant |
| [smart-city-public-safety](solution-blueprints/smart-city-public-safety/README.md) | aimsb-smart-city-public-safety |
| [telecom-assistant](solution-blueprints/telecom-assistant/README.md) | aimsb-telecom-assistant |
| [video-intelligence](solution-blueprints/video-intelligence/README.md) | aimsb-video-intelligence |
| [vllm-semantic-router](solution-blueprints/vllm-semantic-router/README.md) | aimsb-vllm-semantic-router |
| [warehouse-restocking](solution-blueprints/warehouse-restocking/README.md) | aimsb-warehouse-restocking |
<!-- CHART_TABLE_END -->

## Platform Blueprints

| Blueprint | Description |
|-----------|-------------|
| [Deskside Secure Agent Gateway](platform-blueprints/deskside-secure-agent-gateway/README.md) | Single-machine gateway that sandboxes and audits a coding agent. Validated on AMD Strix Halo. |

## Versioning

Solution blueprint charts follow [Semantic Versioning](https://semver.org/).

## License

This project is licensed under the [MIT License](LICENSE).
